import secrets
import string
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.core.exceptions import ValidationError
from django.db.models import Sum

def generate_unique_team_code(length=8):
    alphabet = string.ascii_uppercase + string.digits
    return "TM-" + "".join(secrets.choice(alphabet) for _ in range(length))

class SubmissionWindow(models.Model):
    """
        - Configures proposal submission deadlines, AI plagiarism threshold, and active AI model.
    """
    class AIModelChoice(models.TextChoices):
        MINILM_TFIDF = "MINILM_TFIDF", _("MiniLM-L12-v2 + TF-IDF (Baseline)")
        MINILM_BM25 = "MINILM_BM25", _("MiniLM-L12-v2 + Bilingual BM25")
        MINILM_BGE_RERANKER = "MINILM_BGE_RERANKER", _("MiniLM-L12-v2 + BGE CrossEncoder Reranker")

    window_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    academic_year = models.CharField(max_length=20, default="2026-2027")
    proposal_deadline = models.DateTimeField()
    min_team_members = models.PositiveSmallIntegerField(default=2)
    max_team_members = models.PositiveSmallIntegerField(default=5)
    plagiarism_flag_threshold = models.FloatField(default=35.0)
    active_ai_model = models.CharField(
        max_length=40,
        choices=AIModelChoice.choices,
        default=AIModelChoice.MINILM_TFIDF,
    )
    is_active = models.BooleanField(default=True)

    @classmethod
    def get_active_flag_threshold(cls) -> float:
        window = cls.objects.filter(is_active=True).first() or cls.objects.first()
        return float(window.plagiarism_flag_threshold) if window else 35.0

    @classmethod
    def get_active_ai_model(cls) -> str:
        window = cls.objects.filter(is_active=True).first() or cls.objects.first()
        return window.active_ai_model if window else cls.AIModelChoice.MINILM_TFIDF

    def is_open(self):
        return self.is_active and timezone.now() <= self.proposal_deadline

    def __str__(self):
        return f"Submission Window ({self.academic_year}) - Due: {self.proposal_deadline:%Y-%m-%d %H:%M}"


class Team(models.Model):
    class Status(models.TextChoices):
        FORMING = "FORMING", _("Forming")
        ACTIVE = "ACTIVE", _("Active")
        LOCKED = "LOCKED", _("Locked")
        ARCHIVED = "ARCHIVED", _("Archived")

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
        PENDING = "PENDING", _("Pending Approval")
        APPROVED = "APPROVED", _("Approved")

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
        DRAFT = "DRAFT", _("Draft")
        PENDING_REVIEW = "PENDING_REVIEW", _("Pending Review")
        REVISION_REQUIRED = "REVISION_REQUIRED", _("Revision Required")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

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
        DRAFT = "DRAFT", _("Draft")
        APPROVED = "APPROVED", _("Approved")
        IN_PROGRESS = "IN_PROGRESS", _("In Progress")
        COMPLETED = "COMPLETED", _("Completed")
        ARCHIVED = "ARCHIVED", _("Archived")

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


class Milestone(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        IN_PROGRESS = "IN_PROGRESS", _("In Progress")
        COMPLETED = "COMPLETED", _("Completed")
        OVERDUE = "OVERDUE", _("Overdue")

    milestone_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="milestones")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    weight = models.FloatField(help_text="Percentage weight of total project (e.g., 20.0)")
    due_date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date"]

    @property
    def is_overdue(self):
        return (
            self.status != self.Status.COMPLETED
            and self.due_date < timezone.now().date()
        )

    @property
    def completion_percentage(self):
        total_tasks = self.tasks.count()
        if total_tasks == 0:
            return 100.0 if self.status == self.Status.COMPLETED else 0.0
        completed_tasks = self.tasks.filter(status=Task.Status.DONE).count()
        return round((completed_tasks / total_tasks) * 100.0, 1)

    def update_status(self):
        total = self.tasks.count()
        if total > 0:
            done_count = self.tasks.filter(status=Task.Status.DONE).count()
            in_prog_count = self.tasks.filter(status=Task.Status.IN_PROGRESS).count()
            if done_count == total:
                self.status = self.Status.COMPLETED
            elif done_count > 0 or in_prog_count > 0:
                self.status = (
                    self.Status.OVERDUE
                    if self.due_date < timezone.now().date()
                    else self.Status.IN_PROGRESS
                )
            else:
                self.status = (
                    self.Status.OVERDUE
                    if self.due_date < timezone.now().date()
                    else self.Status.PENDING
                )
            self.save(update_fields=["status"])

    def __str__(self):
        return f"{self.title} ({self.weight}%)"


