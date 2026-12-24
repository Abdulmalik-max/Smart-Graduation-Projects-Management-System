from datetime import timedelta

from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import AuditLog, Department, User

from .models import (
    BackgroundJob,
    Defense,
    DocumentVersion,
    Evaluation,
    Milestone,
    Notification,
    Project,
    Proposal,
    SubmissionWindow,
    Task,
    TeamMember,
)

SUPERVISOR_MAX_CAPACITY = 5


def get_operational_dashboard_context(user, issue_filter: str = "", search_query: str = "") -> dict:
    """Build role-tailored operational dashboard context for the authenticated user."""
    today = timezone.localdate()
    submission_window = (
        SubmissionWindow.objects.filter(is_active=True)
        .order_by("-proposal_deadline")
        .first()
    )
    submission_is_open = submission_window.is_open() if submission_window else False

    notifications_qs = Notification.objects.filter(user=user).order_by("-created_at")
    unread_notifications_count = notifications_qs.filter(is_read=False).count()
    recent_notifications = list(notifications_qs[:6])

    if user.role == User.Role.COORDINATOR:
        role_context = _get_coordinator_operational_context(
            user, today, issue_filter=issue_filter, search_query=search_query
        )
    elif user.role == User.Role.ADMIN:
        role_context = _get_admin_operational_context(
            user, today, issue_filter=issue_filter, search_query=search_query
        )
    else:
        role_builders = {
            User.Role.STUDENT: _get_student_operational_context,
            User.Role.SUPERVISOR: _get_supervisor_operational_context,
            User.Role.COMMITTEE: _get_committee_operational_context,
        }
        builder = role_builders.get(user.role, _get_student_operational_context)
        role_context = builder(user, today)

    return {
        "today": today,
        "submission_window": submission_window,
        "submission_is_open": submission_is_open,
        "unread_notifications_count": unread_notifications_count,
        "recent_notifications": recent_notifications,
        **role_context,
    }


def _get_student_operational_context(user, today) -> dict:
    membership = (
        TeamMember.objects.select_related("team", "team__leader")
        .filter(user=user)
        .order_by("-joined_at")
        .first()
    )
    approved_membership = (
        TeamMember.objects.select_related("team", "team__leader")
        .filter(user=user, status=TeamMember.Status.APPROVED)
        .first()
    )
    team = approved_membership.team if approved_membership else (membership.team if membership else None)
    is_approved_member = approved_membership is not None
    is_team_leader = bool(team and team.leader_id == user.user_id)

    pending_join_requests = []
    latest_proposal = None
    project = None
    overdue_milestones = []
    upcoming_milestones = []
    open_tasks = []
    recent_doc_versions = []
    upcoming_defense = None

    if team and is_approved_member:
        if is_team_leader:
            pending_join_requests = list(
                TeamMember.objects.select_related("user")
                .filter(team=team, status=TeamMember.Status.PENDING)
                .order_by("joined_at")
            )

        latest_proposal = (
            Proposal.objects.filter(team=team)
            .select_related("reviewed_by")
            .order_by("-submitted_at")
            .first()
        )
        project = (
            Project.objects.select_related("proposal", "supervisor", "supervisor__department")
            .filter(team=team)
            .first()
        )

    if project:
        milestones_qs = (
            Milestone.objects.filter(project=project)
            .exclude(status=Milestone.Status.COMPLETED)
            .order_by("due_date")
        )
        overdue_milestones = list(milestones_qs.filter(due_date__lt=today)[:5])
        upcoming_milestones = list(
            milestones_qs.filter(due_date__gte=today, due_date__lte=today + timedelta(days=7))[:5]
        )

        open_tasks = list(
            Task.objects.select_related("milestone", "assigned_to")
            .filter(milestone__project=project)
            .exclude(status=Task.Status.DONE)
            .filter(Q(assigned_to=user) | Q(assigned_to__isnull=True))
            .order_by("due_date", "created_at")[:8]
        )

        recent_doc_versions = list(
            DocumentVersion.objects.select_related("document", "quality_report", "uploaded_by")
            .annotate(feedback_count=Count("feedbacks"))
            .filter(document__project=project)
            .order_by("-uploaded_at")[:5]
        )

        upcoming_defense = (
            Defense.objects.select_related("project", "project__proposal")
            .prefetch_related("committee_members__member")
            .filter(project=project, status__in=["SCHEDULED", "RESCHEDULED"])
            .first()
        )

    return {
        "dashboard_role": User.Role.STUDENT,
        "membership": membership,
        "team": team,
        "is_approved_member": is_approved_member,
        "is_team_leader": is_team_leader,
        "pending_join_requests": pending_join_requests,
        "latest_proposal": latest_proposal,
        "project": project,
        "overdue_milestones": overdue_milestones,
        "upcoming_milestones": upcoming_milestones,
        "open_tasks": open_tasks,
        "recent_doc_versions": recent_doc_versions,
        "upcoming_defense": upcoming_defense,
    }


