from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from accounts.models import User
from accounts.utils import log_audit

from .dashboard_services import get_operational_dashboard_context
from .models import (
    DefenseCommittee,
    Milestone,
    Notification,
    Project,
    Proposal,
    SupervisorAssignment,
    TeamMember,
)


def _safe_dashboard_redirect(request):
    next_url = request.POST.get("next", "").strip()
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect("projects:operational_dashboard")


@login_required
@role_required(
    User.Role.STUDENT,
    User.Role.SUPERVISOR,
    User.Role.COMMITTEE,
    User.Role.COORDINATOR,
    User.Role.ADMIN,
)
def operational_dashboard_view(request):
    """Render the role-tailored operational dashboard for daily actions and queues."""
    issue_filter = request.GET.get("issue", "")
    search_query = request.GET.get("q", "")
    context = get_operational_dashboard_context(
        request.user,
        issue_filter=issue_filter,
        search_query=search_query,
    )
    return render(
        request,
        "projects/dashboard/operational_dashboard.html",
        context,
    )


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
@require_POST
def dashboard_approve_proposal_view(request, proposal_id):
    """1-click proposal approval from the operational dashboard."""
    proposal = get_object_or_404(Proposal.objects.select_related("team"), proposal_id=proposal_id)

    with transaction.atomic():
        proposal.approve(request.user, comment=_("Approved via Operational Dashboard."))
        Project.objects.get_or_create(
            proposal=proposal,
            defaults={
                "team": proposal.team,
                "status": Project.Status.APPROVED,
            },
        )
        members = User.objects.filter(
            team_memberships__team=proposal.team,
            team_memberships__status=TeamMember.Status.APPROVED,
        )
        Notification.objects.bulk_create(
            [
                Notification(
                    user=member,
                    title=_("Proposal Approved"),
                    message=_("Your proposal '%(title)s' has been approved.")
                    % {"title": proposal.title},
                    type="PROPOSAL",
                )
                for member in members
            ]
        )
        log_audit(
            user=request.user,
            action="PROPOSAL_APPROVED",
            entity_type="Proposal",
            entity_id=proposal.proposal_id,
            new_value=f"Approved: {proposal.title}",
            request=request,
        )

    messages.success(
        request,
        _("Proposal '%(title)s' approved.") % {"title": proposal.title},
    )
    return _safe_dashboard_redirect(request)


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
@require_POST
def dashboard_assign_advisor_view(request, project_id):
    """1-click advisor assignment or reassignment from the operational dashboard."""
    project = get_object_or_404(
        Project.objects.select_related("proposal", "team", "supervisor"),
        project_id=project_id,
    )
    supervisor_id = request.POST.get("supervisor_id", "").strip()
    if not supervisor_id:
        messages.error(request, _("Please select an advisor to assign."))
        return _safe_dashboard_redirect(request)

    supervisor = get_object_or_404(
        User,
        user_id=supervisor_id,
        role=User.Role.SUPERVISOR,
        status=User.Status.ACTIVE,
    )

    with transaction.atomic():
        had_supervisor = project.supervisor_id is not None
        old_name = project.supervisor.full_name if project.supervisor else ""
        project.supervisor = supervisor
        project.save(update_fields=["supervisor"])

        SupervisorAssignment.objects.create(
            project=project,
            supervisor=supervisor,
            assigned_by=request.user,
            is_ai_recommended=False,
            status=(
                SupervisorAssignment.Status.REASSIGNED
                if had_supervisor
                else SupervisorAssignment.Status.ASSIGNED
            ),
        )

        members = list(
            User.objects.filter(
                team_memberships__team=project.team,
                team_memberships__status=TeamMember.Status.APPROVED,
            )
        )
        recipients = members + [supervisor]
        Notification.objects.bulk_create(
            [
                Notification(
                    user=recipient,
                    title=_("Advisor Assigned"),
                    message=_("%(advisor)s has been assigned to '%(project)s'.")
                    % {"advisor": supervisor.full_name, "project": project.proposal.title},
                    type="SUPERVISOR",
                )
                for recipient in recipients
            ]
        )
        log_audit(
            user=request.user,
            action="SUPERVISOR_ASSIGNED",
            entity_type="Project",
            entity_id=project.project_id,
            old_value=old_name,
            new_value=supervisor.full_name,
            request=request,
        )

    messages.success(
        request,
        _("Assigned %(advisor)s to '%(project)s'.")
        % {"advisor": supervisor.full_name, "project": project.proposal.title},
    )
    return _safe_dashboard_redirect(request)


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
@require_POST
def dashboard_send_reminder_view(request):
    """1-click reminder notification dispatch from the operational dashboard."""
    target_type = request.POST.get("target_type", "").strip()
    target_id = request.POST.get("target_id", "").strip()
    recipients = []
    title = _("Operational Reminder")
    body = _("Please review your pending graduation project action.")

    if target_type == "milestone":
        milestone = get_object_or_404(
            Milestone.objects.select_related("project", "project__team", "project__supervisor"),
            milestone_id=target_id,
        )
        recipients = list(
            User.objects.filter(
                team_memberships__team=milestone.project.team,
                team_memberships__status=TeamMember.Status.APPROVED,
            )
        )
        if milestone.project.supervisor:
            recipients.append(milestone.project.supervisor)
        title = _("Overdue Milestone Reminder")
        body = _("Milestone '%(title)s' (due %(due)s) requires immediate attention.") % {
            "title": milestone.title,
            "due": milestone.due_date.strftime("%Y-%m-%d"),
        }
    elif target_type == "defense":
        project = get_object_or_404(
            Project.objects.select_related("proposal", "defense_schedule"),
            project_id=target_id,
        )
        recipients = list(
            User.objects.filter(
                defense_assignments__defense__project=project
            ).distinct()
        )
        title = _("Pending Evaluation Grade Reminder")
        body = _("Please submit your rubric evaluation for '%(project)s'.") % {
            "project": project.proposal.title
        }
    elif target_type == "student":
        student = get_object_or_404(User, user_id=target_id, role=User.Role.STUDENT)
        recipients = [student]
        title = _("Team Formation Reminder")
        body = _("You are not yet in an approved graduation team. Please create or join a team.")
    else:
        messages.error(request, _("Invalid reminder target."))
        return _safe_dashboard_redirect(request)

    unique_recipients = list({u.user_id: u for u in recipients}.values())
    if unique_recipients:
        Notification.objects.bulk_create(
            [
                Notification(
                    user=recipient,
                    title=title,
                    message=body,
                    type="REMINDER",
                )
                for recipient in unique_recipients
            ]
        )
        log_audit(
            user=request.user,
            action="REMINDER_SENT",
            entity_type=target_type.capitalize(),
            entity_id=target_id,
            new_value=f"Sent to {len(unique_recipients)} recipient(s)",
            request=request,
        )
        messages.success(
            request,
            _("Reminder sent to %(count)d recipient(s).") % {"count": len(unique_recipients)},
        )
    else:
        messages.warning(request, _("No recipients found for this reminder."))

    return _safe_dashboard_redirect(request)
