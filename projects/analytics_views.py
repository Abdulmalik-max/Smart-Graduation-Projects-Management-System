from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.decorators import role_required
from accounts.models import User
from accounts.utils import log_audit

from .analytics_services import (
    get_ai_model_comparison_metrics,
    get_ai_quality_metrics,
    get_evaluation_defense_metrics,
    get_student_progress_metrics,
    get_supervisor_metrics,
)
from .models import SubmissionWindow


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def ai_quality_analytics_view(request):
    """AI plagiarism distribution and document template quality analytics."""
    metrics = get_ai_quality_metrics()
    return render(
        request,
        "projects/analytics/ai_quality.html",
        metrics,
    )


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN, User.Role.COMMITTEE)
def evaluation_analytics_view(request):
    """Rubric evaluation scores, grade distribution, and defense completion analytics."""
    metrics = get_evaluation_defense_metrics(request.user)
    return render(
        request,
        "projects/analytics/evaluations.html",
        metrics,
    )


@login_required
@role_required(User.Role.SUPERVISOR)
def supervisor_analytics_view(request):
    """Supervisor workload, project milestone progress, and pending review analytics."""
    metrics = get_supervisor_metrics(request.user)
    return render(
        request,
        "projects/analytics/supervisor.html",
        metrics,
    )


@login_required
@role_required(User.Role.STUDENT)
def student_analytics_view(request):
    """Student team milestone completion, task breakdown, and document quality progression."""
    metrics = get_student_progress_metrics(request.user)
    return render(
        request,
        "projects/analytics/student_progress.html",
        metrics,
    )


@login_required
@role_required(User.Role.COORDINATOR, User.Role.ADMIN)
def ai_model_comparison_view(request):
    """Compare available AI models and allow Admins to select the active AI model."""
    if request.method == "POST":
        if request.user.role != User.Role.ADMIN and not request.user.is_superuser:
            raise PermissionDenied("Only administrators can change the active AI model.")

        selected_model = request.POST.get("active_ai_model", "").strip()
        valid_choices = dict(SubmissionWindow.AIModelChoice.choices)
        if selected_model not in valid_choices:
            messages.error(request, _("Invalid AI model selection."))
            return redirect("projects:ai_model_comparison")

        window = SubmissionWindow.objects.filter(is_active=True).first() or SubmissionWindow.objects.first()
        if not window:
            window = SubmissionWindow.objects.create(
                proposal_deadline=timezone.now() + timezone.timedelta(days=30),
                active_ai_model=selected_model,
            )
        else:
            old_model = window.active_ai_model
            window.active_ai_model = selected_model
            window.save(update_fields=["active_ai_model"])
            log_audit(
                user=request.user,
                action="AI_MODEL_SELECTED",
                entity_type="SubmissionWindow",
                entity_id=window.window_id,
                old_value=old_model,
                new_value=selected_model,
                request=request,
            )

        messages.success(
            request,
            _("Active AI model updated to %(model)s.") % {"model": valid_choices[selected_model]},
        )
        return redirect("projects:ai_model_comparison")

    metrics = get_ai_model_comparison_metrics()
    return render(
        request,
        "projects/analytics/ai_models.html",
        metrics,
    )