class Task(models.Model):
    class Status(models.TextChoices):
        TODO = "TODO", _("To Do")
        IN_PROGRESS = "IN_PROGRESS", _("In Progress")
        DONE = "DONE", _("Done")

    task_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    milestone = models.ForeignKey(Milestone, on_delete=models.CASCADE, related_name="tasks")
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tasks",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    created_at = models.DateTimeField(auto_now_add=True)

    def update_status(self, new_status):
        self.status = new_status
        self.save(update_fields=["status"])
        self.milestone.update_status()

    def __str__(self):
        return f"{self.title} [{self.get_status_display()}]"


class Document(models.Model):
    class DocType(models.TextChoices):
        PROPOSAL_DOC = "PROPOSAL_DOC", _("Proposal Document")
        CHAPTER_DRAFT = "CHAPTER_DRAFT", _("Chapter Draft")
        PROGRESS_REPORT = "PROGRESS_REPORT", _("Progress Report")
        FINAL_THESIS = "FINAL_THESIS", _("Final Graduation Report")

    document_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="documents"
    )
    milestone = models.ForeignKey(
        Milestone,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="documents",
    )
    title = models.CharField(max_length=255)
    document_type = models.CharField(
        max_length=30, choices=DocType.choices, default=DocType.FINAL_THESIS
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_documents",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    @property
    def latest_version(self):
        return self.versions.order_by("-version_number").first()

    def create_version(self, uploaded_file, uploaded_by, version_notes=""):
        last_ver = self.latest_version
        next_number = (last_ver.version_number + 1) if last_ver else 1
        return DocumentVersion.objects.create(
            document=self,
            version_number=next_number,
            file=uploaded_file,
            version_notes=version_notes,
            uploaded_by=uploaded_by,
        )

    def __str__(self):
        return f"{self.title} ({self.get_document_type_display()})"


class DocumentVersion(models.Model):
    version_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        Document, on_delete=models.CASCADE, related_name="versions"
    )
    version_number = models.PositiveIntegerField(default=1)
    file = models.FileField(upload_to="project_docs/%Y/%m/")
    version_notes = models.TextField(blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uploaded_versions",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_number"]
        unique_together = ("document", "version_number")

    def __str__(self):
        return f"{self.document.title} - v{self.version_number}"


class Feedback(models.Model):
    feedback_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document_version = models.ForeignKey(
        DocumentVersion, on_delete=models.CASCADE, related_name="feedbacks"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="feedbacks"
    )
    parent_feedback = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="replies",
    )
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Feedback by {self.user.full_name} on v{self.document_version.version_number}"


class DocumentQualityReport(models.Model):
    """
        - Stores Automated Documentation Quality Evaluation results.
    """
    quality_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document_version = models.OneToOneField(
        DocumentVersion, on_delete=models.CASCADE, related_name="quality_report"
    )
    quality_score = models.FloatField(default=0.0, help_text="Score from 0.0 to 100.0")
    is_compliant = models.BooleanField(default=False, help_text="True if score >= 75%")
    section_checks = models.JSONField(
        default=list, help_text="Checklist of required front-matter and chapter sections"
    )
    formatting_checks = models.JSONField(
        default=list, help_text="Checklist of margins, headings, tables, and figures"
    )
    feedback_summary = models.JSONField(
        default=list, help_text="Actionable recommendations for missing or unformatted items"
    )
    evaluated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Quality Score: {self.quality_score:.1f}% for {self.document_version}"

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
        ASSIGNED = "ASSIGNED", _("Assigned")
        REASSIGNED = "REASSIGNED", _("Reassigned")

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



