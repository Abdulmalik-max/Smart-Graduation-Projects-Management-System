import hashlib
import os
import re
import joblib
import numpy as np
from django.conf import settings
from django.db.models import Count, Q
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity

from accounts.models import User
from projects.models import (
    PlagiarismReport,
    Project,
    Proposal,
    SupervisorSuggestion,
)

# Cache path for precomputed project embeddings
CACHE_DIR = os.path.join(settings.BASE_DIR, "ai_cache")
os.makedirs(CACHE_DIR, exist_ok=True)
EMBEDDING_CACHE_FILE = os.path.join(CACHE_DIR, "past_projects_embeddings.joblib")


_ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_PUNCTUATION_RE = re.compile(r"[^\w\s]", re.UNICODE)


def tokenize_bilingual(text: str) -> list[str]:
    """
    Tokenize Arabic and English text for BM25 lexical matching:
    lowercases, strips Arabic diacritics/tatweel, normalizes Arabic variants
    (أ/إ/آ -> ا, ى -> ي, ة -> ه), removes punctuation, and splits on whitespace.
    """
    if not text:
        return []
    cleaned = text.lower()
    cleaned = _ARABIC_DIACRITICS_RE.sub("", cleaned)
    cleaned = (
        cleaned.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )
    cleaned = _PUNCTUATION_RE.sub(" ", cleaned)
    return [tok for tok in cleaned.split() if tok]


def normalize_bm25_scores(scores) -> np.ndarray:
    """Safely normalize raw BM25 scores into [0.0, 1.0]."""
    arr = np.asarray(scores, dtype=float)
    if arr.size == 0:
        return arr
    arr = np.clip(arr, 0.0, None)
    max_score = float(np.max(arr))
    if max_score <= 0.0:
        return np.zeros_like(arr, dtype=float)
    return arr / max_score


