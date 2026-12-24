import csv
import os
from datetime import time, timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from accounts.decorators import role_required
from accounts.models import Department, User
from accounts.utils import log_audit
from ai_engine.extractors import extract_text_from_file
from ai_engine.services import MashrooiAIEngine
from ai_engine.doc_quality import TemplateQualityEvaluator
from ai_engine.scheduler import ConflictFreeDefenseScheduler
from .tasks import enqueue_background_job
from .forms import (
    AddMemberByStudentIdForm,
    JoinTeamByCodeForm,
    ProposalReviewForm,
    ProposalSubmissionForm,
    TeamCreateForm,
    DocumentVersionUploadForm,
    FeedbackForm,
    MilestoneForm,
    TaskForm,
    DefenseSchedulingForm,
    RubricEvaluationForm,
    CoordinatorSettingsForm,
)
from .models import (
    BackgroundJob,
    PlagiarismReport,
    Project,
    SupervisorAssignment,
    SupervisorSuggestion,
    Notification,
    Proposal,
    ProposalAttachment,
    SubmissionWindow,
    Team,
    TeamMember,
    Document,
    DocumentVersion,
    Feedback,
    Milestone,
    Project,
    Task,
    Defense,
    DefenseCommittee,
    Evaluation,
    EvaluationRubric
)


def notify_users(users, title, message, notif_type="PROPOSAL"):
    notifications = [
        Notification(user=u, title=title, message=message, type=notif_type)
        for u in users
    ]
    Notification.objects.bulk_create(notifications)


def get_student_active_team(user):
    membership = (
        TeamMember.objects.select_related("team", "team__leader")
        .filter(user=user, status=TeamMember.Status.APPROVED)
        .first()
    )
    return membership.team if membership else None


def user_can_access_project(user, project: Project) -> bool:
    if user.role in [User.Role.ADMIN, User.Role.COORDINATOR]:
        return True
    if user.role == User.Role.SUPERVISOR:
        if project.supervisor == user:
            return True
        return DefenseCommittee.objects.filter(
            defense__project=project, member=user
        ).exists()
    if user.role == User.Role.COMMITTEE:
        return (
            DefenseCommittee.objects.filter(
                defense__project=project, member=user
            ).exists()
            or Evaluation.objects.filter(
                project=project, evaluator=user
            ).exists()
        )
    if user.role == User.Role.STUDENT:
        return project.team.memberships.filter(
            user=user, status=TeamMember.Status.APPROVED
        ).exists()
    return False


def _unauthorized_project_redirect(user):
    if user.role == User.Role.STUDENT:
        return "projects:team_dashboard"
    if user.role in [
        User.Role.SUPERVISOR,
        User.Role.COMMITTEE,
        User.Role.COORDINATOR,
        User.Role.ADMIN,
    ]:
        return "projects:project_list"
    return "profile"


def _get_landing_dashboard_url(user):
    return reverse("projects:operational_dashboard")


def landing_page_view(request):
    """Dynamic institutional landing page with live metrics, submission status, and archive preview."""
    active_projects_count = Project.objects.filter(
        status__in=[Project.Status.APPROVED, Project.Status.IN_PROGRESS]
    ).count()
    archived_projects_count = Project.objects.filter(
        status=Project.Status.ARCHIVED
    ).count()
    supervisors_count = User.objects.filter(
        role=User.Role.SUPERVISOR, status=User.Status.ACTIVE
    ).count()
    departments_count = Department.objects.count()

    submission_window = (
        SubmissionWindow.objects.filter(is_active=True)
        .order_by("-proposal_deadline")
        .first()
    )
    submission_is_open = submission_window.is_open() if submission_window else False

    archive_query = request.GET.get("q", "").strip()
    archived_qs = (
        Project.objects.filter(status=Project.Status.ARCHIVED)
        .select_related("proposal", "team", "supervisor", "supervisor__department")
        .order_by("-ended_at", "-started_at")
    )
    if archive_query:
        archived_qs = archived_qs.filter(
            Q(proposal__title__icontains=archive_query)
            | Q(proposal__domain__icontains=archive_query)
            | Q(team__name__icontains=archive_query)
        )
    archived_projects = archived_qs[:6]

    dashboard_url = (
        _get_landing_dashboard_url(request.user)
        if request.user.is_authenticated
        else None
    )

    return render(
        request,
        "landing.html",
        {
            "active_projects_count": active_projects_count,
            "archived_projects_count": archived_projects_count,
            "supervisors_count": supervisors_count,
            "departments_count": departments_count,
            "submission_window": submission_window,
            "submission_is_open": submission_is_open,
            "archived_projects": archived_projects,
            "archive_query": archive_query,
            "dashboard_url": dashboard_url,
        },
    )

# =========================================================================
#   TEAM MANAGEMENT DASHBOARD, CREATE, JOIN & MANAGE MEMBERS
# =========================================================================
@login_required
@role_required(User.Role.STUDENT)
def team_dashboard_view(request):
    team = get_student_active_team(request.user)
    pending_requests = TeamMember.objects.filter(
        user=request.user, status=TeamMember.Status.PENDING
    ).select_related("team")

    # Available teams for students not yet in a team
    available_teams = None
    if not team:
        search_q = request.GET.get("q", "").strip()
        available_teams = Team.objects.filter(status=Team.Status.ACTIVE).select_related("leader")
        if search_q:
            available_teams = available_teams.filter(
                Q(name__icontains=search_q) | Q(team_code__icontains=search_q)
            )

    project = None
    defense = None
    if team:
        project = (
            Project.objects.select_related("supervisor", "proposal", "defense_schedule")
            .filter(team=team)
            .first()
        )
        if project:
            defense = getattr(project, "defense_schedule", None)

    context = {
        "team": team,
        "project": project,
        "defense": defense,
        "pending_requests": pending_requests,
        "available_teams": available_teams,
        "create_form": TeamCreateForm(),
        "join_form": JoinTeamByCodeForm(),
        "add_member_form": AddMemberByStudentIdForm(),
        "window": SubmissionWindow.objects.filter(is_active=True).first(),
    }
    return render(request, "projects/team_dashboard.html", context)


