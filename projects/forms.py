import os
from django import forms
from accounts.forms import BootstrapFormMixin
from accounts.models import User
from .models import Proposal, Team, Document, Feedback, Milestone, Task, TeamMember, Defense, SubmissionWindow
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc"}
MAX_FILE_SIZE_MB = 10

ALLOWED_DOC_EXTENSIONS = {".docx", ".pdf"}
MAX_DOC_SIZE_MB = 15


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            return [single_file_clean(d, initial) for d in data]
        return [single_file_clean(data, initial)] if data else []


class TeamCreateForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Student enters team name and description.
    """
    class Meta:
        model = Team
        fields = ["name", "description"]
        labels = {
            "name": _("Team Name"),
            "description": _("Description"),
        }
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("e.g., Smart Campus Systems")}),
            "description": forms.Textarea(
                attrs={"rows": 3, "placeholder": _("Brief overview of your team's focus area...")}
            ),
        }

    def clean_name(self):
        name = self.cleaned_data.get("name", "").strip()
        if Team.objects.filter(name__iexact=name).exists():
            raise forms.ValidationError(_("Team name already exists. Please choose another name."))
        return name


class JoinTeamByCodeForm(BootstrapFormMixin, forms.Form):
    team_code = forms.CharField(
        max_length=15,
        label=_("Team Invitation Code"),
        widget=forms.TextInput(attrs={"placeholder": "TM-8F3K9A2B"}),
    )


class AddMemberByStudentIdForm(BootstrapFormMixin, forms.Form):
    student_identifier = forms.CharField(
        max_length=100,
        label=_("Student ID or University Email"),
        widget=forms.TextInput(attrs={"placeholder": "24160126@su.edu.ye"}),
    )


class MilestoneForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Supervisor defines milestone with title, description, due date, and weight.
    """
    class Meta:
        model = Milestone
        fields = ["title", "description", "due_date", "weight"]
        labels = {
            "title": _("Milestone Title"),
            "description": _("Description"),
            "due_date": _("Due Date"),
            "weight": _("Weight (%)"),
        }
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": _("e.g., Chapter 3: Requirements & UML Modeling")}),
            "description": forms.Textarea(attrs={"rows": 2, "placeholder": _("Deliverables expected...")}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
            "weight": forms.NumberInput(attrs={"min": 1, "max": 100, "step": "0.5", "placeholder": "25.0"}),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project

    def clean_due_date(self):
        due_date = self.cleaned_data.get("due_date")
        # Resolves UC-08 Outstanding Issue: "Due date in past"
        if due_date and due_date < timezone.now().date():
            raise forms.ValidationError(_("Due date cannot be in the past."))
        return due_date

    def clean_weight(self):
        weight = self.cleaned_data.get("weight", 0.0)
        if weight <= 0 or weight > 100:
            raise forms.ValidationError(_("Weight must be between 1% and 100%."))
        if self.project:
            existing_weight = (
                self.project.milestones.exclude(pk=self.instance.pk)
                .aggregate(total=Sum("weight"))
                .get("total")
                or 0.0
            )
            if existing_weight + weight > 100.0:
                remaining = max(0.0, 100.0 - existing_weight)
                raise forms.ValidationError(
                    _("Total milestone weights cannot exceed 100%%. Remaining available weight: %(remaining).1f%%.")
                    % {"remaining": remaining}
                )
        return weight


class TaskForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Student creates a task under a milestone.
    """
    class Meta:
        model = Task
        fields = ["milestone", "title", "assigned_to", "due_date", "description"]
        labels = {
            "milestone": _("Milestone"),
            "title": _("Task Title"),
            "assigned_to": _("Assigned To"),
            "due_date": _("Due Date"),
            "description": _("Description"),
        }
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": _("e.g., Draw Class Diagram & ERD")}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        if project:
            self.fields["milestone"].queryset = project.milestones.all()
            team_user_ids = project.team.memberships.filter(
                status=TeamMember.Status.APPROVED
            ).values_list("user_id", flat=True)
            self.fields["assigned_to"].queryset = User.objects.filter(user_id__in=team_user_ids)


class DocumentVersionUploadForm(BootstrapFormMixin, forms.Form):
    """
        - Student uploads a new document or a new version of an existing document.
    """
    existing_document = forms.ModelChoiceField(
        queryset=Document.objects.none(),
        required=False,
        empty_label=_("Create New Document"),
        label=_("Target Document"),
    )
    title = forms.CharField(
        max_length=255,
        required=False,
        label=_("New Document Title"),
        widget=forms.TextInput(attrs={"placeholder": _("e.g., Final Graduation Report")}),
    )
    document_type = forms.ChoiceField(
        choices=Document.DocType.choices,
        required=False,
        label=_("Document Type"),
    )
    milestone = forms.ModelChoiceField(
        queryset=Milestone.objects.none(),
        required=False,
        label=_("Linked Milestone (Optional)"),
    )
    file = forms.FileField(
        label=_("Document File (.docx or .pdf)")
    )
    version_notes = forms.CharField(
        label=_("Version Notes"),
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": _("Describe what was added or fixed in this version...")}
        ),
        required=True,
    )

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        if project:
            self.fields["existing_document"].queryset = project.documents.all()
            self.fields["milestone"].queryset = project.milestones.all()

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        if uploaded_file:
            ext = os.path.splitext(uploaded_file.name)[1].lower()
            if ext not in ALLOWED_DOC_EXTENSIONS:
                raise forms.ValidationError(_("File type not allowed. Upload a .docx or .pdf file."))
            if uploaded_file.size > MAX_DOC_SIZE_MB * 1024 * 1024:
                raise forms.ValidationError(_("File size exceeds the %(size)sMB limit.") % {"size": MAX_DOC_SIZE_MB})
        return uploaded_file

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("existing_document") and not cleaned.get("title"):
            self.add_error("title", _("Provide a title when uploading a new document."))
        return cleaned


class FeedbackForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Supervisor or Student adds threaded feedback comments.
    """
    parent_feedback_id = forms.UUIDField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = Feedback
        fields = ["comment"]
        labels = {
            "comment": _("Comment"),
        }
        widgets = {
            "comment": forms.Textarea(
                attrs={"rows": 2, "placeholder": _("Write feedback or reply to thread...")}
            )
        }


class ProposalSubmissionForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Team leader submits title, abstract, domain, and supporting documents.
    """
    DOMAIN_CHOICES = [
        ("Artificial Intelligence & Data Science", _("Artificial Intelligence & Data Science")),
        ("Information Systems & ERP", _("Information Systems & ERP")),
        ("Cybersecurity & Networks", _("Cybersecurity & Networks")),
        ("Web & Mobile Cloud Applications", _("Web & Mobile Cloud Applications")),
        ("Internet of Things (IoT) & Embedded Systems", _("Internet of Things (IoT) & Embedded Systems")),
    ]
    domain = forms.ChoiceField(choices=DOMAIN_CHOICES, label=_("Domain"))
    supporting_documents = MultipleFileField(
        label=_("Supporting Proposal Documents (.pdf, .docx — Max 10MB each)"),
        required=True,
    )

    class Meta:
        model = Proposal
        fields = ["title", "domain", "abstract"]
        labels = {
            "title": _("Proposal Title"),
            "abstract": _("Abstract"),
        }
        widgets = {
            "title": forms.TextInput(
                attrs={"placeholder": _("Enter the full graduation project title")}
            ),
            "abstract": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": _("Provide the problem statement, main objectives, and scope..."),
                }
            ),
        }

    def clean_supporting_documents(self):
        files = self.cleaned_data.get("supporting_documents", [])
        for uploaded_file in files:
            ext = os.path.splitext(uploaded_file.name)[1].lower()
            if ext not in ALLOWED_EXTENSIONS:
                raise forms.ValidationError(
                    _("Unsupported file type '%(ext)s'. Only PDF and Word (.docx) files are allowed.") % {"ext": ext}
                )
            if uploaded_file.size > MAX_FILE_SIZE_MB * 1024 * 1024:
                raise forms.ValidationError(
                    _("File '%(name)s' exceeds the %(size)sMB size limit.")
                    % {"name": uploaded_file.name, "size": MAX_FILE_SIZE_MB}
                )
        return files


class ProposalReviewForm(BootstrapFormMixin, forms.Form):
    """
        - Approve, Reject, or Request Proposal Revision.
    """
    DECISION_CHOICES = [
        ("APPROVE", _("Approve Proposal")),
        ("REVISION", _("Request Proposal Revision")),
        ("REJECT", _("Reject Proposal")),
    ]
    decision = forms.ChoiceField(choices=DECISION_CHOICES, label=_("Review Decision"))
    review_comment = forms.CharField(
        label=_("Feedback & Review Notes"),
        widget=forms.Textarea(
            attrs={"rows": 4, "placeholder": _("Write detailed feedback or required modifications...")}
        ),
        required=True,
    )


class RubricEvaluationForm(forms.Form):
    """UC-10: Committee member enters scores for each criterion and general comments."""
    def __init__(self, *args, rubric_criteria=None, initial_scores=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.rubric_criteria = rubric_criteria or []
        initial_scores = initial_scores or {}

        for criterion in self.rubric_criteria:
            name = criterion["name"]
            max_score = float(criterion.get("max_score", 25))
            field_label = f"{name} ({_('Max')}: {max_score:g})"
            self.fields[name] = forms.FloatField(
                label=field_label,
                min_value=0.0,
                max_value=max_score,
                initial=initial_scores.get(name, 0.0),
                widget=forms.NumberInput(attrs={"class": "form-control tabular-nums", "step": "0.5"})
            )

        self.fields["comments"] = forms.CharField(
            label=_("Evaluation Comments & Recommendations"),
            required=False,
            widget=forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": _("Detailed feedback...")})
        )


class DefenseSchedulingForm(BootstrapFormMixin, forms.ModelForm):
    """Coordinator sets defense date, time, room, and assigns committee members."""
    rooms_choices = [
        ("Lab 3 - CS Faculty", _("Lab 3 — Computer Science Faculty")),
        ("Lab 4 - IT Faculty", _("Lab 4 — Information Technology Faculty")),
        ("Conference Hall A", _("Conference Hall A")),
        ("Seminar Room 102", _("Seminar Room 102")),
    ]
    room = forms.ChoiceField(choices=rooms_choices, label=_("Room"))
    committee_members = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        label=_("Committee Members (2–3 required)"),
    )

    class Meta:
        model = Defense
        fields = ["defense_date", "defense_time", "room"]
        labels = {
            "defense_date": _("Defense Date"),
            "defense_time": _("Defense Time"),
        }
        widgets = {
            "defense_date": forms.DateInput(attrs={"type": "date"}),
            "defense_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["committee_members"].queryset = User.objects.filter(
            role__in=[User.Role.COMMITTEE, User.Role.SUPERVISOR],
            status=User.Status.ACTIVE
        ).order_by("full_name")


class CoordinatorSettingsForm(BootstrapFormMixin, forms.ModelForm):
    """Allows coordinators to configure SubmissionWindow and AI plagiarism flag threshold."""

    class Meta:
        model = SubmissionWindow
        fields = [
            "academic_year",
            "proposal_deadline",
            "min_team_members",
            "max_team_members",
            "plagiarism_flag_threshold",
            "is_active",
        ]
        labels = {
            "academic_year": _("Academic Year"),
            "proposal_deadline": _("Proposal Submission Deadline"),
            "min_team_members": _("Minimum Team Members"),
            "max_team_members": _("Maximum Team Members"),
            "plagiarism_flag_threshold": _("AI Plagiarism Flag Threshold (%)"),
            "is_active": _("Submission Window Active"),
        }
        widgets = {
            "academic_year": forms.TextInput(attrs={"placeholder": _("e.g., 2026-2027")}),
            "proposal_deadline": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "min_team_members": forms.NumberInput(attrs={"min": 1, "max": 10}),
            "max_team_members": forms.NumberInput(attrs={"min": 1, "max": 15}),
            "plagiarism_flag_threshold": forms.NumberInput(
                attrs={"min": 0, "max": 100, "step": "0.5"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proposal_deadline"].input_formats = [
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
        ]

    def clean(self):
        cleaned = super().clean()
        min_m = cleaned.get("min_team_members")
        max_m = cleaned.get("max_team_members")
        threshold = cleaned.get("plagiarism_flag_threshold")
        if min_m is not None and min_m < 1:
            self.add_error("min_team_members", _("Minimum team members must be at least 1."))
        if min_m is not None and max_m is not None and max_m < min_m:
            self.add_error(
                "max_team_members",
                _("Maximum team members must be greater than or equal to minimum team members."),
            )
        if threshold is not None and not (0.0 <= threshold <= 100.0):
            self.add_error(
                "plagiarism_flag_threshold",
                _("Plagiarism flag threshold must be between 0 and 100."),
            )
        return cleaned