class MashrooiAIEngine:
    _model = None

    tokenize_bilingual = staticmethod(tokenize_bilingual)
    normalize_bm25_scores = staticmethod(normalize_bm25_scores)

    @classmethod
    def get_model(cls) -> SentenceTransformer:
        """
            - Lazy singleton loader for the multilingual Sentence-BERT model.
        """
        if cls._model is None:
            # Supports 50+ languages including Arabic and English
            cls._model = SentenceTransformer("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        return cls._model

    @staticmethod
    def split_sentences(text: str) -> list[str]:
        """
            - Splits Arabic and English paragraphs into clean sentences (>= 25 chars).
        """
        if not text:
            return []
        raw_parts = re.split(r"(?<=[.!؟\n])\s+", text)
        return [s.strip() for s in raw_parts if len(s.strip()) >= 25]

    @staticmethod
    def _corpus_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _load_embedding_cache() -> dict:
        if not os.path.exists(EMBEDDING_CACHE_FILE):
            return {}
        try:
            data = joblib.load(EMBEDDING_CACHE_FILE)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _save_embedding_cache(cache: dict) -> None:
        cache_dir = os.path.dirname(EMBEDDING_CACHE_FILE)
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
        joblib.dump(cache, EMBEDDING_CACHE_FILE)

    @classmethod
    def build_proposal_corpus(cls, proposal: Proposal) -> str:
        """
            - Combines proposal title, domain, abstract, and attachment text.
        """
        attachment_texts = [
            att.extracted_text
            for att in proposal.attachments.all()
            if att.extracted_text
        ]
        parts = [
            proposal.title,
            proposal.domain,
            proposal.abstract,
            "\n".join(attachment_texts),
        ]
        return "\n".join(p for p in parts if p)

    # =========================================================================
    # - INTELLIGENT PLAGIARISM & DUPLICATION DETECTION
    # =========================================================================
    @classmethod
    def run_plagiarism_check(cls, proposal: Proposal, flag_threshold: float = 35.0) -> PlagiarismReport:
        """
        Compares a submitted proposal against all past/approved/archived proposals.
        Generates an overall similarity percentage and highlights matching sentences.
        """
        model = cls.get_model()
        target_text = cls.build_proposal_corpus(proposal)
        target_embedding = model.encode([target_text], normalize_embeddings=True)

        # Fetch historical proposals from other teams
        past_proposals = (
            Proposal.objects.exclude(proposal_id=proposal.proposal_id)
            .exclude(team=proposal.team)
            .filter(
                status__in=[
                    Proposal.Status.APPROVED,
                    Proposal.Status.PENDING_REVIEW,
                ]
            )
            .select_related("team")
            .prefetch_related("attachments")
        )

        if not past_proposals.exists():
            report, _ = PlagiarismReport.objects.update_or_create(
                proposal=proposal,
                defaults={
                    "overall_similarity": 0.0,
                    "is_flagged": False,
                    "matched_sources": [],
                },
            )
            return report

        cache = cls._load_embedding_cache()
        past_records = []
        past_texts = []
        cached_vectors = []
        uncached_items = []

        for idx, past in enumerate(past_proposals):
            corpus = cls.build_proposal_corpus(past)
            past_records.append(past)
            past_texts.append(corpus)

            prop_key = str(past.proposal_id)
            corpus_hash = cls._corpus_hash(corpus)
            entry = cache.get(prop_key)
            if (
                isinstance(entry, dict)
                and entry.get("hash") == corpus_hash
                and entry.get("embedding") is not None
            ):
                cached_vectors.append(np.asarray(entry["embedding"], dtype=float))
            else:
                cached_vectors.append(None)
                uncached_items.append((idx, prop_key, corpus_hash, corpus))

        # 1. Semantic similarity using Sentence-Transformers (with disk embedding cache)
        if uncached_items:
            new_embeddings = model.encode(
                [item[3] for item in uncached_items], normalize_embeddings=True
            )
            for (idx, prop_key, corpus_hash, _), vec in zip(
                uncached_items, new_embeddings
            ):
                vec_arr = np.asarray(vec, dtype=float)
                cached_vectors[idx] = vec_arr
                cache[prop_key] = {"hash": corpus_hash, "embedding": vec_arr}
            cls._save_embedding_cache(cache)

        past_embeddings = np.vstack(cached_vectors)
        semantic_sims = cosine_similarity(target_embedding, past_embeddings)[0]

        # 2. Lexical / Exact phrasing similarity using BM25Okapi
        tokenized_corpus = [tokenize_bilingual(text) or ["_empty_"] for text in past_texts]
        tokenized_query = tokenize_bilingual(target_text)
        if tokenized_query and tokenized_corpus:
            bm25 = BM25Okapi(tokenized_corpus)
            raw_bm25 = bm25.get_scores(tokenized_query)
            lexical_sims = normalize_bm25_scores(raw_bm25)
        else:
            lexical_sims = np.zeros(len(past_texts), dtype=float)

        # Hybrid score: 65% semantic similarity + 35% BM25 lexical overlap
        combined_scores = (0.65 * semantic_sims) + (0.35 * lexical_sims)

        # Sentence-level highlighting for top matching sources
        target_sentences = cls.split_sentences(target_text)
        target_sent_emb = (
            model.encode(target_sentences, normalize_embeddings=True)
            if target_sentences
            else None
        )

        matched_sources = []
        top_indices = np.argsort(combined_scores)[::-1][:5]

        for idx in top_indices:
            score_pct = round(float(combined_scores[idx]) * 100, 1)
            if score_pct < 15.0:
                continue

            past_prop = past_records[idx]
            highlighted_pairs = []

            if target_sent_emb is not None:
                source_sentences = cls.split_sentences(past_texts[idx])
                if source_sentences:
                    source_sent_emb = model.encode(
                        source_sentences, normalize_embeddings=True
                    )
                    sent_sim_matrix = cosine_similarity(
                        target_sent_emb, source_sent_emb
                    )

                    for s_i, row in enumerate(sent_sim_matrix):
                        best_j = int(np.argmax(row))
                        sent_score = float(row[best_j])
                        if sent_score >= 0.72:
                            highlighted_pairs.append(
                                {
                                    "submitted_sentence": target_sentences[s_i],
                                    "matched_sentence": source_sentences[best_j],
                                    "similarity": round(sent_score * 100, 1),
                                }
                            )

            matched_sources.append(
                {
                    "proposal_id": str(past_prop.proposal_id),
                    "title": past_prop.title,
                    "team_name": past_prop.team.name,
                    "domain": past_prop.domain,
                    "similarity_percent": score_pct,
                    "semantic_percent": round(float(semantic_sims[idx]) * 100, 1),
                    "lexical_percent": round(float(lexical_sims[idx]) * 100, 1),
                    "highlights": highlighted_pairs[:5],
                }
            )

        max_similarity = (
            max(item["similarity_percent"] for item in matched_sources)
            if matched_sources
            else 0.0
        )

        report, _ = PlagiarismReport.objects.update_or_create(
            proposal=proposal,
            defaults={
                "overall_similarity": max_similarity,
                "is_flagged": max_similarity >= flag_threshold,
                "matched_sources": matched_sources,
            },
        )
        return report

    # =========================================================================
    # - AI-BASED SUPERVISOR MATCHING
    # =========================================================================
    @classmethod
    def generate_supervisor_suggestions(cls, proposal: Proposal) -> list[SupervisorSuggestion]:
        """
            Matches a project proposal with eligible supervisors based on:
            1. Semantic similarity between proposal (title, abstract, domain) and supervisor expertise (70%)
            2. Current active supervision workload vs max_supervision_load (20%)
            3. Academic degree bonus for PhD / Master's specialization (10%)
        """
        model = cls.get_model()
        proposal_summary = f"{proposal.title}. {proposal.domain}. {proposal.abstract}"
        prop_emb = model.encode([proposal_summary], normalize_embeddings=True)

        # Annotate active supervisors with their current active project count
        supervisors = (
            User.objects.filter(
                role=User.Role.SUPERVISOR,
                status=User.Status.ACTIVE,
            )
            .annotate(
                active_projects_count=Count(
                    "supervised_projects",
                    filter=Q(
                        supervised_projects__status__in=[
                            Project.Status.APPROVED,
                            Project.Status.IN_PROGRESS,
                        ]
                    ),
                )
            )
            .select_related("department")
        )

        if not supervisors.exists():
            return []

        sup_profiles = []
        valid_supervisors = []

        for sup in supervisors:
            # Skip supervisors who have reached maximum capacity
            if sup.active_projects_count >= sup.max_supervision_load:
                continue
            dept_name = sup.department.name if sup.department else ""
            profile_text = f"{sup.expertise}. {dept_name}. {sup.get_academic_degree_display()}"
            sup_profiles.append(profile_text)
            valid_supervisors.append(sup)

        if not valid_supervisors:
            return []

        sup_embeddings = model.encode(sup_profiles, normalize_embeddings=True)
        sem_scores = cosine_similarity(prop_emb, sup_embeddings)[0]

        # Lexical similarity between proposal summary and supervisor profiles via BM25Okapi
        tokenized_profiles = [tokenize_bilingual(p) or ["_empty_"] for p in sup_profiles]
        tokenized_summary = tokenize_bilingual(proposal_summary)
        if tokenized_summary and tokenized_profiles:
            bm25_sup = BM25Okapi(tokenized_profiles)
            bm25_sup_scores = normalize_bm25_scores(bm25_sup.get_scores(tokenized_summary))
        else:
            bm25_sup_scores = np.zeros(len(sup_profiles), dtype=float)

        # Clear outdated suggestions for this proposal
        SupervisorSuggestion.objects.filter(proposal=proposal).delete()

        suggestions = []
        for idx, sup in enumerate(valid_supervisors):
            sem_unit = max(0.0, float(sem_scores[idx]))
            bm25_unit = float(bm25_sup_scores[idx])
            expertise_pct = round(((0.70 * sem_unit) + (0.30 * bm25_unit)) * 100.0, 1)

            # Workload availability score: more free capacity -> higher score
            max_load = max(sup.max_supervision_load, 1)
            free_ratio = (max_load - sup.active_projects_count) / max_load
            workload_pct = round(free_ratio * 100.0, 1)

            # Academic degree weight (PhD = 100%, Master's = 80%, Other = 50%)
            if sup.academic_degree == User.AcademicDegree.PHD:
                degree_score = 100.0
            elif sup.academic_degree == User.AcademicDegree.MASTER:
                degree_score = 80.0
            else:
                degree_score = 50.0

            # Weighted composite score: 70% Expertise + 20% Workload + 10% Academic Degree
            final_score = round(
                (0.70 * expertise_pct) + (0.20 * workload_pct) + (0.10 * degree_score),
                1,
            )

            suggestion = SupervisorSuggestion.objects.create(
                proposal=proposal,
                supervisor=sup,
                semantic_score=expertise_pct,
                workload_score=workload_pct,
                degree_bonus=degree_score,
                final_match_score=final_score,
            )
            suggestions.append(suggestion)

        return sorted(suggestions, key=lambda x: x.final_match_score, reverse=True)