@login_required
@role_required(User.Role.STUDENT)
def create_team_view(request):
    """
        - Student creates a new project team and becomes team leader.
    """
    if get_student_active_team(request.user):
        messages.error(request, "Precondition failed: You are already a member of an active team.")
        return redirect("projects:team_dashboard")

    if request.method == "POST":
        form = TeamCreateForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                team = form.save(commit=False)
                team.leader = request.user
                team.save()
                team.add_member(request.user, status=TeamMember.Status.APPROVED)

                log_audit(
                    user=request.user,
                    action="TEAM_CREATED",
                    entity_type="Team",
                    entity_id=team.team_id,
                    new_value=f"Name: {team.name}, Code: {team.team_code}",
                    request=request,
                )
            messages.success(
                request,
                f"Team '{team.name}' created! Your unique Team Code is: {team.team_code}",
            )
            return redirect("projects:team_dashboard")
    else:
        form = TeamCreateForm()

    return render(
        request,
        "projects/team_dashboard.html",
        {"create_form": form, "join_form": JoinTeamByCodeForm()},
    )


@login_required
@role_required(User.Role.STUDENT)
def join_team_view(request):
    """
        - Join Team via unique code or request joining.
    """
    if get_student_active_team(request.user):
        messages.error(request, "You are already in an active team.")
        return redirect("projects:team_dashboard")

    if request.method == "POST":
        # Direct join using unique Team Code
        if "team_code" in request.POST:
            form = JoinTeamByCodeForm(request.POST)
            if form.is_valid():
                code = form.cleaned_data["team_code"].strip().upper()
                team = Team.objects.filter(team_code=code, status=Team.Status.ACTIVE).first()
                if not team:
                    messages.error(request, "No active team found with that code.")
                    return redirect("projects:team_dashboard")

                if team.approved_members_count >= 5:
                    messages.error(request, "This team has reached the maximum member limit (5).")
                    return redirect("projects:team_dashboard")

                TeamMember.objects.update_or_create(
                    team=team,
                    user=request.user,
                    defaults={"status": TeamMember.Status.APPROVED},
                )
                notify_users(
                    [team.leader],
                    "New Team Member Joined",
                    f"{request.user.full_name} joined your team '{team.name}' using the team code.",
                    notif_type="TEAM",
                )
                messages.success(request, f"You have joined '{team.name}'!")
                return redirect("projects:team_dashboard")

        # Request joining from Available Teams list
        elif "request_team_id" in request.POST:
            team = get_object_or_404(
                Team, team_id=request.POST.get("request_team_id"), status=Team.Status.ACTIVE
            )
            TeamMember.objects.get_or_create(
                team=team,
                user=request.user,
                defaults={"status": TeamMember.Status.PENDING},
            )
            notify_users(
                [team.leader],
                "Team Join Request",
                f"{request.user.full_name} requested to join '{team.name}'.",
                notif_type="TEAM",
            )
            messages.info(request, f"Join request sent to the leader of '{team.name}'.")

    return redirect("projects:team_dashboard")


@login_required
@role_required(User.Role.STUDENT, User.Role.COORDINATOR, User.Role.ADMIN)
def manage_team_member_view(request, team_id):
    """
        - Add/approve/remove members and designate team leader.
    """
    team = get_object_or_404(Team, team_id=team_id)
    is_authorized = (request.user == team.leader) or (
        request.user.role in [User.Role.COORDINATOR, User.Role.ADMIN]
    )
    if not is_authorized:
        messages.error(request, "Only the Team Leader or Coordinator can manage team membership.")
        return redirect("projects:team_dashboard")

    if request.method == "POST":
        action = request.POST.get("action")

        # 1. Leader adds a student directly by Student ID or Email
        if action == "add_member":
            identifier = request.POST.get("student_identifier", "").strip()
            student = User.objects.filter(
                Q(student_id=identifier) | Q(email__iexact=identifier),
                role=User.Role.STUDENT,
            ).first()

            if not student:
                messages.error(request, "No student found with that Student ID or Email.")
            elif get_student_active_team(student):
                messages.error(request, f"{student.full_name} is already in another active team.")
            elif team.approved_members_count >= 5:
                messages.error(request, "Team already has the maximum number of members (5).")
            else:
                team.add_member(student, status=TeamMember.Status.APPROVED)
                messages.success(request, f"{student.full_name} added to the team.")

        # 2. Approve a pending join request
        elif action == "approve_member":
            member_user = get_object_or_404(User, user_id=request.POST.get("user_id"))
            if get_student_active_team(member_user):
                messages.error(request, "Student has already joined another team.")
            else:
                TeamMember.objects.filter(team=team, user=member_user).update(
                    status=TeamMember.Status.APPROVED
                )
                messages.success(request, f"Approved {member_user.full_name}.")

        # 3. Remove a member
        elif action == "remove_member":
            member_user = get_object_or_404(User, user_id=request.POST.get("user_id"))
            if member_user == team.leader:
                messages.error(request, "Assign a new Team Leader before removing yourself.")
            else:
                team.remove_member(member_user)
                messages.warning(request, f"Removed {member_user.full_name} from the team.")

        # 4. Designate a new Team Leader
        elif action == "assign_leader":
            new_leader = get_object_or_404(User, user_id=request.POST.get("user_id"))
            team.assign_leader(new_leader)
            log_audit(
                user=request.user,
                action="TEAM_LEADER_ASSIGNED",
                entity_type="Team",
                entity_id=team.team_id,
                new_value=f"New Leader: {new_leader.full_name}",
                request=request,
            )
            messages.success(request, f"{new_leader.full_name} is now the Team Leader.")

    return redirect("projects:team_dashboard")


