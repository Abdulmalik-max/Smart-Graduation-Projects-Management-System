from datetime import date, time, timedelta
import uuid

from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from accounts.models import Department, User
from projects.models import (
    BackgroundJob,
    Defense,
    DefenseCommittee,
    Document,
    DocumentQualityReport,
    DocumentVersion,
    Milestone,
    Notification,
    PlagiarismReport,
    Project,
    Proposal,
    SubmissionWindow,
    Team,
    TeamMember,
)


class AllRoutesSmokeTests(TestCase):
    """Verify URL resolution, navbar rendering, and non-500 responses across all app routes."""

    def setUp(self):
        self.factory = RequestFactory()
        self.dept = Department.objects.create(name="CS")
        self.student = User.objects.create_user(
            email="route_stu@su.edu.ye",
            full_name="Route Student",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            department=self.dept,
            student_id="20269001",
        )
        self.supervisor = User.objects.create_user(
            email="route_sup@su.edu.ye",
            full_name="Route Supervisor",
            password="Passw0rd!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.committee = User.objects.create_user(
            email="route_comm@su.edu.ye",
            full_name="Route Committee",
            password="Passw0rd!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.coordinator = User.objects.create_user(
            email="route_coord@su.edu.ye",
            full_name="Route Coordinator",
            password="Passw0rd!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.admin = User.objects.create_user(
            email="route_admin@su.edu.ye",
            full_name="Route Admin",
            password="Passw0rd!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
            is_staff=True,
            is_superuser=True,
        )
        SubmissionWindow.objects.create(
            proposal_deadline=timezone.now() + timedelta(days=15),
            is_active=True,
        )
        self.team = Team.objects.create(name="Route Team", leader=self.student)
        TeamMember.objects.create(
            team=self.team, user=self.student, status=TeamMember.Status.APPROVED
        )
        self.proposal = Proposal.objects.create(
            team=self.team,
            title="Route Test Project",
            abstract="Abstract",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        PlagiarismReport.objects.create(proposal=self.proposal, overall_similarity=12.0)
        self.project = Project.objects.create(
            proposal=self.proposal,
            team=self.team,
            supervisor=self.supervisor,
            status=Project.Status.IN_PROGRESS,
        )
        self.milestone = Milestone.objects.create(
            project=self.project,
            title="M1",
            weight=25.0,
            due_date=date.today() + timedelta(days=5),
        )
        self.doc = Document.objects.create(
            project=self.project, title="Doc 1", created_by=self.student
        )
        self.doc_version = DocumentVersion.objects.create(
            document=self.doc,
            version_number=1,
            file=SimpleUploadedFile("test.docx", b"dummy"),
            uploaded_by=self.student,
        )
        DocumentQualityReport.objects.create(
            document_version=self.doc_version,
            quality_score=85.0,
            is_compliant=True,
        )
        self.defense = Defense.objects.create(
            project=self.project,
            defense_date=date.today() + timedelta(days=4),
            defense_time=time(10, 0),
            room="Hall 1",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=self.defense, member=self.committee)
        self.job = BackgroundJob.objects.create(
            job_type=BackgroundJob.JobType.QUALITY_CHECK,
            target_id=self.doc_version.version_id,
            status=BackgroundJob.Status.COMPLETED,
        )
        self.notification = Notification.objects.create(
            user=self.student, title="N1", message="Hello"
        )

    def _call_view(self, path: str, user):
        match = resolve(path)
        request = self.factory.get(path)
        request.resolver_match = match
        request.user = user
        request.session = self.client.session
        request._messages = FallbackStorage(request)
        return match.func(request, *match.args, **match.kwargs)

    def test_public_and_pwa_routes(self):
        for name in ("landing", "service_worker", "offline", "login", "student_register", "password_reset"):
            url = reverse(name)
            resp = self._call_view(url, self.client.session and type("Anon", (), {"is_authenticated": False, "role": ""})())
            self.assertIn(resp.status_code, (200, 302), f"Public route {name} ({url}) failed")

    def test_all_accounts_and_projects_routes_reverse_and_respond_without_500(self):
        role_routes = [
            # Accounts
            (reverse("profile"), self.student, (200,)),
            (reverse("user_list"), self.admin, (200,)),
            (reverse("staff_invite"), self.admin, (200,)),
            (reverse("user_modify", args=[self.student.user_id]), self.admin, (200, 302)),
            (reverse("audit_log"), self.admin, (200,)),
            # Operational Dashboards
            (reverse("projects:operational_dashboard"), self.student, (200,)),
            (reverse("projects:operational_dashboard"), self.supervisor, (200,)),
            (reverse("projects:operational_dashboard"), self.committee, (200,)),
            (reverse("projects:operational_dashboard"), self.coordinator, (200,)),
            (reverse("projects:operational_dashboard"), self.admin, (200,)),
            # Teams & Proposals
            (reverse("projects:team_dashboard"), self.student, (200,)),
            (reverse("projects:create_team"), self.student, (200, 302)),
            (reverse("projects:join_team"), self.student, (200, 302)),
            (reverse("projects:submit_proposal"), self.student, (200, 302)),
            (reverse("projects:resubmit_proposal", args=[self.proposal.proposal_id]), self.student, (200, 302)),
            (reverse("projects:proposal_list"), self.coordinator, (200,)),
            (reverse("projects:review_proposal", args=[self.proposal.proposal_id]), self.coordinator, (200,)),
            (reverse("projects:plagiarism_report", args=[self.proposal.proposal_id]), self.coordinator, (200,)),
            (reverse("projects:supervisor_matching", args=[self.proposal.proposal_id]), self.coordinator, (200,)),
            # Projects, Milestones, Documents, Evaluation, Defense
            (reverse("projects:project_list"), self.coordinator, (200,)),
            (reverse("projects:milestones_dashboard", args=[self.project.project_id]), self.student, (200,)),
            (reverse("projects:document_workspace", args=[self.project.project_id]), self.student, (200,)),
            (reverse("projects:quality_report_detail", args=[self.doc_version.version_id]), self.student, (200,)),
            (reverse("projects:evaluate_project", args=[self.project.project_id]), self.committee, (200,)),
            (reverse("projects:schedule_defense", args=[self.project.project_id]), self.coordinator, (200,)),
            # Analytics & Settings & Exports
            (reverse("projects:coordinator_analytics"), self.coordinator, (200,)),
            (reverse("projects:ai_quality_analytics"), self.coordinator, (200,)),
            (reverse("projects:ai_model_comparison"), self.admin, (200,)),
            (reverse("projects:evaluation_analytics"), self.committee, (200,)),
            (reverse("projects:supervisor_analytics"), self.supervisor, (200,)),
            (reverse("projects:student_analytics"), self.student, (200,)),
            (reverse("projects:coordinator_settings"), self.coordinator, (200,)),
            (reverse("projects:export_archive_csv"), self.coordinator, (200,)),
            (reverse("projects:export_workload_csv"), self.coordinator, (200,)),
            (reverse("projects:export_defense_schedule_csv"), self.coordinator, (200,)),
            # Background Job Status JSON
            (reverse("projects:job_status", args=[self.job.job_id]), self.student, (200,)),
        ]

        for url, user, expected_codes in role_routes:
            with self.subTest(url=url, role=user.role):
                resp = self._call_view(url, user)
                self.assertIn(
                    resp.status_code,
                    expected_codes,
                    f"Route {url} for {user.role} returned {resp.status_code}",
                )

    def test_navbar_renders_enhanced_elements_for_all_roles(self):
        for user in (self.student, self.supervisor, self.committee, self.coordinator, self.admin):
            with self.subTest(role=user.role):
                resp = self._call_view(reverse("projects:operational_dashboard"), user)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, 'class="navbar-toggler"')
                self.assertContains(resp, "bi-speedometer2")
                self.assertContains(resp, reverse("projects:operational_dashboard"))
                self.assertNotContains(resp, "<buttonclass=")

    def test_role_based_access_across_pages_and_dashboards(self):
        from django.core.exceptions import PermissionDenied

        matrix = [
            (reverse("projects:team_dashboard"), [self.student], [self.supervisor, self.committee, self.coordinator]),
            (reverse("projects:proposal_list"), [self.supervisor, self.coordinator, self.admin], [self.student, self.committee]),
            (reverse("projects:project_list"), [self.supervisor, self.committee, self.coordinator, self.admin], [self.student]),
            (reverse("projects:coordinator_analytics"), [self.coordinator, self.admin], [self.student, self.supervisor, self.committee]),
            (reverse("projects:ai_quality_analytics"), [self.coordinator, self.admin], [self.student, self.supervisor, self.committee]),
            (reverse("projects:ai_model_comparison"), [self.coordinator, self.admin], [self.student, self.supervisor, self.committee]),
            (reverse("projects:evaluation_analytics"), [self.coordinator, self.admin, self.committee], [self.student, self.supervisor]),
            (reverse("projects:supervisor_analytics"), [self.supervisor], [self.student, self.committee, self.coordinator]),
            (reverse("projects:student_analytics"), [self.student], [self.supervisor, self.committee, self.coordinator]),
            (reverse("projects:coordinator_settings"), [self.coordinator, self.admin], [self.student, self.supervisor, self.committee]),
            (reverse("user_list"), [self.admin], [self.student, self.supervisor, self.committee, self.coordinator]),
            (reverse("staff_invite"), [self.admin], [self.student, self.supervisor, self.committee, self.coordinator]),
            (reverse("audit_log"), [self.admin], [self.student, self.supervisor, self.committee, self.coordinator]),
        ]
        for url, allowed_users, denied_users in matrix:
            for user in allowed_users:
                with self.subTest(url=url, allowed=user.role):
                    resp = self._call_view(url, user)
                    self.assertEqual(resp.status_code, 200)
            for user in denied_users:
                with self.subTest(url=url, denied=user.role):
                    with self.assertRaises(PermissionDenied):
                        self._call_view(url, user)
