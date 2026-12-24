import json
from collections import Counter
from pathlib import Path
from django.conf import settings
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import (
    Defense,
    DocumentQualityReport,
    DocumentVersion,
    Evaluation,
    EvaluationRubric,
    Milestone,
    PlagiarismReport,
    Project,
    SubmissionWindow,
    SupervisorSuggestion,
    Task,
    TeamMember,
)


def get_ai_quality_metrics() -> dict:
    """Compute AI plagiarism distribution and document template quality analytics."""
    plagiarism_agg = PlagiarismReport.objects.aggregate(
        total=Count("report_id"),
        flagged=Count("report_id", filter=Q(is_flagged=True)),
        avg_similarity=Avg("overall_similarity"),
        low_count=Count("report_id", filter=Q(overall_similarity__lt=15.0)),
        moderate_count=Count(
            "report_id",
            filter=Q(overall_similarity__gte=15.0, overall_similarity__lt=35.0),
        ),
        high_count=Count("report_id", filter=Q(overall_similarity__gte=35.0)),
    )

    total_plagiarism = plagiarism_agg["total"] or 0
    flagged_count = plagiarism_agg["flagged"] or 0
    flagged_pct = (
        round((flagged_count / total_plagiarism) * 100.0, 1) if total_plagiarism else 0.0
    )
    avg_similarity = round(float(plagiarism_agg["avg_similarity"] or 0.0), 1)

    similarity_chart = {
        "labels": [_("0–15% (Low)"), _("15–35% (Moderate)"), _("35%+ (High)")],
        "counts": [
            plagiarism_agg["low_count"] or 0,
            plagiarism_agg["moderate_count"] or 0,
            plagiarism_agg["high_count"] or 0,
        ],
    }

    flagged_proposals = list(
        PlagiarismReport.objects.filter(is_flagged=True)
        .select_related("proposal", "proposal__team", "proposal__team__leader__department")
        .order_by("-overall_similarity", "-generated_at")[:25]
    )

    quality_agg = DocumentQualityReport.objects.aggregate(
        total=Count("quality_id"),
        compliant=Count("quality_id", filter=Q(is_compliant=True)),
        avg_score=Avg("quality_score"),
    )
    total_quality_reports = quality_agg["total"] or 0
    compliant_count = quality_agg["compliant"] or 0
    compliance_rate = (
        round((compliant_count / total_quality_reports) * 100.0, 1)
        if total_quality_reports
        else 0.0
    )
    avg_quality_score = round(float(quality_agg["avg_score"] or 0.0), 1)

    trend_qs = (
        DocumentQualityReport.objects.annotate(eval_date=TruncDate("evaluated_at"))
        .values("eval_date")
        .annotate(avg_score=Avg("quality_score"), count=Count("quality_id"))
        .order_by("eval_date")
    )
    quality_trend_chart = {
        "labels": [
            row["eval_date"].strftime("%Y-%m-%d") for row in trend_qs if row["eval_date"]
        ],
        "scores": [
            round(float(row["avg_score"] or 0.0), 1)
            for row in trend_qs
            if row["eval_date"]
        ],
    }

    structural_counter: Counter[str] = Counter()
    formatting_counter: Counter[str] = Counter()
    for section_checks, formatting_checks in DocumentQualityReport.objects.values_list(
        "section_checks", "formatting_checks"
    ):
        for item in section_checks or []:
            if isinstance(item, dict) and item.get("present") is False:
                name = item.get("section") or _("Unnamed Section")
                structural_counter[name] += 1
        for item in formatting_checks or []:
            if isinstance(item, dict) and item.get("passed") is False:
                name = item.get("criterion") or _("Unnamed Criterion")
                formatting_counter[name] += 1

    recurring_structural_issues = [
        {"name": name, "count": count, "category": _("Structural")}
        for name, count in structural_counter.most_common(8)
    ]
    recurring_formatting_issues = [
        {"name": name, "count": count, "category": _("Formatting")}
        for name, count in formatting_counter.most_common(8)
    ]
    recurring_issues = sorted(
        recurring_structural_issues + recurring_formatting_issues,
        key=lambda x: x["count"],
        reverse=True,
    )[:10]

    return {
        "total_plagiarism_reports": total_plagiarism,
        "flagged_count": flagged_count,
        "flagged_pct": flagged_pct,
        "avg_similarity": avg_similarity,
        "similarity_chart": similarity_chart,
        "flagged_proposals": flagged_proposals,
        "total_quality_reports": total_quality_reports,
        "compliant_count": compliant_count,
        "compliance_rate": compliance_rate,
        "avg_quality_score": avg_quality_score,
        "quality_trend_chart": quality_trend_chart,
        "recurring_structural_issues": recurring_structural_issues,
        "recurring_formatting_issues": recurring_formatting_issues,
        "recurring_issues": recurring_issues,
    }