def _get_supervisor_operational_context(user, today) -> dict:
    supervised_projects = list(
        Project.objects.select_related("proposal", "team")
        .filter(
            supervisor=user,
            status__in=[Project.Status.APPROVED, Project.Status.IN_PROGRESS],
        )
        .order_by("-started_at")
    )
    active_projects_count = len(supervised_projects)
    workload_pct = min(round((active_projects_count / SUPERVISOR_MAX_CAPACITY) * 100), 100)

    pending_proposals_qs = Proposal.objects.select_related("team", "team__leader").filter(
        status__in=[
            Proposal.Status.PENDING_REVIEW,
            Proposal.Status.REVISION_REQUIRED,
        ]
    )
    if user.department_id:
        pending_proposals_qs = pending_proposals_qs.filter(
            Q(team__leader__department=user.department) | Q(team__leader__department__isnull=True)
        )
    pending_proposals = list(pending_proposals_qs.order_by("-submitted_at")[:6])

    pending_doc_reviews = list(
        DocumentVersion.objects.select_related(
            "document", "document__project", "document__project__proposal", "uploaded_by", "quality_report"
        )
        .filter(document__project__supervisor=user)
        .exclude(feedbacks__user=user)
        .order_by("-uploaded_at")[:8]
    )

    milestones_qs = (
        Milestone.objects.select_related("project", "project__proposal", "project__team")
        .filter(project__supervisor=user)
        .exclude(status=Milestone.Status.COMPLETED)
        .order_by("due_date")
    )
    overdue_milestones = list(milestones_qs.filter(due_date__lt=today)[:6])
    upcoming_milestones = list(
        milestones_qs.filter(due_date__gte=today, due_date__lte=today + timedelta(days=7))[:6]
    )

    upcoming_defenses = list(
        Defense.objects.select_related("project", "project__proposal", "project__team")
        .filter(
            Q(project__supervisor=user) | Q(committee_members__member=user),
            status__in=["SCHEDULED", "RESCHEDULED"],
            defense_date__gte=today,
        )
        .distinct()
        .order_by("defense_date", "defense_time")[:6]
    )

    return {
        "dashboard_role": User.Role.SUPERVISOR,
        "supervised_projects": supervised_projects,
        "active_projects_count": active_projects_count,
        "max_capacity": SUPERVISOR_MAX_CAPACITY,
        "workload_pct": workload_pct,
        "pending_proposals": pending_proposals,
        "pending_doc_reviews": pending_doc_reviews,
        "overdue_milestones": overdue_milestones,
        "upcoming_milestones": upcoming_milestones,
        "upcoming_defenses": upcoming_defenses,
    }