class EvaluationRubric(models.Model):
    """Defines rubric criteria set by the Coordinator for UC-10."""
    rubric_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    academic_year = models.CharField(max_length=20, default="2026-2027")
    title = models.CharField(max_length=200, default="Standard Graduation Project Rubric")
    criteria = models.JSONField(
        default=list,
        help_text="List of criteria with name, max_score, and description (e.g. Documentation, Implementation, Presentation, Q&A)"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} ({self.academic_year})"


class Evaluation(models.Model):
    """Implements Evaluation from Class Diagram (Fig. 7), ERD (Fig. 13), and UC-10."""
    evaluation_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="evaluations"
    )
    evaluator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submitted_evaluations"
    )
    scores = models.JSONField(
        default=dict, help_text="Mapping of criterion name to awarded score"
    )
    total_score = models.FloatField(default=0.0)
    comments = models.TextField(blank=True)
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("project", "evaluator")

    def calculate_total(self):
        """Class Diagram (Fig. 7) method: computes sum of criterion scores."""
        if isinstance(self.scores, dict):
            self.total_score = float(sum(float(v) for v in self.scores.values() if v))
        self.save(update_fields=["total_score"])

    def __str__(self):
        return f"Evaluation for {self.project} by {self.evaluator.full_name}: {self.total_score}"


class DefenseCommittee(models.Model):
    """Implements Defense Committee assignment from Class Diagram (Fig. 7) & ERD (Fig. 13)."""
    defense_committee_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    defense = models.ForeignKey(
        "Defense", on_delete=models.CASCADE, related_name="committee_members"
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="defense_assignments"
    )
    role_in_committee = models.CharField(max_length=50, default="Examiner Member")

    class Meta:
        unique_together = ("defense", "member")


class Defense(models.Model):
    """Implements Defense and conflict-free scheduling from Class Diagram (Fig. 7), ERD (Fig. 13), UC-11 & UC-18."""
    defense_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.OneToOneField(
        Project, on_delete=models.CASCADE, related_name="defense_schedule"
    )
    defense_date = models.DateField()
    defense_time = models.TimeField()
    room = models.CharField(max_length=100, help_text="e.g. Lab 3, Faculty of Computer Science")
    status = models.CharField(
        max_length=30,
        choices=[
            ("SCHEDULED", _("Scheduled")),
            ("RESCHEDULED", _("Rescheduled")),
            ("COMPLETED", _("Completed")),
            ("CANCELLED", _("Cancelled"))
        ],
        default="SCHEDULED"
    )
    scheduled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="scheduled_defenses"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Defense for {self.project} on {self.defense_date} at {self.defense_time} in {self.room}"



class BackgroundJob(models.Model):
    """Tracks asynchronous AI inference and document quality evaluation jobs."""

    class JobType(models.TextChoices):
        PLAGIARISM_CHECK = "PLAGIARISM_CHECK", _("Plagiarism Check")
        SUPERVISOR_MATCHING = "SUPERVISOR_MATCHING", _("Supervisor Matching")
        QUALITY_CHECK = "QUALITY_CHECK", _("Document Quality Check")

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        RUNNING = "RUNNING", _("Running")
        COMPLETED = "COMPLETED", _("Completed")
        FAILED = "FAILED", _("Failed")

    job_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job_type = models.CharField(max_length=40, choices=JobType.choices)
    target_id = models.UUIDField(db_index=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.job_type} ({self.status}) -> {self.target_id}"
