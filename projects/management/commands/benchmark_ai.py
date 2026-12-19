import json
import os
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

import ai_engine.services as ai_services
from accounts.models import Department, User
from ai_engine.services import MashrooiAIEngine
from projects.models import Project, Proposal, Team, TeamMember

DATASET_PATH = (
    Path(settings.BASE_DIR) / "ai_engine" / "data" / "mashrooi_dataset.json"
)


class Command(BaseCommand):
    help = "Benchmark MashrooiAIEngine (UC-16 plagiarism & UC-07 supervisor matching) against mashrooi_dataset.json."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Output benchmark results as JSON.",
        )

    def handle(self, *args, **options):
        with open(DATASET_PATH, encoding="utf-8") as fh:
            dataset = json.load(fh)

        orig_cache_file = ai_services.EMBEDDING_CACHE_FILE
        with tempfile.TemporaryDirectory() as tmp_dir:
            ai_services.EMBEDDING_CACHE_FILE = os.path.join(
                tmp_dir, "benchmark_embeddings.joblib"
            )
            try:
                results = self._run_benchmark(dataset)
            finally:
                ai_services.EMBEDDING_CACHE_FILE = orig_cache_file

        if options["as_json"]:
            self.stdout.write(json.dumps(results, indent=2, ensure_ascii=False))
            return

        self._print_summary_table(results)

    def _run_benchmark(self, dataset: dict) -> dict:
        with transaction.atomic():
            # Seed isolated benchmark records and roll back at the end
            hist_map = {}
            for s_idx, sup_data in enumerate(dataset["supervisors"]):
                dept, _ = Department.objects.get_or_create(name=sup_data["department"])
                sup, _ = User.objects.get_or_create(
                    email=f"__bench_sup_{s_idx}_{sup_data['email']}",
                    defaults={
                        "full_name": sup_data["full_name"],
                        "role": User.Role.SUPERVISOR,
                        "status": User.Status.ACTIVE,
                        "department": dept,
                        "academic_degree": sup_data["academic_degree"],
                        "expertise": sup_data["expertise"],
                        "max_supervision_load": sup_data["max_supervision_load"],
                    },
                )
                for i in range(sup_data.get("active_load", 0)):
                    load_leader = User.objects.create(
                        email=f"__bench_load_{s_idx}_{i}@su.edu.ye",
                        full_name=f"Bench Load {s_idx}-{i}",
                        role=User.Role.STUDENT,
                        status=User.Status.ACTIVE,
                        department=dept,
                    )
                    load_team = Team.objects.create(
                        name=f"__BenchLoad_{s_idx}_{i}", leader=load_leader
                    )
                    load_prop = Proposal.objects.create(
                        team=load_team,
                        title=f"__Bench Load Project {s_idx}-{i}",
                        domain=sup_data["department"],
                        abstract="Benchmark active load record.",
                        status=Proposal.Status.APPROVED,
                    )
                    Project.objects.create(
                        proposal=load_prop,
                        team=load_team,
                        supervisor=sup,
                        status=Project.Status.IN_PROGRESS,
                    )

            for hist in dataset["historical_proposals"]:
                leader = User.objects.create(
                    email=f"__bench_hist_{hist['id']}@su.edu.ye",
                    full_name=f"{hist['team_name']} Leader",
                    role=User.Role.STUDENT,
                    status=User.Status.ACTIVE,
                )
                team = Team.objects.create(
                    name=f"__Bench_{hist['team_name']}", leader=leader
                )
                team.add_member(leader, status=TeamMember.Status.APPROVED)
                prop = Proposal.objects.create(
                    team=team,
                    title=hist["title"],
                    domain=hist["domain"],
                    abstract=hist["abstract"],
                    status=Proposal.Status.APPROVED,
                )
                hist_map[hist["id"]] = prop

            # Warm up model outside per-query latency measurement
            MashrooiAIEngine.get_model()

            uc16_top1_hits = 0
            uc16_flag_hits = 0
            uc16_latencies = []
            uc16_details = []

            uc07_p1_hits = 0
            uc07_latencies = []
            uc07_details = []

            queries = dataset["evaluation_queries"]
            for q_idx, query in enumerate(queries):
                q_leader = User.objects.create(
                    email=f"__bench_q_{q_idx}@su.edu.ye",
                    full_name=f"Bench Query {q_idx}",
                    role=User.Role.STUDENT,
                    status=User.Status.ACTIVE,
                )
                q_team = Team.objects.create(
                    name=f"__BenchQuery_{q_idx}", leader=q_leader
                )
                q_prop = Proposal.objects.create(
                    team=q_team,
                    title=query["title"],
                    domain=query["domain"],
                    abstract=query["abstract"],
                    status=Proposal.Status.PENDING_REVIEW,
                )

                # UC-16 Plagiarism Check
                t0 = time.perf_counter()
                report = MashrooiAIEngine.run_plagiarism_check(q_prop)
                uc16_ms = (time.perf_counter() - t0) * 1000.0
                uc16_latencies.append(uc16_ms)

                expected_hist = hist_map.get(query["expected_top_historical"])
                expected_id = str(expected_hist.proposal_id) if expected_hist else None
                top_id = (
                    report.matched_sources[0]["proposal_id"]
                    if report.matched_sources
                    else None
                )
                top1_ok = top_id == expected_id
                flag_ok = report.is_flagged == query["expect_flagged"]
                if top1_ok:
                    uc16_top1_hits += 1
                if flag_ok:
                    uc16_flag_hits += 1

                uc16_details.append(
                    {
                        "id": query["id"],
                        "top1_match": top1_ok,
                        "flag_match": flag_ok,
                        "is_flagged": report.is_flagged,
                        "overall_similarity": report.overall_similarity,
                        "latency_ms": round(uc16_ms, 2),
                    }
                )

                # UC-07 Supervisor Matching
                t0 = time.perf_counter()
                suggestions = MashrooiAIEngine.generate_supervisor_suggestions(q_prop)
                uc07_ms = (time.perf_counter() - t0) * 1000.0
                uc07_latencies.append(uc07_ms)

                top_dept = (
                    suggestions[0].supervisor.department.name
                    if suggestions and suggestions[0].supervisor.department
                    else None
                )
                dept_ok = top_dept == query["expected_top_supervisor_dept"]
                if dept_ok:
                    uc07_p1_hits += 1

                uc07_details.append(
                    {
                        "id": query["id"],
                        "expected_dept": query["expected_top_supervisor_dept"],
                        "predicted_dept": top_dept,
                        "precision_at_1": dept_ok,
                        "latency_ms": round(uc07_ms, 2),
                    }
                )

                # Prevent evaluated query proposals from appearing in subsequent queries' candidate pool
                q_prop.status = Proposal.Status.DRAFT
                q_prop.save(update_fields=["status"])

            transaction.set_rollback(True)

        total = len(queries) or 1
        return {
            "dataset": dataset.get("dataset_name", "mashrooi_dataset"),
            "version": dataset.get("version", ""),
            "queries_count": len(queries),
            "uc16": {
                "top1_accuracy": round(uc16_top1_hits / total, 4),
                "flagging_accuracy": round(uc16_flag_hits / total, 4),
                "avg_latency_ms": round(sum(uc16_latencies) / total, 2),
                "details": uc16_details,
            },
            "uc07": {
                "precision_at_1": round(uc07_p1_hits / total, 4),
                "avg_latency_ms": round(sum(uc07_latencies) / total, 2),
                "details": uc07_details,
            },
        }

    def _print_summary_table(self, results: dict) -> None:
        uc16 = results["uc16"]
        uc07 = results["uc07"]
        n = results["queries_count"]

        self.stdout.write("")
        self.stdout.write(
            f"Mashrooi AI Benchmark ({results['dataset']} v{results['version']}, N={n})"
        )
        self.stdout.write("=" * 68)
        self.stdout.write(f"{'Use Case':<28} | {'Metric':<22} | {'Value':>12}")
        self.stdout.write("-" * 68)
        self.stdout.write(
            f"{'UC-16 Plagiarism Check':<28} | {'Top-1 Match Accuracy':<22} | {uc16['top1_accuracy'] * 100:>11.1f}%"
        )
        self.stdout.write(
            f"{'UC-16 Plagiarism Check':<28} | {'Flagging Accuracy':<22} | {uc16['flagging_accuracy'] * 100:>11.1f}%"
        )
        self.stdout.write(
            f"{'UC-16 Plagiarism Check':<28} | {'Avg Latency (ms)':<22} | {uc16['avg_latency_ms']:>12.2f}"
        )
        self.stdout.write("-" * 68)
        self.stdout.write(
            f"{'UC-07 Supervisor Match':<28} | {'Dept Precision@1':<22} | {uc07['precision_at_1'] * 100:>11.1f}%"
        )
        self.stdout.write(
            f"{'UC-07 Supervisor Match':<28} | {'Avg Latency (ms)':<22} | {uc07['avg_latency_ms']:>12.2f}"
        )
        self.stdout.write("=" * 68)
        self.stdout.write("")
