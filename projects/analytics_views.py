from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from accounts.decorators import role_required
from accounts.models import User

from .analytics_services import (
    get_ai_quality_metrics,
    get_evaluation_defense_metrics,
    get_student_progress_metrics,
    get_supervisor_metrics,
)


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
