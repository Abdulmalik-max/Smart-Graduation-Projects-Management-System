import os
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from accounts.decorators import role_required
from accounts.models import User
from accounts.utils import log_audit
from ai_engine.extractors import extract_text_from_file
from ai_engine.services import MashrooiAIEngine
from .forms import (
    AddMemberByStudentIdForm,
    JoinTeamByCodeForm,
    ProposalReviewForm,
    ProposalSubmissionForm,
    TeamCreateForm,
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

    context = {
        "team": team,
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
        Proposal.objects.select_related("team", "team__leader", "plagiarism_report")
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
@role_required(User.Role.COORDINATOR, User.Role.SUPERVISOR, User.Role.ADMIN)
def review_proposal_view(request, proposal_id):
    proposal = get_object_or_404(
        Proposal.objects.select_related("team", "team__leader", "plagiarism_report").prefetch_related(
            "attachments", "team__memberships__user"
        ),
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


# Coordinator Reviews AI Supervisor Suggestions and Confirms or Overrides
@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def supervisor_matching_view(request, proposal_id):
    proposal = get_object_or_404(Proposal.objects.select_related("team"), proposal_id=proposal_id)

    # Generate or refresh AI supervisor suggestions if requested or missing
    if request.GET.get("refresh") == "1" or not proposal.ai_suggestions.exists():
        MashrooiAIEngine.generate_supervisor_suggestions(proposal)

    suggestions = proposal.ai_suggestions.select_related("supervisor", "supervisor__department").all()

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