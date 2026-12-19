import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import joblib
import numpy as np
import pytest
import docx
from django.core.files.uploadedfile import SimpleUploadedFile

from accounts.models import Department, User
from ai_engine.doc_quality import TemplateQualityEvaluator
from ai_engine.services import MashrooiAIEngine, sigmoid
from projects.models import Document, DocumentVersion, Project, Proposal, Team

DATASET_PATH = Path(__file__).resolve().parent / "data" / "mashrooi_dataset.json"


def _load_dataset():
    with open(DATASET_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _fake_encode(texts, normalize_embeddings=True):
    """Deterministic lightweight embeddings for fast candidate retrieval tests."""
    vocab = ["plagiarism", "transformer", "arabic", "bilingual", "iot", "intrusion", "security", "network", "medical", "cloud"]
    vectors = []
    for text in texts:
        low = text.lower()
        vec = np.array([1.0 if kw in low else 0.05 for kw in vocab], dtype=float)
        if normalize_embeddings:
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
        vectors.append(vec)
    return np.vstack(vectors)


def _fake_rerank_predict(pairs):
    """Deterministic CrossEncoder logit mock based on shared token overlap."""
    logits = []
    for query, doc in pairs:
        q_tokens = set(query.lower().split())
        d_tokens = set(doc.lower().split())
        overlap = len(q_tokens & d_tokens)
        logits.append(2.5 if overlap >= 6 else -2.5 + 0.4 * overlap)
    return np.array(logits, dtype=float)


class TestSigmoidScaling:
    def test_sigmoid_bounds_and_symmetry(self):
        probs = sigmoid([-100.0, 0.0, 100.0])
        assert np.isclose(probs[0], 0.0, atol=1e-6)
        assert np.isclose(probs[1], 0.5, atol=1e-6)
        assert np.isclose(probs[2], 1.0, atol=1e-6)
        assert np.all((probs >= 0.0) & (probs <= 1.0))


@pytest.mark.django_db
class TestBGERerankerIntegration:
    def test_uc16_run_plagiarism_check_reranker(self):
        dataset = _load_dataset()
        mock_model = MagicMock()
        mock_model.encode.side_effect = _fake_encode
        mock_reranker = MagicMock()
        mock_reranker.predict.side_effect = _fake_rerank_predict

        for idx, hist in enumerate(dataset["historical_proposals"]):
            leader = User.objects.create_user(
                email=f"rerank_leader_{idx}@su.edu.ye",
                full_name=f"Rerank Leader {idx}",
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
            email="rerank_target@su.edu.ye",
            full_name="Target Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        target_team = Team.objects.create(name="Target Rerank Team", leader=target_leader)
        target_prop = Proposal.objects.create(
            team=target_team,
            title=query["title"],
            abstract=query["abstract"],
            domain=query["domain"],
            status=Proposal.Status.PENDING_REVIEW,
        )

        with (
            patch.object(MashrooiAIEngine, "get_model", return_value=mock_model),
            patch.object(MashrooiAIEngine, "get_reranker", return_value=mock_reranker),
        ):
            report = MashrooiAIEngine.run_plagiarism_check(target_prop)

        assert mock_reranker.predict.called
        pairs_passed = mock_reranker.predict.call_args[0][0]
        assert len(pairs_passed) <= 10
        assert all(len(q) <= 1500 and len(d) <= 1500 for q, d in pairs_passed)

        assert 0.0 <= report.overall_similarity <= 100.0
        assert report.is_flagged is True
        assert len(report.matched_sources) <= 5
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

    def test_uc07_generate_supervisor_suggestions_reranker(self):
        dataset = _load_dataset()
        mock_reranker = MagicMock()
        mock_reranker.predict.side_effect = _fake_rerank_predict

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
            email="rerank_sup_query@su.edu.ye",
            full_name="Query Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        team = Team.objects.create(name="Query Rerank Team", leader=leader)
        query = dataset["evaluation_queries"][0]
        prop = Proposal.objects.create(
            team=team,
            title=query["title"],
            abstract=query["abstract"],
            domain=query["domain"],
            status=Proposal.Status.PENDING_REVIEW,
        )

        with patch.object(MashrooiAIEngine, "get_reranker", return_value=mock_reranker):
            suggestions = MashrooiAIEngine.generate_supervisor_suggestions(prop)

        assert mock_reranker.predict.called
        assert len(suggestions) == len(dataset["supervisors"])
        for s in suggestions:
            assert 0.0 <= s.semantic_score <= 100.0
            assert 0.0 <= s.workload_score <= 100.0
            assert 0.0 <= s.final_match_score <= 100.0

    def test_embedding_cache_hit_miss_and_invalidation(self, tmp_path, monkeypatch):
        cache_file = tmp_path / "test_embeddings.joblib"
        monkeypatch.setattr("ai_engine.services.EMBEDDING_CACHE_FILE", str(cache_file))

        encoded_batches = []

        def tracking_encode(texts, normalize_embeddings=True):
            encoded_batches.append(list(texts))
            vocab = ["cloud", "intrusion", "security", "medical", "mri", "segmentation"]
            vectors = []
            for text in texts:
                low = text.lower()
                vec = np.array([1.0 if kw in low else 0.0 for kw in vocab], dtype=float)
                if normalize_embeddings:
                    norm = np.linalg.norm(vec)
                    if norm > 0:
                        vec = vec / norm
                vectors.append(vec)
            return np.vstack(vectors)

        mock_model = MagicMock()
        mock_model.encode.side_effect = tracking_encode
        mock_reranker = MagicMock()
        mock_reranker.predict.side_effect = _fake_rerank_predict

        hist_leader = User.objects.create_user(
            email="cache_hist@su.edu.ye",
            full_name="Cache Hist Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        hist_team = Team.objects.create(name="Cache Hist Team", leader=hist_leader)
        hist_prop = Proposal.objects.create(
            team=hist_team,
            title="Smart Cloud Intrusion Detection",
            abstract="Deep learning intrusion detection for cloud networks.",
            domain="Cybersecurity",
            status=Proposal.Status.APPROVED,
        )

        target_leader = User.objects.create_user(
            email="cache_target@su.edu.ye",
            full_name="Cache Target Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        target_team = Team.objects.create(name="Cache Target Team", leader=target_leader)
        target_prop = Proposal.objects.create(
            team=target_team,
            title="Medical Image Segmentation",
            abstract="Automated MRI segmentation using convolutional networks.",
            domain="Healthcare AI",
            status=Proposal.Status.PENDING_REVIEW,
        )

        hist_corpus = MashrooiAIEngine.build_proposal_corpus(hist_prop)

        with (
            patch.object(MashrooiAIEngine, "get_model", return_value=mock_model),
            patch.object(MashrooiAIEngine, "get_reranker", return_value=mock_reranker),
        ):
            # 1. Cache miss: historical proposal should be encoded and persisted
            MashrooiAIEngine.run_plagiarism_check(target_prop)
            assert cache_file.exists()
            saved_cache = joblib.load(cache_file)
            key = str(hist_prop.proposal_id)
            assert key in saved_cache
            assert saved_cache[key]["hash"] == MashrooiAIEngine._corpus_hash(hist_corpus)
            assert isinstance(saved_cache[key]["embedding"], np.ndarray)
            assert any(hist_corpus in batch for batch in encoded_batches)

            # 2. Cache hit: historical proposal must NOT be re-encoded
            encoded_batches.clear()
            MashrooiAIEngine.run_plagiarism_check(target_prop)
            assert not any(hist_corpus in batch for batch in encoded_batches)

            # 3. Cache invalidation: updating historical proposal re-encodes it
            hist_prop.abstract = "Updated transformer-based cloud security framework."
            hist_prop.save()
            updated_corpus = MashrooiAIEngine.build_proposal_corpus(hist_prop)
            encoded_batches.clear()
            MashrooiAIEngine.run_plagiarism_check(target_prop)
            assert any(updated_corpus in batch for batch in encoded_batches)
            updated_cache = joblib.load(cache_file)
            assert updated_cache[key]["hash"] == MashrooiAIEngine._corpus_hash(updated_corpus)


@pytest.mark.django_db
class TestBilingualDocQualityEvaluator:
    @staticmethod
    def _make_doc_version(tmp_path, settings, filename: str, sections: list[str], figures: list[str], filler_word: str):
        settings.MEDIA_ROOT = str(tmp_path)
        doc = docx.Document()
        for idx, heading in enumerate(sections):
            doc.add_heading(heading, level=1 if idx < 5 else 2)
        for fig in figures:
            doc.add_paragraph(fig)
        for _ in range(3):
            table = doc.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Item"
            table.cell(0, 1).text = "Value"
        # Ensure >= 1200 words without placeholders
        doc.add_paragraph(" ".join([filler_word] * 1250))

        docx_path = tmp_path / filename
        doc.save(docx_path)

        leader = User.objects.create_user(
            email=f"docq_{filename}@su.edu.ye",
            full_name="Doc Quality Student",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        team = Team.objects.create(name=f"DocQ Team {filename}", leader=leader)
        prop = Proposal.objects.create(
            team=team,
            title=f"Proposal {filename}",
            abstract="Abstract text",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        project = Project.objects.create(
            proposal=prop,
            team=team,
            status=Project.Status.IN_PROGRESS,
        )
        document = Document.objects.create(project=project, title="Final Thesis")
        with open(docx_path, "rb") as fh:
            uploaded = SimpleUploadedFile(
                filename,
                fh.read(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        return DocumentVersion.objects.create(
            document=document,
            version_number=1,
            file=uploaded,
            uploaded_by=leader,
        )

    def test_english_final_thesis_docx_with_ch4_ch5_and_figures(self, tmp_path, settings):
        sections = [
            "Abstract",
            "Authorization",
            "Dedication",
            "Acknowledgment",
            "Supervisor Certification",
            "Examiner Committee",
            "Table of Contents",
            "Chapter 1: Introduction",
            "1.1 Overview",
            "1.2 Problem Statement",
            "1.3 Project Objectives",
            "1.4 Project Scope and Limitations",
            "1.5 Project Methodology",
            "1.6 Feasibility Study",
            "1.7 Report Organization",
            "Chapter 2: Background & Literature Review",
            "Chapter 3: Requirements Analysis & Modeling",
            "3.2 Fact Finding Tools",
            "3.3 Functional & Non-Functional Requirements",
            "3.4 Scenarios",
            "3.5 Use Case Diagram",
            "Chapter 4: Implementation & Testing",
            "Chapter 5: Conclusion & Future Work",
        ]
        figures = ["Figure 1: Architecture", "Figure 2: Use Case", "Figure 3: Results"]
        dv = self._make_doc_version(tmp_path, settings, "en_thesis.docx", sections, figures, "academic")
        report = TemplateQualityEvaluator.evaluate_document_version(dv)

        assert report.is_compliant is True
        assert report.quality_score == 100.0
        assert all({"section", "present"}.issubset(item.keys()) for item in report.section_checks)
        assert all({"criterion", "passed", "detail"}.issubset(item.keys()) for item in report.formatting_checks)
        assert isinstance(report.feedback_summary, list) and len(report.feedback_summary) >= 1

        ch4 = next(s for s in report.section_checks if "Chapter 4" in s["section"])
        ch5 = next(s for s in report.section_checks if "Chapter 5" in s["section"])
        fig_check = next(f for f in report.formatting_checks if "Figure Captions" in f["criterion"])
        assert ch4["present"] is True
        assert ch5["present"] is True
        assert fig_check["passed"] is True

    def test_arabic_final_thesis_docx_with_arabic_figures_and_chapters(self, tmp_path, settings):
        sections = [
            "ملخص",
            "إقرار",
            "إهداء",
            "شكر وتقدير",
            "شهادة المشرف",
            "لجنة المناقشة",
            "فهرس المحتويات",
            "الفصل الأول: المقدمة",
            "نبذة عامة",
            "مشكلة الدراسة",
            "أهداف المشروع",
            "نطاق المشروع",
            "منهجية البحث",
            "دراسة الجدوى",
            "هيكلية التقرير",
            "الفصل الثاني: الدراسات السابقة",
            "الفصل الثالث: تحليل المتطلبات",
            "أدوات جمع البيانات",
            "المتطلبات الوظيفية",
            "السيناريوهات",
            "مخطط حالة الاستخدام",
            "الفصل الرابع: التنفيذ والاختبار",
            "الفصل الخامس: الخاتمة والعمل المستقبلي",
        ]
        figures = ["الشكل 1: المعمارية", "الشكل 2: حالة الاستخدام", "الشكل 3: النتائج"]
        dv = self._make_doc_version(tmp_path, settings, "ar_thesis.docx", sections, figures, "تخرج")
        report = TemplateQualityEvaluator.evaluate_document_version(dv)

        assert report.is_compliant is True
        assert report.quality_score == 100.0
        ch4 = next(s for s in report.section_checks if "Chapter 4" in s["section"])
        ch5 = next(s for s in report.section_checks if "Chapter 5" in s["section"])
        fig_check = next(f for f in report.formatting_checks if "Figure Captions" in f["criterion"])
        assert ch4["present"] is True
        assert ch5["present"] is True
        assert fig_check["passed"] is True
        assert "3 figure captions detected" in fig_check["detail"]
