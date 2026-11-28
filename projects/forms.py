import os
from django import forms
from accounts.forms import BootstrapFormMixin
from accounts.models import User
from .models import Proposal, Team , Document, Feedback, Milestone, Task, TeamMember , Defense
from django.db.models import Sum
from django.utils import timezone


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
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g., Mashrooi Pioneers"}),
            "description": forms.Textarea(
                attrs={"rows": 3, "placeholder": "Brief overview of your team's focus area..."}
            ),
        }

    def clean_name(self):
        name = self.cleaned_data.get("name", "").strip()
        if Team.objects.filter(name__iexact=name).exists():
            raise forms.ValidationError("Team name already exists. Please choose another name.")
        return name


class JoinTeamByCodeForm(BootstrapFormMixin, forms.Form):
    team_code = forms.CharField(
        max_length=15,
        label="Team Invitation Code",
        widget=forms.TextInput(attrs={"placeholder": "e.g., TM-8F3K9A2B"}),
    )


class AddMemberByStudentIdForm(BootstrapFormMixin, forms.Form):
    student_identifier = forms.CharField(
        max_length=100,
        label="Student ID or University Email",
        widget=forms.TextInput(attrs={"placeholder": "e.g., 24160126@su.edu.ye"}),
    )


class MilestoneForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Supervisor defines milestone with title, description, due date, and weight.
    """
    class Meta:
        model = Milestone
        fields = ["title", "description", "due_date", "weight"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g., Chapter 3: Requirements & UML Modeling"}),
            "description": forms.Textarea(attrs={"rows": 2, "placeholder": "Deliverables expected..."}),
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
            raise forms.ValidationError("Due date cannot be in the past.")
        return due_date

    def clean_weight(self):
        weight = self.cleaned_data.get("weight", 0.0)
        if weight <= 0 or weight > 100:
            raise forms.ValidationError("Weight must be between 1% and 100%.")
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
                    f"Total milestone weights cannot exceed 100%. Remaining available weight: {remaining:.1f}%."
                )
        return weight


class TaskForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Student creates a task under a milestone.
    """
    class Meta:
        model = Task
        fields = ["milestone", "title", "assigned_to", "due_date", "description"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g., Draw Class Diagram & ERD"}),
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
        empty_label="-- Create New Document Container --",
        label="Target Document (Leave blank to create a new document)",
    )
    title = forms.CharField(
        max_length=255,
        required=False,
        label="New Document Title",
        widget=forms.TextInput(attrs={"placeholder": "e.g., Mashrooi Final Graduation Report"}),
    )
    document_type = forms.ChoiceField(
        choices=Document.DocType.choices,
        required=False,
        label="Document Type",
    )
    milestone = forms.ModelChoiceField(
        queryset=Milestone.objects.none(),
        required=False,
        label="Linked Milestone (Optional)",
    )
    file = forms.FileField(
        label="Document File (.docx recommended for Template Quality Check, or .pdf)"
    )
    version_notes = forms.CharField(
        label="Version Notes (UC-09)",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Describe what was added or fixed in this version..."}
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
                raise forms.ValidationError("File type not allowed. Upload a .docx or .pdf file.")
            if uploaded_file.size > MAX_DOC_SIZE_MB * 1024 * 1024:
                raise forms.ValidationError(f"File size exceeds the {MAX_DOC_SIZE_MB}MB limit.")
        return uploaded_file

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("existing_document") and not cleaned.get("title"):
            self.add_error("title", "Provide a title when uploading a brand-new document.")
        return cleaned


class FeedbackForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Supervisor or Student adds threaded feedback comments.
    """
    parent_feedback_id = forms.UUIDField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = Feedback
        fields = ["comment"]
        widgets = {
            "comment": forms.Textarea(
                attrs={"rows": 2, "placeholder": "Write feedback or reply to thread..."}
            )
        }


class ProposalSubmissionForm(BootstrapFormMixin, forms.ModelForm):
    """
        - Team leader submits title, abstract, domain, and supporting documents.
    """
    DOMAIN_CHOICES = [
        ("Artificial Intelligence & Data Science", "Artificial Intelligence & Data Science"),
        ("Information Systems & ERP", "Information Systems & ERP"),
        ("Cybersecurity & Networks", "Cybersecurity & Networks"),
        ("Web & Mobile Cloud Applications", "Web & Mobile Cloud Applications"),
        ("Internet of Things (IoT) & Embedded Systems", "Internet of Things (IoT) & Embedded Systems"),
    ]
    domain = forms.ChoiceField(choices=DOMAIN_CHOICES)
    supporting_documents = MultipleFileField(
        label="Supporting Proposal Documents (.pdf, .docx - Max 10MB each)",
        required=True,
    )

    class Meta:
        model = Proposal
        fields = ["title", "domain", "abstract"]
        widgets = {
            "title": forms.TextInput(
                attrs={"placeholder": "Enter the full graduation project title"}
            ),
            "abstract": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": "Provide the problem statement, main objectives, and scope...",
                }
            ),
        }

    def clean_supporting_documents(self):
        files = self.cleaned_data.get("supporting_documents", [])
        for uploaded_file in files:
            ext = os.path.splitext(uploaded_file.name)[1].lower()
            if ext not in ALLOWED_EXTENSIONS:
                raise forms.ValidationError(
                    f"Unsupported file type '{ext}'. Only PDF and Word (.docx) files are allowed."
                )
            if uploaded_file.size > MAX_FILE_SIZE_MB * 1024 * 1024:
                raise forms.ValidationError(
                    f"File '{uploaded_file.name}' exceeds the {MAX_FILE_SIZE_MB}MB size limit."
                )
        return files


class ProposalReviewForm(BootstrapFormMixin, forms.Form):
    """
        - Approve, Reject, or Request Proposal Revision.
    """
    DECISION_CHOICES = [
        ("APPROVE", "Approve Proposal"),
        ("REVISION", "Request Proposal Revision"),
        ("REJECT", "Reject Proposal"),
    ]
    decision = forms.ChoiceField(choices=DECISION_CHOICES, label="Review Decision")
    review_comment = forms.CharField(
        label="Feedback & Review Notes",
        widget=forms.Textarea(
            attrs={"rows": 4, "placeholder": "Write detailed feedback or required modifications..."}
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
            field_label = f"{name} (Max: {max_score})"
            self.fields[name] = forms.FloatField(
                label=field_label,
                min_value=0.0,
                max_value=max_score,
                initial=initial_scores.get(name, 0.0),
                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.5"})
            )

        self.fields["comments"] = forms.CharField(
            label="Evaluation Comments & Recommendations",
            required=False,
            widget=forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Detailed feedback..."})
        )


class DefenseSchedulingForm(BootstrapFormMixin, forms.ModelForm):
    """Coordinator sets defense date, time, room, and assigns committee members."""
    rooms_choices = [
        ("Lab 3 - CS Faculty", "Lab 3 - Computer Science Faculty"),
        ("Lab 4 - IT Faculty", "Lab 4 - Information Technology Faculty"),
        ("Conference Hall A", "Conference Hall A"),
        ("Seminar Room 102", "Seminar Room 102"),
    ]
    room = forms.ChoiceField(choices=rooms_choices)
    committee_members = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        label="Assign Committee Members (Min 2-3)",
    )

    class Meta:
        model = Defense
        fields = ["defense_date", "defense_time", "room"]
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