def _get_committee_operational_context(user, today) -> dict:
    upcoming_defenses = list(
        Defense.objects.select_related("project", "project__proposal", "project__team", "project__supervisor")
        .filter(
            committee_members__member=user,
            status__in=["SCHEDULED", "RESCHEDULED"],
            defense_date__gte=today,
        )
        .distinct()
        .order_by("defense_date", "defense_time")[:8]
    )

    pending_evaluations = list(
        Project.objects.select_related("proposal", "team", "supervisor", "defense_schedule")
        .filter(defense_schedule__committee_members__member=user)
        .exclude(evaluations__evaluator=user)
        .distinct()
        .order_by("defense_schedule__defense_date", "defense_schedule__defense_time")[:8]
    )

    recent_evaluations = list(
        Evaluation.objects.select_related("project", "project__proposal", "project__team")
        .filter(evaluator=user)
        .order_by("-evaluated_at")[:6]
    )

    return {
        "dashboard_role": User.Role.COMMITTEE,
        "upcoming_defenses": upcoming_defenses,
        "pending_evaluations": pending_evaluations,
        "recent_evaluations": recent_evaluations,
    }


def _get_coordinator_operational_context(
    user, today, issue_filter: str = "", search_query: str = ""
) -> dict:
    # 1. Clickable KPIs
    unassigned_students = list(
        User.objects.select_related("department")
        .filter(role=User.Role.STUDENT, status=User.Status.ACTIVE)
        .exclude(team_memberships__status=TeamMember.Status.APPROVED)
        .order_by("full_name")
    )
    unassigned_students_count = len(unassigned_students)

    unassigned_projects = list(
        Project.objects.select_related("proposal", "team")
        .filter(
            supervisor__isnull=True,
            status__in=[Project.Status.APPROVED, Project.Status.IN_PROGRESS],
        )
        .order_by("-started_at")
    )
    unassigned_projects_count = len(unassigned_projects)
    unassigned_total_count = unassigned_students_count + unassigned_projects_count

    pending_proposals = list(
        Proposal.objects.select_related("team", "team__leader", "plagiarism_report")
        .filter(status__in=[Proposal.Status.PENDING_REVIEW, Proposal.Status.REVISION_REQUIRED])
        .order_by("submitted_at")
    )
    pending_proposals_count = len(pending_proposals)
    flagged_proposals_count = sum(
        1
        for p in pending_proposals
        if getattr(p, "plagiarism_report", None) and p.plagiarism_report.is_flagged
    )

    overdue_milestones_all = list(
        Milestone.objects.select_related(
            "project", "project__proposal", "project__team", "project__supervisor"
        )
        .filter(due_date__lt=today)
        .exclude(status=Milestone.Status.COMPLETED)
        .order_by("due_date")
    )
    overdue_milestones_count = len(overdue_milestones_all)
    window_start_72h = today - timedelta(days=3)
    overdue_deliverables_24_72h_count = len(
        {
            m.project_id
            for m in overdue_milestones_all
            if window_start_72h <= m.due_date < today
        }
    )

    active_projects = list(
        Project.objects.select_related(
            "proposal", "team", "supervisor", "defense_schedule"
        )
        .prefetch_related("defense_schedule__committee_members__member", "evaluations")
        .filter(status__in=[Project.Status.APPROVED, Project.Status.IN_PROGRESS])
        .order_by("-started_at")
    )
    unscheduled_projects = []
    for proj in active_projects:
        defense = getattr(proj, "defense_schedule", None)
        if (
            defense is None
            or not (defense.room or "").strip()
            or defense.committee_members.count() == 0
        ):
            unscheduled_projects.append(proj)
    unscheduled_defenses_count = len(unscheduled_projects)

    # 2. Advisor Workload & Capacity Tracker
    advisor_qs = (
        User.objects.filter(role=User.Role.SUPERVISOR, status=User.Status.ACTIVE)
        .select_related("department")
        .annotate(
            assigned_count=Count(
                "supervised_projects",
                filter=Q(
                    supervised_projects__status__in=[
                        Project.Status.APPROVED,
                        Project.Status.IN_PROGRESS,
                    ]
                ),
            )
        )
        .order_by("-assigned_count", "full_name")
    )
    available_advisors = list(advisor_qs)
    overloaded_advisor_ids = {
        adv.user_id for adv in available_advisors if adv.assigned_count >= SUPERVISOR_MAX_CAPACITY
    }
    advisor_workload_chart = {
        "labels": [adv.full_name or adv.email for adv in available_advisors[:12]],
        "counts": [adv.assigned_count for adv in available_advisors[:12]],
        "max_capacity": SUPERVISOR_MAX_CAPACITY,
        "overloaded": [
            adv.assigned_count >= SUPERVISOR_MAX_CAPACITY
            for adv in available_advisors[:12]
        ],
    }

    # 3. Live Action Queue (Exceptions only — healthy teams hidden)
    action_queue = []

    for m in overdue_milestones_all:
        days_late = (today - m.due_date).days
        action_queue.append(
            {
                "team_name": m.project.team.name,
                "project_title": m.project.proposal.title,
                "advisor_name": (
                    m.project.supervisor.full_name
                    if m.project.supervisor
                    else _("Unassigned")
                ),
                "advisor_id": str(m.project.supervisor_id) if m.project.supervisor_id else "",
                "issue_key": "missed_milestone",
                "issue_label": _("Missed Milestone"),
                "badge_class": "bg-danger-subtle text-danger",
                "days_overdue": days_late,
                "action_type": "send_reminder",
                "target_type": "milestone",
                "target_id": str(m.milestone_id),
                "detail_url": reverse("projects:milestones_dashboard", args=[m.project_id]),
                "context_note": m.title,
            }
        )

    for proj in unassigned_projects:
        action_queue.append(
            {
                "team_name": proj.team.name,
                "project_title": proj.proposal.title,
                "advisor_name": _("Unassigned"),
                "advisor_id": "",
                "issue_key": "unassigned_advisor",
                "issue_label": _("Unassigned Advisor"),
                "badge_class": "bg-warning-subtle text-dark",
                "days_overdue": None,
                "action_type": "assign_advisor",
                "target_type": "project",
                "target_id": str(proj.project_id),
                "detail_url": reverse("projects:supervisor_matching", args=[proj.proposal_id]),
                "context_note": proj.proposal.domain,
            }
        )

    for prop in pending_proposals:
        days_waiting = max((today - prop.submitted_at.date()).days, 0)
        action_queue.append(
            {
                "team_name": prop.team.name,
                "project_title": prop.title,
                "advisor_name": _("Pending"),
                "advisor_id": "",
                "issue_key": "proposal_pending",
                "issue_label": _("Proposal Pending"),
                "badge_class": "bg-primary-subtle text-primary",
                "days_overdue": days_waiting if days_waiting > 0 else 0,
                "action_type": "approve_proposal",
                "target_type": "proposal",
                "target_id": str(prop.proposal_id),
                "detail_url": reverse("projects:review_proposal", args=[prop.proposal_id]),
                "context_note": prop.get_status_display(),
            }
        )

    for proj in unscheduled_projects:
        action_queue.append(
            {
                "team_name": proj.team.name,
                "project_title": proj.proposal.title,
                "advisor_name": (
                    proj.supervisor.full_name if proj.supervisor else _("Unassigned")
                ),
                "advisor_id": str(proj.supervisor_id) if proj.supervisor_id else "",
                "issue_key": "defense_unscheduled",
                "issue_label": _("Unscheduled Defense"),
                "badge_class": "bg-info-subtle text-info",
                "days_overdue": None,
                "action_type": "schedule_defense",
                "target_type": "project",
                "target_id": str(proj.project_id),
                "detail_url": reverse("projects:schedule_defense", args=[proj.project_id]),
                "context_note": _("Missing date, room, or jury"),
            }
        )

    for proj in active_projects:
        if proj.supervisor_id and proj.supervisor_id in overloaded_advisor_ids:
            action_queue.append(
                {
                    "team_name": proj.team.name,
                    "project_title": proj.proposal.title,
                    "advisor_name": proj.supervisor.full_name,
                    "advisor_id": str(proj.supervisor_id),
                    "issue_key": "advisor_overload",
                    "issue_label": _("Advisor Overload"),
                    "badge_class": "bg-warning-subtle text-dark",
                    "days_overdue": None,
                    "action_type": "assign_advisor",
                    "target_type": "project",
                    "target_id": str(proj.project_id),
                    "detail_url": reverse("projects:supervisor_matching", args=[proj.proposal_id]),
                    "context_note": _("At or above capacity"),
                }
            )
        defense = getattr(proj, "defense_schedule", None)
        if (
            defense is not None
            and (defense.defense_date < today or defense.status == "COMPLETED")
            and proj.evaluations.count() == 0
        ):
            days_since_defense = max((today - defense.defense_date).days, 0)
            action_queue.append(
                {
                    "team_name": proj.team.name,
                    "project_title": proj.proposal.title,
                    "advisor_name": (
                        proj.supervisor.full_name if proj.supervisor else _("Unassigned")
                    ),
                    "advisor_id": str(proj.supervisor_id) if proj.supervisor_id else "",
                    "issue_key": "grade_missing",
                    "issue_label": _("Grade Missing"),
                    "badge_class": "bg-danger-subtle text-danger",
                    "days_overdue": days_since_defense,
                    "action_type": "send_reminder",
                    "target_type": "defense",
                    "target_id": str(proj.project_id),
                    "detail_url": reverse("projects:evaluate_project", args=[proj.project_id]),
                    "context_note": _("Defense completed without evaluation"),
                }
            )

    for stu in unassigned_students[:15]:
        action_queue.append(
            {
                "team_name": stu.full_name or stu.email,
                "project_title": _("No team assigned"),
                "advisor_name": "—",
                "advisor_id": "",
                "issue_key": "unassigned_student",
                "issue_label": _("Unassigned Student"),
                "badge_class": "bg-secondary-subtle text-secondary",
                "days_overdue": None,
                "action_type": "send_reminder",
                "target_type": "student",
                "target_id": str(stu.user_id),
                "detail_url": reverse("user_list"),
                "context_note": stu.student_id or stu.email,
            }
        )

    issue_filter_map = {
        "unassigned": {"unassigned_advisor", "unassigned_student"},
        "proposals": {"proposal_pending"},
        "overdue": {"missed_milestone"},
        "defenses": {"defense_unscheduled"},
        "overload": {"advisor_overload"},
        "grades": {"grade_missing"},
    }
    normalized_filter = (issue_filter or "").strip().lower()
    if normalized_filter in issue_filter_map:
        allowed_keys = issue_filter_map[normalized_filter]
        action_queue = [item for item in action_queue if item["issue_key"] in allowed_keys]
    elif normalized_filter and normalized_filter != "all":
        action_queue = [item for item in action_queue if item["issue_key"] == normalized_filter]

    normalized_q = (search_query or "").strip().lower()
    if normalized_q:
        action_queue = [
            item
            for item in action_queue
            if normalized_q in item["team_name"].lower()
            or normalized_q in item["project_title"].lower()
            or normalized_q in item["advisor_name"].lower()
            or normalized_q in str(item["issue_label"]).lower()
        ]

    # Sort exceptions: most overdue first, then time-neutral items
    action_queue.sort(
        key=lambda x: (x["days_overdue"] is None, -(x["days_overdue"] or 0))
    )

    # 4. Upcoming Defense & Milestone Schedule (next 7 days)
    week_end = today + timedelta(days=7)
    upcoming_defenses_7d = list(
        Defense.objects.select_related("project", "project__proposal", "project__team")
        .prefetch_related("committee_members__member")
        .filter(
            status__in=["SCHEDULED", "RESCHEDULED"],
            defense_date__gte=today,
            defense_date__lte=week_end,
        )
        .order_by("defense_date", "defense_time")
    )
    upcoming_milestones_7d = list(
        Milestone.objects.select_related("project", "project__proposal", "project__team")
        .filter(due_date__gte=today, due_date__lte=week_end)
        .exclude(status=Milestone.Status.COMPLETED)
        .order_by("due_date")
    )

    schedule_agenda = []
    for d in upcoming_defenses_7d:
        jury_names = [cm.member.full_name for cm in d.committee_members.all()]
        has_room = bool((d.room or "").strip())
        if has_room and jury_names:
            readiness_label = _("Ready")
            readiness_class = "bg-success-subtle text-success"
        elif not jury_names:
            readiness_label = _("Needs Jury")
            readiness_class = "bg-warning-subtle text-dark"
        else:
            readiness_label = _("Needs Room")
            readiness_class = "bg-danger-subtle text-danger"
        schedule_agenda.append(
            {
                "kind": "defense",
                "date": d.defense_date,
                "time_str": d.defense_time.strftime("%H:%M"),
                "title": d.project.proposal.title,
                "team_name": d.project.team.name,
                "room": d.room or _("TBD"),
                "jury_names": jury_names,
                "readiness_label": readiness_label,
                "readiness_class": readiness_class,
                "url": reverse("projects:schedule_defense", args=[d.project_id]),
            }
        )
    for m in upcoming_milestones_7d:
        schedule_agenda.append(
            {
                "kind": "milestone",
                "date": m.due_date,
                "time_str": _("Due"),
                "title": m.title,
                "team_name": m.project.team.name,
                "room": m.project.proposal.title,
                "jury_names": [],
                "readiness_label": m.get_status_display(),
                "readiness_class": "bg-primary-subtle text-primary",
                "url": reverse("projects:milestones_dashboard", args=[m.project_id]),
            }
        )
    schedule_agenda.sort(key=lambda item: (item["date"], 0 if item["kind"] == "defense" else 1))

    active_jobs_count = BackgroundJob.objects.filter(
        status__in=[BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING]
    ).count()

    return {
        "dashboard_role": User.Role.COORDINATOR,
        "unassigned_students_count": unassigned_students_count,
        "unassigned_projects_count": unassigned_projects_count,
        "unassigned_total_count": unassigned_total_count,
        "pending_proposals_count": pending_proposals_count,
        "flagged_proposals_count": flagged_proposals_count,
        "overdue_deliverables_24_72h_count": overdue_deliverables_24_72h_count,
        "overdue_milestones_count": overdue_milestones_count,
        "unscheduled_defenses_count": unscheduled_defenses_count,
        "action_queue": action_queue,
        "issue_filter": normalized_filter or "all",
        "search_query": search_query,
        "advisor_workload_chart": advisor_workload_chart,
        "available_advisors": available_advisors,
        "schedule_agenda": schedule_agenda,
        "active_projects_count": len(active_projects),
        "active_jobs_count": active_jobs_count,
    }


def _get_admin_operational_context(
    user, today, issue_filter: str = "", search_query: str = ""
) -> dict:
    coordinator_context = _get_coordinator_operational_context(
        user, today, issue_filter=issue_filter, search_query=search_query
    )
    pending_users = list(
        User.objects.select_related("department")
        .filter(status=User.Status.PENDING_VERIFICATION)
        .order_by("-user_id")[:8]
    )
    pending_users_count = User.objects.filter(status=User.Status.PENDING_VERIFICATION).count()
    suspended_users_count = User.objects.filter(
        Q(status=User.Status.SUSPENDED) | Q(failed_login_attempts__gte=3)
    ).count()
    active_users_count = User.objects.filter(status=User.Status.ACTIVE).count()
    departments_count = Department.objects.count()
    recent_audit_logs = list(AuditLog.objects.select_related("user").order_by("-created_at")[:8])

    return {
        **coordinator_context,
        "dashboard_role": User.Role.ADMIN,
        "pending_users": pending_users,
        "pending_users_count": pending_users_count,
        "suspended_users_count": suspended_users_count,
        "active_users_count": active_users_count,
        "departments_count": departments_count,
        "recent_audit_logs": recent_audit_logs,
    }
