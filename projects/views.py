import os
from datetime import time, timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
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
    RubricEvaluationForm
)
from .models import (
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
    role_route_map = {
        User.Role.STUDENT: "projects:team_dashboard",
        User.Role.SUPERVISOR: "projects:project_list",
        User.Role.COMMITTEE: "projects:project_list",
        User.Role.COORDINATOR: "projects:proposal_list",
        User.Role.ADMIN: "user_list",
    }
    return reverse(role_route_map.get(user.role, "profile"))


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

                # Trigger Plagiarism Check and AI Supervisor Matching
                MashrooiAIEngine.run_plagiarism_check(proposal)
                MashrooiAIEngine.generate_supervisor_suggestions(proposal)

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

    return render(
        request,
        "projects/proposal_list.html",
        {"proposals": proposals, "statuses": Proposal.Status.choices},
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

    return render(
        request,
        "projects/project_list.html",
        {
            "projects": projects,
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
        report = MashrooiAIEngine.run_plagiarism_check(proposal)
        log_audit(
            user=request.user,
            action="PLAGIARISM_CHECK_EXECUTED",
            entity_type="Proposal",
            entity_id=proposal.proposal_id,
            new_value=f"Similarity: {report.overall_similarity:.1f}%, Flagged: {report.is_flagged}",
            request=request,
        )
        messages.info(request, "Similarity check updated successfully.")
        return redirect("projects:plagiarism_report", proposal_id=proposal.proposal_id)

    report = getattr(proposal, "plagiarism_report", None)
    if report is None:
        report = MashrooiAIEngine.run_plagiarism_check(proposal)

    return render(
        request,
        "projects/plagiarism_report.html",
        {"proposal": proposal, "report": report},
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

                    # UC-17: Run Automated Documentation Quality Evaluation against college template
                    quality_report = TemplateQualityEvaluator.evaluate_document_version(
                        new_version
                    )

                    # UC-09 Step 5: Notify Supervisor
                    if project.supervisor:
                        notify_users(
                            [project.supervisor],
                            f"New Document Version Uploaded ({doc.title} v{new_version.version_number})",
                            f"{request.user.full_name} uploaded v{new_version.version_number} of '{doc.title}'. "
                            f"Template Quality Score: {quality_report.quality_score:.1f}%.",
                            notif_type="DOCUMENT",
                        )

                    log_audit(
                        user=request.user,
                        action="DOCUMENT_VERSION_UPLOADED",
                        entity_type="DocumentVersion",
                        entity_id=new_version.version_id,
                        new_value=f"{doc.title} v{new_version.version_number} (Quality: {quality_report.quality_score:.1f}%)",
                        request=request,
                    )

                messages.success(
                    request,
                    f"Uploaded '{doc.title}' (v{new_version.version_number}). "
                    f"Automated Template Quality Score: {quality_report.quality_score:.1f}%.",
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

    return render(
        request,
        "projects/document_workspace.html",
        {
            "project": project,
            "documents": documents,
            "upload_form": upload_form,
            "feedback_form": feedback_form,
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

    # Generate or refresh AI supervisor suggestions if requested or missing
    if request.GET.get("refresh") == "1" or not proposal.ai_suggestions.exists():
        MashrooiAIEngine.generate_supervisor_suggestions(proposal)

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
        },
    )



# =========================================================================

@login_required
def evaluate_project_view(request, project_id):
    project = get_object_or_404(Project, project_id=project_id)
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
        form = RubricEvaluationForm(rubric_criteria=rubric.criteria, initial_scores=evaluation.scores, initial={"comments": evaluation.comments})

    return render(
        request,
        "projects/evaluate_project.html",
        {"project": project, "form": form, "evaluation": evaluation, "rubric": rubric}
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
    status_counts = Project.objects.values("status").annotate(count=Count("status"))
    supervisor_workloads = User.objects.filter(role=User.Role.SUPERVISOR).annotate(
        assigned_count=Count("supervised_projects", filter=Q(supervised_projects__status__in=["APPROVED", "IN_PROGRESS"]))
    ).order_by("-assigned_count")

    archived_projects = Project.objects.filter(status=Project.Status.ARCHIVED).select_related("team", "supervisor", "proposal")

    return render(
        request,
        "projects/coordinator_analytics.html",
        {
            "total_projects": total_projects,
            "status_counts": status_counts,
            "supervisor_workloads": supervisor_workloads,
            "archived_projects": archived_projects,
        }
    )