# =========================================================================
# SUBMIT / MODIFY & RESUBMIT PROJECT PROPOSAL
# =========================================================================
@login_required
@role_required(User.Role.STUDENT)
def submit_proposal_view(request, proposal_id=None):
    """
        - Team leader submits project proposal with title, abstract, domain, and documents.
        - Also handles resubmission when status == "REVISION_REQUIRED".
    """
    team = get_student_active_team(request.user)
    if not team:
        messages.error(request, "You must create or join a team before submitting a proposal.")
        return redirect("projects:team_dashboard")

    # Must be Team Leader
    if team.leader != request.user:
        messages.error(request, "Only the designated Team Leader can submit or modify a proposal.")
        return redirect("projects:team_dashboard")

    # Team must have at least two members
    window = SubmissionWindow.objects.filter(is_active=True).first()
    min_members = window.min_team_members if window else 2
    if team.approved_members_count < min_members:
        messages.error(
            request,
            f"Your team must have at least {min_members} approved members before submitting a proposal.",
        )
        return redirect("projects:team_dashboard")

    # Must be before deadline
    if window and not window.is_open():
        messages.error(
            request,
            f"The proposal submission deadline ({window.proposal_deadline:%Y-%m-%d %H:%M}) has passed.",
        )
        return redirect("projects:team_dashboard")

    instance = None
    if proposal_id:
        instance = get_object_or_404(Proposal, proposal_id=proposal_id, team=team)
        if instance.status not in [Proposal.Status.REVISION_REQUIRED, Proposal.Status.DRAFT]:
            messages.error(request, "Only proposals requiring revision can be modified.")
            return redirect("projects:team_dashboard")

    if request.method == "POST":
        form = ProposalSubmissionForm(request.POST, request.FILES, instance=instance)
        if form.is_valid():
            with transaction.atomic():
                proposal = form.save(commit=False)
                proposal.team = team
                proposal.status = Proposal.Status.PENDING_REVIEW
                proposal.save()

                # Save uploaded attachments & extract text for Plagiarism Engine
                uploaded_files = form.cleaned_data["supporting_documents"]
                for f in uploaded_files:
                    ext = os.path.splitext(f.name)[1].lower()
                    att = ProposalAttachment.objects.create(
                        proposal=proposal,
                        file=f,
                        file_name=f.name,
                        file_type=ext,
                    )
                    att.extracted_text = extract_text_from_file(att.file.path)
                    att.save(update_fields=["extracted_text"])

                # Trigger Plagiarism Check and AI Supervisor Matching asynchronously
                flag_threshold = SubmissionWindow.get_active_flag_threshold()
                enqueue_background_job(
                    BackgroundJob.JobType.PLAGIARISM_CHECK,
                    proposal.proposal_id,
                    MashrooiAIEngine.run_plagiarism_check,
                    proposal,
                    flag_threshold=flag_threshold,
                )
                enqueue_background_job(
                    BackgroundJob.JobType.SUPERVISOR_MATCHING,
                    proposal.proposal_id,
                    MashrooiAIEngine.generate_supervisor_suggestions,
                    proposal,
                )

                # Notify Coordinators
                coordinators = User.objects.filter(
                    role=User.Role.COORDINATOR, status=User.Status.ACTIVE
                )
                notify_users(
                    coordinators,
                    "New Project Proposal Submitted",
                    f"Team '{team.name}' submitted proposal '{proposal.title}' for review.",
                    notif_type="PROPOSAL",
                )

                log_audit(
                    user=request.user,
                    action="PROPOSAL_SUBMITTED",
                    entity_type="Proposal",
                    entity_id=proposal.proposal_id,
                    new_value=f"Title: {proposal.title}, Status: {proposal.status}",
                    request=request,
                )

            messages.success(
                request,
                "Proposal submitted with status 'Pending Review'! The Coordinator has been notified.",
            )
            return redirect("projects:team_dashboard")
    else:
        form = ProposalSubmissionForm(instance=instance)

    return render(
        request,
        "projects/proposal_form.html",
        {"form": form, "team": team, "instance": instance, "window": window},
    )


