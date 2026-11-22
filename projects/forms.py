import os
from django import forms
from accounts.forms import BootstrapFormMixin
from accounts.models import User
from .models import Proposal, Team

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc"}
MAX_FILE_SIZE_MB = 10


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