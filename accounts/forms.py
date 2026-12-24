import re
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext_lazy as _
from .models import User, Department


class BootstrapFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if isinstance(field.widget, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                continue
            if isinstance(field.widget, forms.CheckboxInput):
                css_class = "form-check-input"
            elif isinstance(field.widget, forms.Select):
                css_class = "form-select"
            else:
                css_class = "form-control"
            field.widget.attrs.setdefault("class", css_class)


class DepartmentChoiceField(forms.ChoiceField):
    """
    Dropdown choice field for departments displaying:
    IS, CS, IT, CYS, AI, DS.
    Seamlessly resolves to the corresponding Department model instance,
    while also accepting direct Department PKs/UUIDs for backwards compatibility.
    """
    DEPARTMENT_NAMES = ["IS", "CS", "IT", "CYS", "AI", "DS"]

    def __init__(self, *args, **kwargs):
        choices = [("", _("Select Department"))] + [(name, name) for name in self.DEPARTMENT_NAMES]
        kwargs.setdefault("choices", choices)
        kwargs.setdefault("required", True)
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        if isinstance(value, Department):
            return value.name if value.name in self.DEPARTMENT_NAMES else str(value.pk)
        return value

    def validate(self, value):
        if self.required and not value:
            raise forms.ValidationError(_("Please select a department."))
        if not value:
            return
        if value in self.DEPARTMENT_NAMES:
            return
        try:
            if Department.objects.filter(pk=value).exists():
                return
        except (ValueError, TypeError, forms.ValidationError):
            pass
        raise forms.ValidationError(_("Select a valid department."))

    def clean(self, value):
        val = super().clean(value)
        if not val:
            return None

        # 1. Lookup by UUID/PK
        try:
            dept = Department.objects.filter(pk=val).first()
            if dept:
                return dept
        except (ValueError, TypeError, forms.ValidationError):
            dept = None

        # 2. Lookup or create by predefined department name
        if val in self.DEPARTMENT_NAMES:
            dept, _ = Department.objects.get_or_create(name=val)
            return dept

        # 3. Lookup by name
        dept = Department.objects.filter(name=val).first()
        if dept:
            return dept

        raise forms.ValidationError(_("Select a valid department."))


class StudentRegistrationForm(BootstrapFormMixin, forms.ModelForm):
    department = DepartmentChoiceField(label=_("Department"))
    password = forms.CharField(
        label=_("Password"),
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
        validators=[validate_password],
    )
    confirm_password = forms.CharField(
        label=_("Confirm Password"),
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
    )

    class Meta:
        model = User
        fields = ["full_name", "email", "student_id", "department", "phone"]
        labels = {
            "full_name": _("Full Name"),
            "email": _("University Email"),
            "student_id": _("Student ID"),
            "phone": _("Phone Number"),
        }
        widgets = {
            "full_name": forms.TextInput(attrs={"placeholder": _("Full Name")}),
            "email": forms.EmailInput(attrs={"placeholder": "student@su.edu.ye"}),
            "student_id": forms.TextInput(attrs={"placeholder": "24160126"}),
            "phone": forms.TextInput(attrs={"placeholder": "77xxxxxxx"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # student_id + department are optional on the model, but required for students
        self.fields["student_id"].required = True
        self.fields["department"].required = True

    def clean_student_id(self):
        student_id = self.cleaned_data.get("student_id", "").strip()
        if not re.match(r"^\d{7,10}$", student_id):
            raise forms.ValidationError(_("Student ID must be 7 to 10 digits (e.g., 24160126)."))
        if User.objects.filter(student_id=student_id).exists():
            raise forms.ValidationError(_("This Student ID is already registered."))
        return student_id

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get("password")
        p2 = cleaned_data.get("confirm_password")
        if p1 and p2 and p1 != p2:
            self.add_error("confirm_password", _("Passwords do not match."))
        return cleaned_data


class LoginForm(BootstrapFormMixin, forms.Form):
    email = forms.EmailField(
        label=_("Email Address"),
        widget=forms.EmailInput(attrs={"placeholder": "user@su.edu.ye", "autofocus": True}),
    )
    password = forms.CharField(
        label=_("Password"),
        widget=forms.PasswordInput(attrs={"placeholder": "••••••••"}),
    )


class StaffInviteForm(BootstrapFormMixin, forms.ModelForm):
    ROLE_CHOICES = [
        (User.Role.SUPERVISOR, _("Supervisor")),
        (User.Role.COMMITTEE, _("Committee Member")),
        (User.Role.COORDINATOR, _("Coordinator")),
        (User.Role.ADMIN, _("Administrator")),
    ]
    role = forms.ChoiceField(choices=ROLE_CHOICES, label=_("Role"))

    class Meta:
        model = User
        fields = [
            "full_name",
            "email",
            "department",
            "role",
            "academic_degree",
            "expertise",
            "max_supervision_load",
        ]
        labels = {
            "full_name": _("Full Name"),
            "email": _("Email Address"),
            "department": _("Department"),
            "academic_degree": _("Academic Degree"),
            "expertise": _("Expertise"),
            "max_supervision_load": _("Max Supervision Load"),
        }


class ProfileUpdateForm(BootstrapFormMixin, forms.ModelForm):
    DEPARTMENT_LABELS = {
        "CS": _("CS — Computer Science"),
        "IS": _("IS — Information Systems"),
        "IT": _("IT — Information Technology"),
        "CYS": _("CYS — Cybersecurity"),
        "AI": _("AI — Artificial Intelligence"),
        "DS": _("DS — Data Science"),
    }

    class Meta:
        model = User
        fields = ["profile_image", "full_name", "phone", "department", "academic_degree", "expertise"]
        labels = {
            "profile_image": _("Profile Photo"),
            "full_name": _("Full Name"),
            "phone": _("Phone Number"),
            "department": _("Department"),
            "academic_degree": _("Academic Degree"),
            "expertise": _("Expertise"),
        }
        widgets = {
            "profile_image": forms.FileInput(attrs={"accept": "image/png,image/jpeg,image/webp"}),
            "full_name": forms.TextInput(attrs={"placeholder": _("Enter your full name")}),
            "phone": forms.TextInput(attrs={"placeholder": _("e.g., 77xxxxxxx")}),
            "expertise": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": _("e.g., Machine Learning, Cloud Computing, Cybersecurity..."),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "department" in self.fields:
            dept_field = self.fields["department"]
            dept_field.empty_label = _("Select Department")
            dept_field.label_from_instance = lambda obj: self.DEPARTMENT_LABELS.get(obj.name, obj.name)
        if self.instance and self.instance.role == User.Role.STUDENT:
            self.fields.pop("academic_degree", None)
            self.fields.pop("expertise", None)

    def clean_profile_image(self):
        image = self.cleaned_data.get("profile_image")
        if image and hasattr(image, "size"):
            if image.size > 2 * 1024 * 1024:
                raise forms.ValidationError(_("Profile photo must be 2 MB or smaller."))
            ext = image.name.rsplit(".", 1)[-1].lower() if "." in image.name else ""
            if ext not in {"jpg", "jpeg", "png", "webp"}:
                raise forms.ValidationError(_("Please upload a JPG, PNG, or WebP image."))
        return image


class AdminUserUpdateForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = [
            "full_name", "role", "status", "department",
            "academic_degree", "max_supervision_load",
        ]