def get_evaluation_defense_metrics(user=None) -> dict:
    """Compute rubric criteria averages, grade distribution, department comparisons, and defense stats."""
    is_committee_scoped = (
        user is not None
        and getattr(user, "role", None) == "COMMITTEE"
        and not getattr(user, "is_superuser", False)
    )

    if is_committee_scoped:
        evaluations_qs = Evaluation.objects.filter(
            Q(evaluator=user)
            | Q(project__defense_schedule__committee_members__member=user)
        ).distinct()
        defenses_qs = Defense.objects.filter(
            Q(committee_members__member=user) | Q(project__evaluations__evaluator=user)
        ).distinct()
    else:
        evaluations_qs = Evaluation.objects.all()
        defenses_qs = Defense.objects.all()

    eval_agg = evaluations_qs.aggregate(
        total=Count("evaluation_id"),
        avg_total=Avg("total_score"),
    )
    total_evaluations = eval_agg["total"] or 0
    avg_total_score = round(float(eval_agg["avg_total"] or 0.0), 1)

    active_rubric = EvaluationRubric.objects.filter(is_active=True).first()
    rubric_order = []
    rubric_max_map = {}
    if active_rubric and isinstance(active_rubric.criteria, list):
        for crit in active_rubric.criteria:
            if isinstance(crit, dict) and crit.get("name"):
                name = crit["name"]
                rubric_order.append(name)
                rubric_max_map[name] = float(crit.get("max_score") or 0)

    criterion_sums: dict[str, float] = {}
    criterion_counts: dict[str, int] = {}
    grade_buckets = {
        "90–100 (A)": 0,
        "80–89 (B)": 0,
        "70–79 (C)": 0,
        "60–69 (D)": 0,
        "< 60 (F)": 0,
    }

    for scores, total_score in evaluations_qs.values_list("scores", "total_score"):
        if isinstance(scores, dict):
            for key, val in scores.items():
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    continue
                criterion_sums[key] = criterion_sums.get(key, 0.0) + num
                criterion_counts[key] = criterion_counts.get(key, 0) + 1

        score_val = float(total_score or 0.0)
        if score_val >= 90.0:
            grade_buckets["90–100 (A)"] += 1
        elif score_val >= 80.0:
            grade_buckets["80–89 (B)"] += 1
        elif score_val >= 70.0:
            grade_buckets["70–79 (C)"] += 1
        elif score_val >= 60.0:
            grade_buckets["60–69 (D)"] += 1
        else:
            grade_buckets["< 60 (F)"] += 1

    ordered_keys = list(rubric_order)
    for k in criterion_sums:
        if k not in ordered_keys:
            ordered_keys.append(k)

    rubric_averages = []
    for key in ordered_keys:
        cnt = criterion_counts.get(key, 0)
        avg_val = round(criterion_sums[key] / cnt, 1) if cnt else 0.0
        rubric_averages.append(
            {
                "name": key,
                "avg_score": avg_val,
                "max_score": rubric_max_map.get(key),
            }
        )

    rubric_chart = {
        "labels": [r["name"] for r in rubric_averages],
        "scores": [r["avg_score"] for r in rubric_averages],
    }

    grade_chart = {
        "labels": [
            _("90–100 (A)"),
            _("80–89 (B)"),
            _("70–79 (C)"),
            _("60–69 (D)"),
            _("< 60 (F)"),
        ],
        "counts": list(grade_buckets.values()),
    }

    dept_qs = (
        evaluations_qs.values("project__team__leader__department__name")
        .annotate(avg_score=Avg("total_score"), eval_count=Count("evaluation_id"))
        .order_by("-avg_score")
    )
    department_comparisons = [
        {
            "department": row["project__team__leader__department__name"] or _("Unassigned"),
            "avg_score": round(float(row["avg_score"] or 0.0), 1),
            "eval_count": row["eval_count"],
        }
        for row in dept_qs
    ]
    dept_score_chart = {
        "labels": [d["department"] for d in department_comparisons],
        "scores": [d["avg_score"] for d in department_comparisons],
    }

    defense_status_counts = dict(
        defenses_qs.values_list("status").annotate(count=Count("defense_id"))
    )
    completed_defenses = defense_status_counts.get("COMPLETED", 0)
    scheduled_defenses = defense_status_counts.get("SCHEDULED", 0) + defense_status_counts.get(
        "RESCHEDULED", 0
    )
    cancelled_defenses = defense_status_counts.get("CANCELLED", 0)
    total_defenses = sum(defense_status_counts.values())
    defense_completion_rate = (
        round((completed_defenses / total_defenses) * 100.0, 1)
        if total_defenses
        else 0.0
    )

    defense_chart = {
        "labels": [_("Completed"), _("Scheduled / Rescheduled"), _("Cancelled")],
        "counts": [completed_defenses, scheduled_defenses, cancelled_defenses],
    }

    return {
        "total_evaluations": total_evaluations,
        "avg_total_score": avg_total_score,
        "rubric_averages": rubric_averages,
        "rubric_chart": rubric_chart,
        "grade_chart": grade_chart,
        "department_comparisons": department_comparisons,
        "dept_score_chart": dept_score_chart,
        "total_defenses": total_defenses,
        "completed_defenses": completed_defenses,
        "scheduled_defenses": scheduled_defenses,
        "cancelled_defenses": cancelled_defenses,
        "defense_completion_rate": defense_completion_rate,
        "defense_chart": defense_chart,
        "is_committee_scoped": is_committee_scoped,
    }