# =========================================================================
#               COORDINATOR / SUPERVISOR PROPOSAL REVIEW
# =========================================================================
@login_required
@role_required(User.Role.COORDINATOR, User.Role.SUPERVISOR, User.Role.ADMIN)
def proposal_list_view(request):
    status_filter = request.GET.get("status", "")
    proposals = (
        Proposal.objects.select_related(
            "team",
            "team__leader",
            "plagiarism_report",
            "project",
            "project__supervisor",
        )
        .prefetch_related("attachments")
        .all()
    )
    if status_filter:
        proposals = proposals.filter(status=status_filter)

    if request.GET.get("export") == "csv":
        response, writer = _csv_response("proposals.csv")
        writer.writerow(["Title", "Team", "Leader", "Domain", "Status", "Similarity %", "Submitted At"])
        for prop in proposals:
            sim = getattr(prop, "plagiarism_report", None)
            writer.writerow([
                prop.title,
                prop.team.name,
                prop.team.leader.full_name,
                prop.domain,
                prop.get_status_display(),
                f"{sim.overall_similarity:.1f}" if sim else "",
                prop.submitted_at.strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    qd = request.GET.copy()
    qd.pop("page", None)
    paginator = Paginator(proposals, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "projects/proposal_list.html",
        {
            "proposals": page_obj,
            "page_obj": page_obj,
            "total_count": paginator.count,
            "filter_query": qd.urlencode(),
            "statuses": Proposal.Status.choices,
        },
    )


@login_required
@role_required(
    User.Role.SUPERVISOR,
    User.Role.COMMITTEE,
    User.Role.COORDINATOR,
    User.Role.ADMIN,
)
def project_list_view(request):
    status_filter = request.GET.get("status", "")
    projects = (
        Project.objects.select_related(
            "proposal",
            "team",
            "team__leader",
            "supervisor",
            "defense_schedule",
        )
        .prefetch_related(
            "defense_schedule__committee_members__member",
            "evaluations",
            "milestones__tasks",
        )
        .order_by("-started_at")
    )

    if request.user.role == User.Role.SUPERVISOR:
        projects = projects.filter(
            Q(supervisor=request.user)
            | Q(defense_schedule__committee_members__member=request.user)
        ).distinct()
    elif request.user.role == User.Role.COMMITTEE:
        projects = projects.filter(
            Q(defense_schedule__committee_members__member=request.user)
            | Q(evaluations__evaluator=request.user)
        ).distinct()

    if status_filter:
        projects = projects.filter(status=status_filter)

    if request.GET.get("export") == "csv":
        response, writer = _csv_response("projects.csv")
        writer.writerow(["Title", "Team", "Supervisor", "Status", "Started At"])
        for proj in projects:
            writer.writerow([
                proj.proposal.title,
                proj.team.name,
                proj.supervisor.full_name if proj.supervisor else "",
                proj.get_status_display(),
                proj.started_at.strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    qd = request.GET.copy()
    qd.pop("page", None)
    paginator = Paginator(projects, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "projects/project_list.html",
        {
            "projects": page_obj,
            "page_obj": page_obj,
            "total_count": paginator.count,
            "filter_query": qd.urlencode(),
            "statuses": Project.Status.choices,
        },
    )


@login_required
@role_required(User.Role.COORDINATOR, User.Role.SUPERVISOR, User.Role.ADMIN)
def review_proposal_view(request, proposal_id):
    proposal = get_object_or_404(
        Proposal.objects.select_related(
            "team", "team__leader", "plagiarism_report", "project", "project__supervisor"
        ).prefetch_related("attachments", "team__memberships__user"),
        proposal_id=proposal_id,
    )

    if request.method == "POST":
        form = ProposalReviewForm(request.POST)
        if form.is_valid():
            decision = form.cleaned_data["decision"]
            comment = form.cleaned_data["review_comment"]

            if decision == "APPROVE":
                proposal.approve(request.user, comment)
                action_label = "PROPOSAL_APPROVED"
            elif decision == "REVISION":
                proposal.request_revision(request.user, comment)
                action_label = "PROPOSAL_REVISION_REQUESTED"
            else:
                proposal.reject(request.user, comment)
                action_label = "PROPOSAL_REJECTED"

            # Notify all approved members of the team
            team_users = [
                m.user
                for m in proposal.team.memberships.filter(status=TeamMember.Status.APPROVED)
            ]
            notify_users(
                team_users,
                f"Proposal Review Update: {proposal.get_status_display()}",
                f"Your proposal '{proposal.title}' was reviewed by {request.user.full_name}. "
                f"Decision: {proposal.get_status_display()}. Notes: {comment}",
                notif_type="PROPOSAL",
            )

            log_audit(
                user=request.user,
                action=action_label,
                entity_type="Proposal",
                entity_id=proposal.proposal_id,
                new_value=f"Status: {proposal.status}, Comment: {comment}",
                request=request,
            )

            messages.success(
                request,
                f"Proposal marked as '{proposal.get_status_display()}' and team notified.",
            )
            if decision == "APPROVE" and request.user.role in [
                User.Role.COORDINATOR,
                User.Role.ADMIN,
            ]:
                return redirect("projects:supervisor_matching", proposal_id=proposal.proposal_id)
            return redirect("projects:proposal_list")
    else:
        form = ProposalReviewForm(initial={"review_comment": proposal.review_comment})

    return render(
        request,
        "projects/proposal_review_detail.html",
        {"proposal": proposal, "form": form},
    )


# Plagiarism and Duplication Report
@login_required
@role_required(User.Role.COORDINATOR, User.Role.SUPERVISOR, User.Role.ADMIN)
def plagiarism_report_view(request, proposal_id):
    proposal = get_object_or_404(
        Proposal.objects.select_related("team", "team__leader"),
        proposal_id=proposal_id,
    )

    if request.method == "POST" and "rerun_check" in request.POST:
        enqueue_background_job(
            BackgroundJob.JobType.PLAGIARISM_CHECK,
            proposal.proposal_id,
            MashrooiAIEngine.run_plagiarism_check,
            proposal,
            flag_threshold=SubmissionWindow.get_active_flag_threshold(),
        )
        messages.info(request, "Similarity check queued.")
        return redirect("projects:plagiarism_report", proposal_id=proposal.proposal_id)

    active_job = BackgroundJob.objects.filter(
        job_type=BackgroundJob.JobType.PLAGIARISM_CHECK,
        target_id=proposal.proposal_id,
        status__in=[BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING],
    ).first()

    report = getattr(proposal, "plagiarism_report", None)
    if report is None and not active_job:
        job = enqueue_background_job(
            BackgroundJob.JobType.PLAGIARISM_CHECK,
            proposal.proposal_id,
            MashrooiAIEngine.run_plagiarism_check,
            proposal,
            flag_threshold=SubmissionWindow.get_active_flag_threshold(),
        )
        report = PlagiarismReport.objects.filter(proposal=proposal).first()
        if job.status in (BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING):
            active_job = job

    return render(
        request,
        "projects/plagiarism_report.html",
        {"proposal": proposal, "report": report, "active_job": active_job},
    )


@login_required
def milestones_dashboard_view(request, project_id):
    project = get_object_or_404(
        Project.objects.select_related("team", "supervisor", "proposal"),
        project_id=project_id,
    )
    if not user_can_access_project(request.user, project):
        messages.error(request, "You do not have permission to view this project.")
        return redirect(_unauthorized_project_redirect(request.user))

    milestones = project.milestones.prefetch_related("tasks", "tasks__assigned_to").all()

    # Calculate weighted overall project progress
    weighted_progress = 0.0
    for m in milestones:
        weighted_progress += (m.completion_percentage / 100.0) * m.weight
    overall_progress = round(min(100.0, weighted_progress), 1)

    milestone_form = MilestoneForm(project=project)
    task_form = TaskForm(project=project)

    if request.method == "POST":
        action = request.POST.get("action")

        # 1. Supervisor or Coordinator adds a Milestone
        if action == "add_milestone" and request.user.role in [
            User.Role.SUPERVISOR,
            User.Role.COORDINATOR,
            User.Role.ADMIN,
        ]:
            milestone_form = MilestoneForm(request.POST, project=project)
            if milestone_form.is_valid():
                milestone = milestone_form.save(commit=False)
                milestone.project = project
                milestone.save()

                # Notify team members
                team_users = [
                    m.user
                    for m in project.team.memberships.filter(status=TeamMember.Status.APPROVED)
                ]
                notify_users(
                    team_users,
                    f"New Milestone Assigned: {milestone.title}",
                    f"Supervisor {request.user.full_name} created milestone '{milestone.title}' "
                    f"(Weight: {milestone.weight}%, Due: {milestone.due_date}).",
                    notif_type="MILESTONE",
                )
                log_audit(
                    user=request.user,
                    action="MILESTONE_CREATED",
                    entity_type="Milestone",
                    entity_id=milestone.milestone_id,
                    new_value=f"{milestone.title} ({milestone.weight}%)",
                    request=request,
                )
                messages.success(request, f"Milestone '{milestone.title}' created and team notified.")
                return redirect("projects:milestones_dashboard", project_id=project.project_id)

        # 2. Student or Supervisor creates a Task under a Milestone
        elif action == "add_task":
            task_form = TaskForm(request.POST, project=project)
            if task_form.is_valid():
                task = task_form.save()
                task.milestone.update_status()
                messages.success(request, f"Task '{task.title}' added.")
                return redirect("projects:milestones_dashboard", project_id=project.project_id)

        # 3. Student updates Task status & system recalculates progress (UC-08 Steps 7-8)
        elif action == "update_task_status":
            task = get_object_or_404(
                Task, task_id=request.POST.get("task_id"), milestone__project=project
            )
            new_status = request.POST.get("status")
            if new_status in dict(Task.Status.choices):
                task.update_status(new_status)
                # Update overall project status if in progress
                if project.status == Project.Status.APPROVED and new_status in [
                    Task.Status.IN_PROGRESS,
                    Task.Status.DONE,
                ]:
                    project.status = Project.Status.IN_PROGRESS
                    project.save(update_fields=["status"])
                messages.success(request, f"Task '{task.title}' updated to {task.get_status_display()}.")
                return redirect("projects:milestones_dashboard", project_id=project.project_id)

    return render(
        request,
        "projects/milestones_dashboard.html",
        {
            "project": project,
            "milestones": milestones,
            "overall_progress": overall_progress,
            "milestone_form": milestone_form,
            "task_form": task_form,
            "task_statuses": Task.Status.choices,
        },
    )

@login_required
def document_workspace_view(request, project_id):
    project = get_object_or_404(
        Project.objects.select_related("team", "supervisor", "proposal"),
        project_id=project_id,
    )
    if not user_can_access_project(request.user, project):
        messages.error(request, "You do not have permission to access this project's documents.")
        return redirect(_unauthorized_project_redirect(request.user))

    upload_form = DocumentVersionUploadForm(project=project)
    feedback_form = FeedbackForm()

    if request.method == "POST":
        action = request.POST.get("action")

        # 1. Student uploads new document or new version (UC-09 + UC-17 auto-evaluation)
        if action == "upload_version":
            upload_form = DocumentVersionUploadForm(
                request.POST, request.FILES, project=project
            )
            if upload_form.is_valid():
                with transaction.atomic():
                    doc = upload_form.cleaned_data.get("existing_document")
                    if not doc:
                        doc = Document.objects.create(
                            project=project,
                            milestone=upload_form.cleaned_data.get("milestone"),
                            title=upload_form.cleaned_data["title"],
                            document_type=upload_form.cleaned_data["document_type"]
                            or Document.DocType.FINAL_THESIS,
                            created_by=request.user,
                        )

                    new_version = doc.create_version(
                        uploaded_file=upload_form.cleaned_data["file"],
                        uploaded_by=request.user,
                        version_notes=upload_form.cleaned_data["version_notes"],
                    )

                    # UC-17: Enqueue Automated Documentation Quality Evaluation
                    job = enqueue_background_job(
                        BackgroundJob.JobType.QUALITY_CHECK,
                        new_version.version_id,
                        TemplateQualityEvaluator.evaluate_document_version,
                        new_version,
                    )
                    quality_report = getattr(new_version, "quality_report", None)
                    score_txt = (
                        f"Template Quality Score: {quality_report.quality_score:.1f}%."
                        if quality_report
                        else "Template quality evaluation is running in the background."
                    )

                    # UC-09 Step 5: Notify Supervisor
                    if project.supervisor:
                        notify_users(
                            [project.supervisor],
                            f"New Document Version Uploaded ({doc.title} v{new_version.version_number})",
                            f"{request.user.full_name} uploaded v{new_version.version_number} of '{doc.title}'. {score_txt}",
                            notif_type="DOCUMENT",
                        )

                    log_audit(
                        user=request.user,
                        action="DOCUMENT_VERSION_UPLOADED",
                        entity_type="DocumentVersion",
                        entity_id=new_version.version_id,
                        new_value=f"{doc.title} v{new_version.version_number} (Job: {job.status})",
                        request=request,
                    )

                messages.success(
                    request,
                    f"Uploaded '{doc.title}' (v{new_version.version_number}). {score_txt}",
                )
                return redirect("projects:document_workspace", project_id=project.project_id)

        # 2. Supervisor or Student posts threaded feedback comment (UC-09 Steps 6-8)
        elif action == "add_feedback":
            version_id = request.POST.get("version_id")
            doc_version = get_object_or_404(
                DocumentVersion, version_id=version_id, document__project=project
            )
            feedback_form = FeedbackForm(request.POST)
            if feedback_form.is_valid():
                fb = feedback_form.save(commit=False)
                fb.document_version = doc_version
                fb.user = request.user
                parent_id = feedback_form.cleaned_data.get("parent_feedback_id")
                if parent_id:
                    fb.parent_feedback = Feedback.objects.filter(
                        feedback_id=parent_id, document_version=doc_version
                    ).first()
                fb.save()

                # Notify opposite party (Student <-> Supervisor)
                if request.user == project.supervisor:
                    recipients = [
                        m.user
                        for m in project.team.memberships.filter(status=TeamMember.Status.APPROVED)
                    ]
                else:
                    recipients = [project.supervisor] if project.supervisor else []

                if recipients:
                    notify_users(
                        recipients,
                        f"New Feedback on {doc_version.document.title} (v{doc_version.version_number})",
                        f"{request.user.full_name} commented: '{fb.comment[:100]}'",
                        notif_type="FEEDBACK",
                    )

                messages.success(request, "Feedback posted and participants notified.")
                return redirect("projects:document_workspace", project_id=project.project_id)

    documents = project.documents.prefetch_related(
        "versions__uploaded_by",
        "versions__quality_report",
        "versions__feedbacks__user",
        "versions__feedbacks__replies__user",
    ).order_by("-uploaded_at")

    version_ids = list(
        DocumentVersion.objects.filter(document__project=project).values_list(
            "version_id", flat=True
        )
    )
    active_quality_job = BackgroundJob.objects.filter(
        job_type=BackgroundJob.JobType.QUALITY_CHECK,
        target_id__in=version_ids,
        status__in=[BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING],
    ).first()

    return render(
        request,
        "projects/document_workspace.html",
        {
            "project": project,
            "documents": documents,
            "upload_form": upload_form,
            "feedback_form": feedback_form,
            "active_quality_job": active_quality_job,
        },
    )


@login_required
def quality_report_detail_view(request, version_id):
    """Detailed view of the Automated Documentation Quality Evaluation report."""
    doc_version = get_object_or_404(
        DocumentVersion.objects.select_related("document__project", "quality_report"),
        version_id=version_id,
    )
    if not user_can_access_project(request.user, doc_version.document.project):
        messages.error(request, "Permission denied.")
        return redirect(_unauthorized_project_redirect(request.user))

    report = getattr(doc_version, "quality_report", None)
    if not report or request.GET.get("recheck") == "1":
        report = TemplateQualityEvaluator.evaluate_document_version(doc_version)

    return render(
        request,
        "projects/quality_report_detail.html",
        {"doc_version": doc_version, "report": report},
    )

# Coordinator Reviews AI Supervisor Suggestions and Confirms or Overrides
@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def supervisor_matching_view(request, proposal_id):
    proposal = get_object_or_404(Proposal.objects.select_related("team"), proposal_id=proposal_id)

    active_job = BackgroundJob.objects.filter(
        job_type=BackgroundJob.JobType.SUPERVISOR_MATCHING,
        target_id=proposal.proposal_id,
        status__in=[BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING],
    ).first()

    # Generate or refresh AI supervisor suggestions if requested or missing
    if (request.GET.get("refresh") == "1" or not proposal.ai_suggestions.exists()) and not active_job:
        job = enqueue_background_job(
            BackgroundJob.JobType.SUPERVISOR_MATCHING,
            proposal.proposal_id,
            MashrooiAIEngine.generate_supervisor_suggestions,
            proposal,
        )
        if job.status in (BackgroundJob.Status.PENDING, BackgroundJob.Status.RUNNING):
            active_job = job

    suggestions = list(
        proposal.ai_suggestions.select_related("supervisor", "supervisor__department").all()
    )

    # All active supervisors with live project load for manual override dropdown
    all_supervisors = (
        User.objects.filter(role=User.Role.SUPERVISOR, status=User.Status.ACTIVE)
        .annotate(
            current_load=Count(
                "supervised_projects",
                filter=Q(
                    supervised_projects__status__in=[
                        Project.Status.APPROVED,
                        Project.Status.IN_PROGRESS,
                    ]
                ),
            )
        )
        .order_by("full_name")
    )

    # Keep displayed workload availability and composite score live as projects are assigned
    live_load_map = {sup.user_id: sup.current_load for sup in all_supervisors}
    for s in suggestions:
        current_load = live_load_map.get(s.supervisor_id, 0)
        max_load = max(s.supervisor.max_supervision_load, 1)
        free_ratio = max(0.0, (max_load - current_load) / max_load)
        s.workload_score = round(free_ratio * 100.0, 1)
        s.final_match_score = round(
            (0.70 * s.semantic_score) + (0.20 * s.workload_score) + (0.10 * s.degree_bonus),
            1,
        )
    suggestions.sort(key=lambda x: x.final_match_score, reverse=True)

    if request.method == "POST":
        selected_sup_id = request.POST.get("supervisor_id")
        is_ai_choice = request.POST.get("is_ai_recommended") == "true"
        supervisor = get_object_or_404(
            User, user_id=selected_sup_id, role=User.Role.SUPERVISOR
        )

        with transaction.atomic():
            # Approve proposal and create/update Project lifecycle record
            proposal.status = Proposal.Status.APPROVED
            proposal.reviewed_at = timezone.now()
            proposal.save(update_fields=["status", "reviewed_at"])

            project, created = Project.objects.update_or_create(
                proposal=proposal,
                defaults={
                    "team": proposal.team,
                    "supervisor": supervisor,
                    "status": Project.Status.APPROVED,
                },
            )

            SupervisorAssignment.objects.create(
                project=project,
                supervisor=supervisor,
                assigned_by=request.user,
                is_ai_recommended=is_ai_choice,
                status=(
                    SupervisorAssignment.Status.ASSIGNED
                    if created
                    else SupervisorAssignment.Status.REASSIGNED
                ),
            )

            log_audit(
                user=request.user,
                action="SUPERVISOR_ASSIGNED",
                entity_type="Project",
                entity_id=project.project_id,
                new_value=f"Supervisor: {supervisor.full_name} (AI Recommended: {is_ai_choice})",
                request=request,
            )

        messages.success(
            request,
            f"Supervisor '{supervisor.full_name}' assigned to '{proposal.title}'.",
        )
        return redirect("projects:supervisor_matching", proposal_id=proposal.proposal_id)

    return render(
        request,
        "projects/supervisor_matching.html",
        {
            "proposal": proposal,
            "suggestions": suggestions,
            "all_supervisors": all_supervisors,
            "active_job": active_job,
        },
    )



# =========================================================================

@login_required
def evaluate_project_view(request, project_id):
    project = get_object_or_404(
        Project.objects.select_related(
            "proposal", "team", "supervisor", "defense_schedule"
        ).prefetch_related(
            "team__memberships__user",
            "milestones",
            "evaluations__evaluator",
        ),
        project_id=project_id,
    )
    is_evaluator = (
        request.user.role
        in [User.Role.COMMITTEE, User.Role.SUPERVISOR, User.Role.COORDINATOR, User.Role.ADMIN]
    ) and user_can_access_project(request.user, project)
    if not is_evaluator:
        messages.error(request, "Only assigned committee members or supervisors can evaluate projects.")
        return redirect(_unauthorized_project_redirect(request.user))

    rubric = EvaluationRubric.objects.filter(is_active=True).first()
    if not rubric:
        rubric = EvaluationRubric.objects.create(
            title="Default Graduation Project Rubric",
            criteria=[
                {"name": "Documentation & Quality", "max_score": 25, "description": "Template compliance and report structure."},
                {"name": "System Implementation", "max_score": 35, "description": "Functionality, architecture, and code quality."},
                {"name": "Presentation & Demo", "max_score": 20, "description": "Clarity of slides and live demonstration."},
                {"name": "Q&A & Defense", "max_score": 20, "description": "Ability to answer examiner questions."},
            ]
        )

    evaluation, _ = Evaluation.objects.get_or_create(project=project, evaluator=request.user)

    if request.method == "POST":
        form = RubricEvaluationForm(request.POST, rubric_criteria=rubric.criteria)
        if form.is_valid():
            scores = {}
            for criterion in rubric.criteria:
                name = criterion["name"]
                scores[name] = float(form.cleaned_data.get(name, 0.0))

            evaluation.scores = scores
            evaluation.comments = form.cleaned_data.get("comments", "")
            evaluation.save(update_fields=["scores", "comments"])
            evaluation.calculate_total()

            log_audit(
                user=request.user,
                action="PROJECT_EVALUATED",
                entity_type="Evaluation",
                entity_id=evaluation.evaluation_id,
                new_value=f"Total Score: {evaluation.total_score}",
                request=request,
            )
            messages.success(request, f"Evaluation saved successfully! Total Score: {evaluation.total_score}/100.")
            return redirect("projects:milestones_dashboard", project_id=project.project_id)
    else:
        form = RubricEvaluationForm(
            rubric_criteria=rubric.criteria,
            initial_scores=evaluation.scores,
            initial={"comments": evaluation.comments},
        )

    criterion_rows = []
    rubric_max_total = 0.0
    for criterion in rubric.criteria:
        name = criterion["name"]
        max_score = float(criterion.get("max_score", 25))
        rubric_max_total += max_score
        criterion_rows.append(
            {
                "name": name,
                "description": criterion.get("description", ""),
                "max_score": max_score,
                "field": form[name],
            }
        )

    approved_members = [
        m.user
        for m in project.team.memberships.all()
        if m.status == TeamMember.Status.APPROVED
    ]
    milestones = list(project.milestones.all())
    completed_milestones_count = sum(
        1 for m in milestones if m.status == Milestone.Status.COMPLETED
    )
    latest_doc_version = (
        DocumentVersion.objects.select_related("document", "quality_report")
        .filter(document__project=project)
        .order_by("-uploaded_at")
        .first()
    )
    latest_quality_report = (
        getattr(latest_doc_version, "quality_report", None)
        if latest_doc_version
        else None
    )
    peer_evaluations = [
        ev
        for ev in project.evaluations.all()
        if ev.evaluator_id != request.user.user_id and ev.total_score > 0
    ]
    peer_avg_score = (
        round(sum(ev.total_score for ev in peer_evaluations) / len(peer_evaluations), 1)
        if peer_evaluations
        else None
    )

    return render(
        request,
        "projects/evaluate_project.html",
        {
            "project": project,
            "form": form,
            "evaluation": evaluation,
            "rubric": rubric,
            "criterion_rows": criterion_rows,
            "rubric_max_total": rubric_max_total or 100.0,
            "approved_members": approved_members,
            "completed_milestones_count": completed_milestones_count,
            "total_milestones_count": len(milestones),
            "latest_quality_report": latest_quality_report,
            "peer_evaluations": peer_evaluations,
            "peer_avg_score": peer_avg_score,
        },
    )


# =========================================================================

@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def schedule_defense_view(request, project_id):
    project = get_object_or_404(Project, project_id=project_id)
    defense, _ = Defense.objects.get_or_create(
        project=project,
        defaults={
            "defense_date": timezone.now().date() + timedelta(days=7),
            "defense_time": time(9, 0),
            "room": "Lab 3 - CS Faculty",
            "scheduled_by": request.user
        }
    )

    assigned_committee_ids = list(defense.committee_members.values_list("member_id", flat=True))
    conflicts = []
    alternatives = []

    if request.method == "POST":
        form = DefenseSchedulingForm(request.POST, instance=defense)
        if form.is_valid():
            updated_defense = form.save(commit=False)
            updated_defense.scheduled_by = request.user
            updated_defense.status = "SCHEDULED"

            committee_users = form.cleaned_data["committee_members"]
            committee_ids = [u.user_id for u in committee_users]

            # Run UC-18 Conflict Detection
            conflicts = ConflictFreeDefenseScheduler.check_conflicts(
                defense_date=updated_defense.defense_date,
                defense_time=updated_defense.defense_time,
                room=updated_defense.room,
                committee_user_ids=committee_ids,
                supervisor_id=project.supervisor_id,
                exclude_defense_id=updated_defense.defense_id
            )

            if conflicts:
                messages.error(request, "Scheduling Conflict Detected! Review alternative slots suggested below.")
                alternatives = ConflictFreeDefenseScheduler.suggest_alternative_slots(
                    target_date=updated_defense.defense_date,
                    room=updated_defense.room,
                    committee_user_ids=committee_ids,
                    supervisor_id=project.supervisor_id
                )
            else:
                updated_defense.save()
                # Update Defense Committee members
                DefenseCommittee.objects.filter(defense=updated_defense).delete()
                for u in committee_users:
                    DefenseCommittee.objects.create(defense=updated_defense, member=u)

                # Notify participants
                participants = list(committee_users)
                if project.supervisor:
                    participants.append(project.supervisor)
                team_users = [m.user for m in project.team.memberships.filter(status=TeamMember.Status.APPROVED)]
                participants.extend(team_users)

                notify_users(
                    participants,
                    "Project Defense Scheduled",
                    f"Defense for '{project.proposal.title}' scheduled on {updated_defense.defense_date} "
                    f"at {updated_defense.defense_time} in {updated_defense.room}.",
                    notif_type="DEFENSE"
                )

                log_audit(
                    user=request.user,
                    action="DEFENSE_SCHEDULED",
                    entity_type="Defense",
                    entity_id=updated_defense.defense_id,
                    new_value=f"{updated_defense.defense_date} {updated_defense.defense_time} @ {updated_defense.room}",
                    request=request,
                )
                messages.success(request, "Defense scheduled successfully without conflicts and all participants notified.")
                return redirect("projects:project_list")
    else:
        form = DefenseSchedulingForm(instance=defense, initial={"committee_members": assigned_committee_ids})

    return render(
        request,
        "projects/schedule_defense.html",
        {"project": project, "form": form, "defense": defense, "conflicts": conflicts, "alternatives": alternatives}
    )


# =========================================================================

@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def archive_project_view(request, project_id):
    project = get_object_or_404(Project, project_id=project_id)
    if request.method == "POST":
        project.status = Project.Status.ARCHIVED
        project.ended_at = timezone.now()
        project.save(update_fields=["status", "ended_at"])
        project.team.status = Team.Status.ARCHIVED
        project.team.save(update_fields=["status"])

        log_audit(
            user=request.user,
            action="PROJECT_ARCHIVED",
            entity_type="Project",
            entity_id=project.project_id,
            request=request,
        )
        messages.success(request, f"Project '{project.proposal.title}' has been successfully archived as read-only.")
        return redirect("projects:coordinator_analytics")
    return redirect("projects:project_list")


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def coordinator_analytics_view(request):
    """Coordinator analytics dashboard showing project statuses, supervisor workload, and grades."""
    total_projects = Project.objects.count()
    total_proposals = Proposal.objects.count()
    total_defenses = Defense.objects.count()
    avg_sim_raw = PlagiarismReport.objects.aggregate(avg=Avg("overall_similarity"))["avg"]
    avg_similarity = round(float(avg_sim_raw or 0.0), 1)

    status_counts = Project.objects.values("status").annotate(count=Count("status"))

    proposal_status_map = dict(Proposal.Status.choices)
    proposal_status_qs = (
        Proposal.objects.values("status")
        .annotate(count=Count("proposal_id"))
        .order_by("status")
    )
    proposal_chart_data = {
        "labels": [
            str(proposal_status_map.get(row["status"], row["status"]))
            for row in proposal_status_qs
        ],
        "counts": [row["count"] for row in proposal_status_qs],
    }

    dept_qs = (
        Project.objects.values("team__leader__department__name")
        .annotate(count=Count("project_id"))
        .order_by("-count")
    )
    dept_chart_data = {
        "labels": [
            row["team__leader__department__name"] or "Unassigned"
            for row in dept_qs
        ],
        "counts": [row["count"] for row in dept_qs],
    }

    supervisor_workloads = (
        User.objects.filter(role=User.Role.SUPERVISOR)
        .select_related("department")
        .annotate(
            assigned_count=Count(
                "supervised_projects",
                filter=Q(supervised_projects__status__in=["APPROVED", "IN_PROGRESS"]),
            )
        )
        .order_by("-assigned_count")
    )

    archived_projects = Project.objects.filter(status=Project.Status.ARCHIVED).select_related(
        "team", "team__leader__department", "supervisor", "proposal"
    )

    return render(
        request,
        "projects/coordinator_analytics.html",
        {
            "total_projects": total_projects,
            "total_proposals": total_proposals,
            "total_defenses": total_defenses,
            "avg_similarity": avg_similarity,
            "status_counts": status_counts,
            "proposal_chart_data": proposal_chart_data,
            "dept_chart_data": dept_chart_data,
            "supervisor_workloads": supervisor_workloads,
            "archived_projects": archived_projects,
        },
    )


def _csv_response(filename: str) -> tuple[HttpResponse, csv.writer]:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    return response, csv.writer(response)


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def export_archive_csv_view(request):
    response, writer = _csv_response("digital_project_archive.csv")
    writer.writerow(["Project Title", "Team", "Department", "Supervisor", "Completed Date", "Status"])
    archived = Project.objects.filter(status=Project.Status.ARCHIVED).select_related(
        "proposal", "team", "team__leader__department", "supervisor"
    )
    for proj in archived:
        dept = proj.team.leader.department.name if proj.team.leader.department else ""
        writer.writerow([
            proj.proposal.title,
            proj.team.name,
            dept,
            proj.supervisor.full_name if proj.supervisor else "",
            proj.ended_at.strftime("%Y-%m-%d") if proj.ended_at else "",
            proj.get_status_display(),
        ])
    return response


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def export_workload_csv_view(request):
    response, writer = _csv_response("supervisor_workload.csv")
    writer.writerow(["Supervisor", "Email", "Department", "Academic Degree", "Active Load", "Max Capacity"])
    workloads = (
        User.objects.filter(role=User.Role.SUPERVISOR)
        .select_related("department")
        .annotate(
            assigned_count=Count(
                "supervised_projects",
                filter=Q(supervised_projects__status__in=["APPROVED", "IN_PROGRESS"]),
            )
        )
        .order_by("-assigned_count")
    )
    for sup in workloads:
        writer.writerow([
            sup.full_name,
            sup.email,
            sup.department.name if sup.department else "",
            sup.get_academic_degree_display(),
            sup.assigned_count,
            sup.max_supervision_load,
        ])
    return response


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def export_defense_schedule_csv_view(request):
    response, writer = _csv_response("defense_schedule.csv")
    writer.writerow(["Project Title", "Team", "Defense Date", "Defense Time", "Room", "Status", "Committee"])
    defenses = (
        Defense.objects.select_related("project", "project__proposal", "project__team")
        .prefetch_related("committee_members__member")
        .order_by("defense_date", "defense_time")
    )
    for defense in defenses:
        committee = "; ".join(
            cm.member.full_name for cm in defense.committee_members.all()
        )
        writer.writerow([
            defense.project.proposal.title,
            defense.project.team.name,
            defense.defense_date.strftime("%Y-%m-%d"),
            defense.defense_time.strftime("%H:%M"),
            defense.room,
            defense.get_status_display(),
            committee,
        ])
    return response


def _safe_notification_redirect(request):
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect("landing")


@login_required
@require_POST
def mark_notification_read_view(request, notification_id):
    notif = get_object_or_404(
        Notification, notification_id=notification_id, user=request.user
    )
    notif.mark_as_read()
    return _safe_notification_redirect(request)


@login_required
@require_POST
def mark_all_notifications_read_view(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return _safe_notification_redirect(request)


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def coordinator_settings_view(request):
    """Manage active SubmissionWindow and AI plagiarism flag threshold."""
    window = (
        SubmissionWindow.objects.filter(is_active=True).first()
        or SubmissionWindow.objects.first()
    )
    if request.method == "POST":
        form = CoordinatorSettingsForm(request.POST, instance=window)
        if form.is_valid():
            saved_window = form.save()
            if saved_window.is_active:
                SubmissionWindow.objects.exclude(pk=saved_window.pk).update(
                    is_active=False
                )
            log_audit(
                user=request.user,
                action="COORDINATOR_SETTINGS_UPDATED",
                entity_type="SubmissionWindow",
                entity_id=saved_window.window_id,
                new_value=(
                    f"Year={saved_window.academic_year}, "
                    f"Threshold={saved_window.plagiarism_flag_threshold}%, "
                    f"Active={saved_window.is_active}"
                ),
                request=request,
            )
            messages.success(request, "Portal settings updated successfully.")
            return redirect("projects:coordinator_settings")
    else:
        form = CoordinatorSettingsForm(instance=window)

    return render(
        request,
        "projects/coordinator_settings.html",
        {"form": form, "window": window},
    )


@login_required
def job_status_view(request, job_id):
    job = get_object_or_404(BackgroundJob, job_id=job_id)
    return JsonResponse(
        {
            "job_id": str(job.job_id),
            "status": job.status,
            "error": job.error_message,
        }
    )