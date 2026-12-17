import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from accounts.models import Department, User
from ai_engine.services import (
    MashrooiAIEngine,
    normalize_bm25_scores,
    tokenize_bilingual,
)
from projects.models import Proposal, Team

DATASET_PATH = Path(__file__).resolve().parent / "data" / "mashrooi_dataset.json"


def _load_dataset():
    with open(DATASET_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _fake_encode(texts, normalize_embeddings=True):
    """Deterministic lightweight embeddings based on character/token overlap."""
    vocab = ["plagiarism", "transformer", "arabic", "bilingual", "iot", "intrusion", "security", "network", "medical", "cloud"]
    vectors = []
    for text in texts:
        tokens = set(tokenize_bilingual(text))
        vec = np.array([1.0 if kw in tokens or kw in text.lower() else 0.05 for kw in vocab], dtype=float)
        if normalize_embeddings:
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
        vectors.append(vec)
    return np.vstack(vectors)


class TestBilingualTokenizerAndNormalization:
    def test_tokenize_bilingual_english_and_punctuation(self):
        tokens = tokenize_bilingual("Hello, World! Sentence-BERT & BM25 (2026).")
        assert tokens == ["hello", "world", "sentence", "bert", "bm25", "2026"]

    def test_tokenize_bilingual_arabic_normalization_and_tashkeel(self):
        # أ/إ/آ -> ا, ى -> ي, ة -> ه, strips tashkeel
        tokens = tokenize_bilingual("الإِدَارَةُ الذَّكِيَّةُ لِمَشَارِيعِ التَّخَرُّجِ عَلَى أَسَاسٍ آمنٍ!")
        assert tokens == ["الاداره", "الذكيه", "لمشاريع", "التخرج", "علي", "اساس", "امن"]

    def test_tokenize_bilingual_empty(self):
        assert tokenize_bilingual("") == []
        assert tokenize_bilingual(None) == []

    def test_normalize_bm25_scores_edge_cases(self):
        empty = normalize_bm25_scores([])
        assert empty.size == 0

        zeros = normalize_bm25_scores([0.0, 0.0])
        assert np.allclose(zeros, [0.0, 0.0])

        negatives = normalize_bm25_scores([-1.5, -0.2])
        assert np.allclose(negatives, [0.0, 0.0])

        single_pos = normalize_bm25_scores([2.4])
        assert np.allclose(single_pos, [1.0])

        mixed = normalize_bm25_scores([-0.5, 1.0, 4.0])
        assert np.allclose(mixed, [0.0, 0.25, 1.0])


@pytest.mark.django_db
class TestBM25EngineIntegration:
    def test_uc16_run_plagiarism_check_bm25(self):
        dataset = _load_dataset()
        mock_model = MagicMock()
        mock_model.encode.side_effect = _fake_encode

        for idx, hist in enumerate(dataset["historical_proposals"][:3]):
            leader = User.objects.create_user(
                email=f"leader_{idx}@su.edu.ye",
                full_name=f"Leader {idx}",
                role=User.Role.STUDENT,
                status=User.Status.ACTIVE,
            )
            team = Team.objects.create(name=hist["team_name"], leader=leader)
            Proposal.objects.create(
                team=team,
                title=hist["title"],
                abstract=hist["abstract"],
                domain=hist["domain"],
                status=Proposal.Status.APPROVED,
            )

        query = dataset["evaluation_queries"][0]
        target_leader = User.objects.create_user(
            email="target_leader@su.edu.ye",
            full_name="Target Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        target_team = Team.objects.create(name="Target Team", leader=target_leader)
        target_prop = Proposal.objects.create(
            team=target_team,
            title=query["title"],
            abstract=query["abstract"],
            domain=query["domain"],
            status=Proposal.Status.PENDING_REVIEW,
        )

        with patch.object(MashrooiAIEngine, "get_model", return_value=mock_model):
            report = MashrooiAIEngine.run_plagiarism_check(target_prop)

        assert 0.0 <= report.overall_similarity <= 100.0
        assert report.is_flagged is True
        assert len(report.matched_sources) >= 1
        top_match = report.matched_sources[0]
        assert set(top_match.keys()) == {
            "proposal_id",
            "title",
            "team_name",
            "domain",
            "similarity_percent",
            "semantic_percent",
            "lexical_percent",
            "highlights",
        }
        assert 0.0 <= top_match["similarity_percent"] <= 100.0
        assert 0.0 <= top_match["lexical_percent"] <= 100.0

    def test_uc07_generate_supervisor_suggestions_bm25(self):
        dataset = _load_dataset()
        mock_model = MagicMock()
        mock_model.encode.side_effect = _fake_encode

        for sup_data in dataset["supervisors"]:
            dept, _ = Department.objects.get_or_create(name=sup_data["department"])
            User.objects.create_user(
                email=sup_data["email"],
                full_name=sup_data["full_name"],
                role=User.Role.SUPERVISOR,
                status=User.Status.ACTIVE,
                department=dept,
                academic_degree=sup_data["academic_degree"],
                expertise=sup_data["expertise"],
                max_supervision_load=sup_data["max_supervision_load"],
            )

        leader = User.objects.create_user(
            email="sup_query_leader@su.edu.ye",
            full_name="Query Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        team = Team.objects.create(name="Query Team", leader=leader)
        query = dataset["evaluation_queries"][0]
        prop = Proposal.objects.create(
            team=team,
            title=query["title"],
            abstract=query["abstract"],
            domain=query["domain"],
            status=Proposal.Status.PENDING_REVIEW,
        )

        with patch.object(MashrooiAIEngine, "get_model", return_value=mock_model):
            suggestions = MashrooiAIEngine.generate_supervisor_suggestions(prop)

        assert len(suggestions) == len(dataset["supervisors"])
        for s in suggestions:
            assert 0.0 <= s.semantic_score <= 100.0
            assert 0.0 <= s.workload_score <= 100.0
            assert 0.0 <= s.final_match_score <= 100.0
        assert suggestions[0].supervisor.department.name == query["expected_top_supervisor_dept"]