def get_supervisor_metrics(user) -> dict:
    """Compute supervision workload, project progress, pending reviews, and deadlines for a supervisor."""
    today = timezone.now().date()
    projects = list(
        Project.objects.filter(supervisor=user)
        .select_related("proposal", "team", "team__leader__department", "defense_schedule")
        .prefetch_related("milestones")
        .order_by("-started_at")
    )

    active_projects_count = sum(
        1 for p in projects if p.status in (Project.Status.APPROVED, Project.Status.IN_PROGRESS)
    )
    max_capacity = user.max_supervision_load or 5
    workload_pct = round(min(100.0, (active_projects_count / max_capacity) * 100.0), 1)

    pending_feedback_versions = list(
        DocumentVersion.objects.filter(document__project__supervisor=user)
        .exclude(feedbacks__user=user)
        .select_related(
            "document",
            "document__project",
            "document__project__proposal",
            "uploaded_by",
        )
        .order_by("-uploaded_at")[:15]
    )
    pending_project_ids = {v.document.project_id for v in pending_feedback_versions}

    non_compliant_project_ids = set(
        DocumentQualityReport.objects.filter(
            document_version__document__project__supervisor=user,
            is_compliant=False,
        ).values_list("document_version__document__project_id", flat=True)
    )

    total_milestones = 0
    completed_milestones = 0
    project_progress = []
    attention_projects = []

    for proj in projects:
        milestones = list(proj.milestones.all())
        m_total = len(milestones)
        m_done = sum(1 for m in milestones if m.status == Milestone.Status.COMPLETED)
        m_overdue = sum(
            1
            for m in milestones
            if m.status == Milestone.Status.OVERDUE
            or (m.status != Milestone.Status.COMPLETED and m.due_date < today)
        )
        total_milestones += m_total
        completed_milestones += m_done
        pct = round((m_done / m_total) * 100.0, 1) if m_total else 0.0

        has_pending_review = proj.project_id in pending_project_ids
        has_quality_issue = proj.project_id in non_compliant_project_ids

        row = {
            "project": proj,
            "total_milestones": m_total,
            "completed_milestones": m_done,
            "overdue_milestones": m_overdue,
            "completion_pct": pct,
            "has_pending_review": has_pending_review,
            "has_quality_issue": has_quality_issue,
        }
        project_progress.append(row)
        if m_overdue > 0 or has_pending_review or has_quality_issue:
            attention_projects.append(row)

    overall_milestone_rate = (
        round((completed_milestones / total_milestones) * 100.0, 1)
        if total_milestones
        else 0.0
    )

    upcoming_deadlines = list(
        Milestone.objects.filter(project__supervisor=user, due_date__gte=today)
        .exclude(status=Milestone.Status.COMPLETED)
        .select_related("project", "project__proposal")
        .order_by("due_date")[:10]
    )

    progress_chart = {
        "labels": [r["project"].proposal.title[:28] for r in project_progress],
        "percentages": [r["completion_pct"] for r in project_progress],
    }

    return {
        "total_projects": len(projects),
        "active_projects_count": active_projects_count,
        "max_capacity": max_capacity,
        "workload_pct": workload_pct,
        "overall_milestone_rate": overall_milestone_rate,
        "project_progress": project_progress,
        "progress_chart": progress_chart,
        "pending_feedback_versions": pending_feedback_versions,
        "pending_feedback_count": len(pending_feedback_versions),
        "attention_projects": attention_projects,
        "upcoming_deadlines": upcoming_deadlines,
    }


