from accounts.models import User
from .models import Project, TeamMember


def role_navigation(request):
    """Provide role-specific navigation context across all templates."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"nav_student_project": None}

    nav_student_project = None
    if user.role == User.Role.STUDENT:
        nav_student_project = (
            Project.objects.select_related("proposal", "team")
            .filter(
                team__memberships__user=user,
                team__memberships__status=TeamMember.Status.APPROVED,
            )
            .first()
        )

    return {"nav_student_project": nav_student_project}
