import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from accounts.models import Department, User
from ai_engine.services import MashrooiAIEngine
from projects.models import Proposal, Team

DATASET_PATH = Path(__file__).resolve().parent / "data" / "mashrooi_dataset.json"


def _load_dataset():
    with open(DATASET_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _fake_encode(texts, normalize_embeddings=True):
    """Deterministic lightweight embeddings for fast baseline tests."""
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


@pytest.mark.django_db
class TestBaselineMiniLMEngine:
    def test_uc16_run_plagiarism_check_baseline(self):
        dataset = _load_dataset()
        mock_model = MagicMock()
        mock_model.encode.side_effect = _fake_encode

        for idx, hist in enumerate(dataset["historical_proposals"][:5]):
            leader = User.objects.create_user(
                email=f"base_leader_{idx}@su.edu.ye",
                full_name=f"Base Leader {idx}",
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
            email="base_target@su.edu.ye",
            full_name="Target Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        target_team = Team.objects.create(name="Base Target Team", leader=target_leader)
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

    def test_uc07_generate_supervisor_suggestions_baseline(self):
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
            email="base_sup_query@su.edu.ye",
            full_name="Query Leader",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        team = Team.objects.create(name="Base Query Team", leader=leader)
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