def get_student_progress_metrics(user) -> dict:
    """Compute milestone completion, task breakdown, quality progression, and deadlines for a student."""
    membership = (
        TeamMember.objects.select_related("team")
        .filter(user=user, status=TeamMember.Status.APPROVED)
        .first()
    )
    team = membership.team if membership else None
    project = (
        Project.objects.select_related("proposal", "supervisor", "team", "defense_schedule")
        .filter(team=team)
        .first()
        if team
        else None
    )

    if not project:
        return {
            "has_project": False,
            "team": team,
            "project": None,
            "total_milestones": 0,
            "completed_milestones": 0,
            "remaining_milestones": 0,
            "overdue_milestones": 0,
            "milestone_completion_pct": 0.0,
            "task_counts": {"TODO": 0, "IN_PROGRESS": 0, "DONE": 0},
            "total_tasks": 0,
            "task_chart": {
                "labels": [_("To Do"), _("In Progress"), _("Done")],
                "counts": [0, 0, 0],
            },
            "quality_reports": [],
            "quality_chart": {"labels": [], "scores": []},
            "upcoming_deadlines": [],
        }

    today = timezone.now().date()
    milestones = list(project.milestones.all().order_by("due_date"))
    total_milestones = len(milestones)
    completed_milestones = sum(
        1 for m in milestones if m.status == Milestone.Status.COMPLETED
    )
    remaining_milestones = total_milestones - completed_milestones
    overdue_milestones = sum(
        1
        for m in milestones
        if m.status == Milestone.Status.OVERDUE
        or (m.status != Milestone.Status.COMPLETED and m.due_date < today)
    )
    milestone_completion_pct = (
        round((completed_milestones / total_milestones) * 100.0, 1)
        if total_milestones
        else 0.0
    )

    task_raw = dict(
        Task.objects.filter(milestone__project=project)
        .values_list("status")
        .annotate(count=Count("task_id"))
    )
    task_counts = {
        "TODO": task_raw.get(Task.Status.TODO, 0),
        "IN_PROGRESS": task_raw.get(Task.Status.IN_PROGRESS, 0),
        "DONE": task_raw.get(Task.Status.DONE, 0),
    }
    total_tasks = sum(task_counts.values())
    task_chart = {
        "labels": [_("To Do"), _("In Progress"), _("Done")],
        "counts": [
            task_counts["TODO"],
            task_counts["IN_PROGRESS"],
            task_counts["DONE"],
        ],
    }

    quality_reports = list(
        DocumentQualityReport.objects.filter(document_version__document__project=project)
        .select_related("document_version", "document_version__document")
        .order_by("document_version__uploaded_at")
    )
    quality_chart = {
        "labels": [
            f"{qr.document_version.document.title[:22]} v{qr.document_version.version_number}"
            for qr in quality_reports
        ],
        "scores": [round(float(qr.quality_score), 1) for qr in quality_reports],
    }

    upcoming_deadlines = [
        m
        for m in milestones
        if m.status != Milestone.Status.COMPLETED and m.due_date >= today
    ][:10]

    return {
        "has_project": True,
        "team": team,
        "project": project,
        "total_milestones": total_milestones,
        "completed_milestones": completed_milestones,
        "remaining_milestones": remaining_milestones,
        "overdue_milestones": overdue_milestones,
        "milestone_completion_pct": milestone_completion_pct,
        "task_counts": task_counts,
        "total_tasks": total_tasks,
        "task_chart": task_chart,
        "quality_reports": quality_reports,
        "quality_chart": quality_chart,
        "upcoming_deadlines": upcoming_deadlines,
    }


