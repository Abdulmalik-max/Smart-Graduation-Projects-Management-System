from django.urls import reverse
from accounts.models import User
from .models import Notification, Project, TeamMember


def role_navigation(request):
    """Provide role-specific navigation and notification context across all templates."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {
            "nav_student_project": None,
            "nav_coordinator_settings_url": None,
            "nav_unread_notifications_count": 0,
            "nav_notifications": [],
        }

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

    nav_coordinator_settings_url = (
        reverse("projects:coordinator_settings")
        if user.role in (User.Role.COORDINATOR, User.Role.ADMIN)
        else None
    )

    user_notifications = Notification.objects.filter(user=user)
    nav_unread_notifications_count = user_notifications.filter(is_read=False).count()
    nav_notifications = list(user_notifications[:8])

    return {
        "nav_student_project": nav_student_project,
        "nav_coordinator_settings_url": nav_coordinator_settings_url,
        "nav_unread_notifications_count": nav_unread_notifications_count,
        "nav_notifications": nav_notifications,
    }
