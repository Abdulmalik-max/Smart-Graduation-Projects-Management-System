from datetime import timedelta
from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone
from projects.models import Milestone, Notification, TeamMember


class Command(BaseCommand):
    help = "Sends daily in-app and email reminders for milestones due within 3 days."

    def handle(self, *args, **options):
        today = timezone.now().date()
        target_window = today + timedelta(days=3)

        upcoming_milestones = Milestone.objects.filter(
            due_date__gte=today,
            due_date__lte=target_window,
        ).exclude(status=Milestone.Status.COMPLETED).select_related("project__team")

        sent_count = 0
        for milestone in upcoming_milestones:
            days_left = (milestone.due_date - today).days
            memberships = milestone.project.team.memberships.filter(
                status=TeamMember.Status.APPROVED
            ).select_related("user")

            recipient_emails = []
            for m in memberships:
                Notification.objects.create(
                    user=m.user,
                    title=f"Deadline Reminder: {milestone.title} (Due in {days_left} day(s))",
                    message=(
                        f"Milestone '{milestone.title}' for project '{milestone.project}' "
                        f"is due on {milestone.due_date}. Current completion: {milestone.completion_percentage}%."
                    ),
                    type="DEADLINE_REMINDER",
                )
                if m.user.email:
                    recipient_emails.append(m.user.email)
                sent_count += 1

            if recipient_emails:
                send_mail(
                    subject=f"[Mashrooi GPMS] Upcoming Milestone Due: {milestone.title}",
                    message=(
                        f"Dear Team '{milestone.project.team.name}',\n\n"
                        f"This is an automated reminder that milestone '{milestone.title}' "
                        f"(Weight: {milestone.weight}%) is due on {milestone.due_date} ({days_left} day(s) remaining).\n"
                        f"Please update your task statuses and upload required documentation.\n"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=recipient_emails,
                    fail_silently=True,
                )

        self.stdout.write(
            self.style.SUCCESS(f"UC-12: Sent {sent_count} deadline reminder notifications.")
        )