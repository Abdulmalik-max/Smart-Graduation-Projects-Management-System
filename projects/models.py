import secrets
import string
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone

def generate_unique_team_code(length=8):
    alphabet = string.ascii_uppercase + string.digits
    return "TM-" + "".join(secrets.choice(alphabet) for _ in range(length))

class SubmissionWindow(models.Model):
    """
        - Configures proposal submission deadlines.
    """
    window_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    academic_year = models.CharField(max_length=20, default="2026-2027")
    proposal_deadline = models.DateTimeField()
    min_team_members = models.PositiveSmallIntegerField(default=2)
    max_team_members = models.PositiveSmallIntegerField(default=5)
    is_active = models.BooleanField(default=True)

    def is_open(self):
        return self.is_active and timezone.now() <= self.proposal_deadline

    def __str__(self):
        return f"Submission Window ({self.academic_year}) - Due: {self.proposal_deadline:%Y-%m-%d %H:%M}"


class Team(models.Model):
    class Status(models.TextChoices):
        FORMING = "FORMING", "Forming"
        ACTIVE = "ACTIVE", "Active"
        LOCKED = "LOCKED", "Locked"
        ARCHIVED = "ARCHIVED", "Archived"

    team_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    team_code = models.CharField(max_length=15, unique=True, editable=False)
    leader = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="led_team",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.team_code:
            code = generate_unique_team_code()
            while Team.objects.filter(team_code=code).exists():
                code = generate_unique_team_code()
            self.team_code = code
        super().save(*args, **kwargs)


    def add_member(self, user, status="APPROVED"):
        return TeamMember.objects.get_or_create(
            team=self, user=user, defaults={"status": status}
        )

    def remove_member(self, user):
        if user != self.leader:
            TeamMember.objects.filter(team=self, user=user).delete()

    def assign_leader(self, new_leader):
        if TeamMember.objects.filter(
            team=self, user=new_leader, status=TeamMember.Status.APPROVED
        ).exists():
            self.leader = new_leader
            self.save(update_fields=["leader"])

    @property
    def approved_members_count(self):
        return self.memberships.filter(status=TeamMember.Status.APPROVED).count()

    def __str__(self):
        return f"{self.name} ({self.team_code})"


class TeamMember(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Approval"
        APPROVED = "APPROVED", "Approved"

    team_member_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_memberships"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.APPROVED)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("team", "user")

    def __str__(self):
        return f"{self.user.full_name} -> {self.team.name} ({self.status})"


class Proposal(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PENDING_REVIEW = "PENDING_REVIEW", "Pending Review"
        REVISION_REQUIRED = "REVISION_REQUIRED", "Request Revision"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    proposal_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="proposals")
    title = models.CharField(max_length=255)
    abstract = models.TextField()
    domain = models.CharField(max_length=150)
    status = models.CharField(
        max_length=25, choices=Status.choices, default=Status.PENDING_REVIEW
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_proposals",
    )
    review_comment = models.TextField(blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def approve(self, reviewer, comment=""):
        self.status = self.Status.APPROVED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_comment = comment
        self.save()

    def reject(self, reviewer, comment=""):
        self.status = self.Status.REJECTED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_comment = comment
        self.save()

    def request_revision(self, reviewer, comment=""):
        self.status = self.Status.REVISION_REQUIRED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_comment = comment
        self.save()

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"


class ProposalAttachment(models.Model):
    attachment_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.ForeignKey(
        Proposal, on_delete=models.CASCADE, related_name="attachments"
    )
    file = models.FileField(upload_to="proposals/%Y/%m/")
    file_name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=50)
    extracted_text = models.TextField(blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.file_name


class Notification(models.Model):
    notification_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    type = models.CharField(max_length=50, default="PROPOSAL")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def mark_as_read(self):
        self.is_read = True
        self.save(update_fields=["is_read"])


class Project(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        APPROVED = "APPROVED", "Approved"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        COMPLETED = "COMPLETED", "Completed"
        ARCHIVED = "ARCHIVED", "Archived"

    project_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.OneToOneField(
        Proposal, on_delete=models.CASCADE, related_name="project"
    )
    team = models.OneToOneField(Team, on_delete=models.CASCADE, related_name="project")
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="supervised_projects",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.APPROVED
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.proposal.title


class PlagiarismReport(models.Model):
    """
        - Stores similarity check results and highlighted matches.
    """
    report_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.OneToOneField(
        Proposal, on_delete=models.CASCADE, related_name="plagiarism_report"
    )
    overall_similarity = models.FloatField(default=0.0, help_text="Percentage 0.0 to 100.0")
    is_flagged = models.BooleanField(default=False, help_text="True if similarity >= 35%")
    matched_sources = models.JSONField(
        default=list,
        help_text="List of matched past projects with scores and highlighted sentence pairs",
    )
    generated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Similarity Report for {self.proposal.title}: {self.overall_similarity:.1f}%"


class SupervisorSuggestion(models.Model):
    """
        - Stores AI-generated supervisor candidates and match scores.
    """
    suggestion_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.ForeignKey(
        Proposal, on_delete=models.CASCADE, related_name="ai_suggestions"
    )
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_matches"
    )
    semantic_score = models.FloatField(help_text="0.0 to 100.0 expertise similarity")
    workload_score = models.FloatField(help_text="0.0 to 100.0 capacity availability score")
    degree_bonus = models.FloatField(default=0.0)
    final_match_score = models.FloatField(help_text="Weighted composite score (0 to 100)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-final_match_score"]
        unique_together = ("proposal", "supervisor")


class SupervisorAssignment(models.Model):
    class Status(models.TextChoices):
        ASSIGNED = "ASSIGNED", "Assigned"
        REASSIGNED = "REASSIGNED", "Reassigned"

    assigned_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="assignments"
    )
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="assignments"
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="confirmed_assignments",
    )
    is_ai_recommended = models.BooleanField(default=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ASSIGNED
    )
    assigned_at = models.DateTimeField(auto_now_add=True)