def get_ai_model_comparison_metrics() -> dict:
    """Return comparison profiles, live usage stats, and benchmark dataset info for Mashrooi AI models."""
    active_model = SubmissionWindow.get_active_ai_model()

    dataset_stats = {"supervisors": 0, "historical_proposals": 0, "evaluation_queries": 0}
    dataset_path = Path(settings.BASE_DIR) / "ai_engine" / "data" / "mashrooi_dataset.json"
    if dataset_path.exists():
        try:
            data = json.loads(dataset_path.read_text(encoding="utf-8"))
            dataset_stats = {
                "supervisors": len(data.get("supervisors", [])),
                "historical_proposals": len(data.get("historical_proposals", [])),
                "evaluation_queries": len(data.get("evaluation_queries", [])),
            }
        except (OSError, ValueError):
            pass

    model_profiles = [
        {
            "key": SubmissionWindow.AIModelChoice.MINILM_TFIDF,
            "name": _("MiniLM-L12-v2 + TF-IDF (Baseline)"),
            "branch": "main",
            "semantic_backbone": "paraphrase-multilingual-MiniLM-L12-v2",
            "lexical_layer": _("TF-IDF Cosine Similarity"),
            "arabic_support": _("Multilingual Dense Embeddings"),
            "speed_tier": _("Fast (~Low CPU/RAM)"),
            "speed_score": 92,
            "arabic_score": 78,
            "precision_score": 80,
            "summary": _(
                "Balanced baseline combining multilingual Sentence-BERT embeddings with character/word TF-IDF lexical matching."
            ),
            "best_for": _("General-purpose deployments with limited CPU/RAM resources."),
        },
        {
            "key": SubmissionWindow.AIModelChoice.MINILM_BM25,
            "name": _("MiniLM-L12-v2 + Bilingual BM25"),
            "branch": "feature/ai-bm25",
            "semantic_backbone": "paraphrase-multilingual-MiniLM-L12-v2",
            "lexical_layer": _("BM25Okapi + Arabic Normalization"),
            "arabic_support": _("Diacritics & Letter Normalization (أ/إ/آ, ى, ة)"),
            "speed_tier": _("Fast (~Low CPU/RAM)"),
            "speed_score": 90,
            "arabic_score": 91,
            "precision_score": 87,
            "summary": _(
                "Upgrades lexical matching with bilingual BM25 tokenization, Arabic diacritic stripping, and orthographic normalization."
            ),
            "best_for": _("Bilingual Arabic/English proposals with domain-specific terminology."),
        },
        {
            "key": SubmissionWindow.AIModelChoice.MINILM_BGE_RERANKER,
            "name": _("MiniLM-L12-v2 + BGE CrossEncoder Reranker"),
            "branch": "feature/ai-bge-reranker",
            "semantic_backbone": "paraphrase-multilingual-MiniLM-L12-v2",
            "lexical_layer": _("BAAI/bge-reranker-v2-m3 CrossEncoder + TF-IDF"),
            "arabic_support": _("Deep Cross-Attention Multilingual Reranking"),
            "speed_tier": _("Moderate (Higher Compute)"),
            "speed_score": 68,
            "arabic_score": 94,
            "precision_score": 95,
            "summary": _(
                "Two-stage retrieval and CrossEncoder reranking for maximum semantic precision on complex similarity and supervisor matching."
            ),
            "best_for": _("High-accuracy plagiarism auditing and fine-grained supervisor ranking."),
        },
    ]

    comparison_chart = {
        "labels": [m["name"] for m in model_profiles],
        "precision": [m["precision_score"] for m in model_profiles],
        "arabic": [m["arabic_score"] for m in model_profiles],
        "speed": [m["speed_score"] for m in model_profiles],
    }

    return {
        "active_model": active_model,
        "model_profiles": model_profiles,
        "comparison_chart": comparison_chart,
        "dataset_stats": dataset_stats,
        "total_plagiarism_reports": PlagiarismReport.objects.count(),
        "total_supervisor_suggestions": SupervisorSuggestion.objects.count(),
    }
