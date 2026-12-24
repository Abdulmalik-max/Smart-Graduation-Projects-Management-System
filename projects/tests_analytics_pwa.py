import json
from datetime import date, time, timedelta
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import Department, User
from projects.analytics_services import (
    get_ai_model_comparison_metrics,
    get_ai_quality_metrics,
    get_evaluation_defense_metrics,
    get_student_progress_metrics,
    get_supervisor_metrics,
)
from projects.models import (
    Defense,
    DefenseCommittee,
    Document,
    DocumentQualityReport,
    DocumentVersion,
    Evaluation,
    EvaluationRubric,
    Feedback,
    Milestone,
    PlagiarismReport,
    Project,
    Proposal,
    SubmissionWindow,
    Task,
    Team,
    TeamMember,
)


class PWASupportTests(TestCase):
    def test_service_worker_returns_200_with_js_content_type(self):
        resp = self.client.get(reverse("service_worker"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("javascript", resp["Content-Type"])
        body = resp.content.decode("utf-8")
        self.assertIn("CACHE_NAME", body)
        self.assertIn("/offline/", body)

    def test_offline_page_returns_200(self):
        resp = self.client.get(reverse("offline"))
        self.assertEqual(resp.status_code, 200)

    def test_manifest_contains_valid_json_and_required_fields(self):
        manifest_path = Path(settings.BASE_DIR) / "static" / "manifest.webmanifest"
        self.assertTrue(manifest_path.exists())
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key in (
            "name",
            "short_name",
            "start_url",
            "scope",
            "display",
            "theme_color",
            "background_color",
            "icons",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/")
        self.assertEqual(data["scope"], "/")
        self.assertGreaterEqual(len(data["icons"]), 3)

    def test_pwa_icons_exist_with_expected_dimensions(self):
        expected = {
            "pwa-192.png": (192, 192),
            "pwa-512.png": (512, 512),
            "pwa-maskable-512.png": (512, 512),
        }
        for filename, size in expected.items():
            icon_path = Path(settings.BASE_DIR) / "static" / "img" / filename
            self.assertTrue(icon_path.exists(), f"Missing icon: {filename}")
            with Image.open(icon_path) as img:
                self.assertEqual(img.size, size)

    def test_service_worker_does_not_cache_sensitive_or_mutating_requests(self):
        resp = self.client.get(reverse("service_worker"))
        body = resp.content.decode("utf-8")
        self.assertIn('request.method !== "GET"', body)
        for prefix in ("/admin/", "/accounts/", "/analytics/", "/proposals/", "/projects/", "/team/"):
            self.assertIn(prefix, body)
        # HTML navigation must be network-first without caching responses
        self.assertIn('fetch(request).catch(() => caches.match(OFFLINE_URL))', body)
        # Only /static/ responses are placed in cache
        self.assertIn('url.pathname.startsWith("/static/")', body)


class AnalyticsEmptyDatasetTests(TestCase):
    def setUp(self):
        self.coordinator = User.objects.create_user(
            email="coord_empty@su.edu.ye",
            full_name="Coord Empty",
            password="Password123!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
        )
        self.supervisor = User.objects.create_user(
            email="sup_empty@su.edu.ye",
            full_name="Sup Empty",
            password="Password123!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
        )
        self.committee = User.objects.create_user(
            email="comm_empty@su.edu.ye",
            full_name="Comm Empty",
            password="Password123!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
        )
        self.student = User.objects.create_user(
            email="stud_empty@su.edu.ye",
            full_name="Stud Empty",
            password="Password123!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )

    def test_empty_service_metrics_do_not_error(self):
        ai = get_ai_quality_metrics()
        self.assertEqual(ai["total_plagiarism_reports"], 0)
        self.assertEqual(ai["flagged_pct"], 0.0)
        self.assertEqual(ai["avg_quality_score"], 0.0)

        ev = get_evaluation_defense_metrics(self.coordinator)
        self.assertEqual(ev["total_evaluations"], 0)
        self.assertEqual(ev["total_defenses"], 0)
        self.assertEqual(ev["defense_completion_rate"], 0.0)

        sup = get_supervisor_metrics(self.supervisor)
        self.assertEqual(sup["total_projects"], 0)
        self.assertEqual(sup["overall_milestone_rate"], 0.0)

        stu = get_student_progress_metrics(self.student)
        self.assertFalse(stu["has_project"])
        self.assertEqual(stu["milestone_completion_pct"], 0.0)

    def test_empty_analytics_pages_render_200_for_authorized_roles(self):
        cases = [
            (self.coordinator, "projects:ai_quality_analytics"),
            (self.coordinator, "projects:evaluation_analytics"),
            (self.committee, "projects:evaluation_analytics"),
            (self.supervisor, "projects:supervisor_analytics"),
            (self.student, "projects:student_analytics"),
        ]
        for user, url_name in cases:
            self.client.force_login(user)
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Failed for {user.role} -> {url_name}")


class AnalyticsAccessAndMetricsTests(TestCase):
    def setUp(self):
        self.dept_cs = Department.objects.create(name="CS")
        self.dept_it = Department.objects.create(name="IT")

        self.admin = User.objects.create_user(
            email="admin_a@su.edu.ye",
            full_name="Admin User",
            password="Password123!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
        )
        self.coordinator = User.objects.create_user(
            email="coord_a@su.edu.ye",
            full_name="Coordinator User",
            password="Password123!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
        )
        self.sup_a = User.objects.create_user(
            email="sup_a@su.edu.ye",
            full_name="Supervisor A",
            password="Password123!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
            max_supervision_load=4,
        )
        self.sup_b = User.objects.create_user(
            email="sup_b@su.edu.ye",
            full_name="Supervisor B",
            password="Password123!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
            max_supervision_load=5,
        )
        self.comm_a = User.objects.create_user(
            email="comm_a@su.edu.ye",
            full_name="Committee A",
            password="Password123!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
        )
        self.comm_b = User.objects.create_user(
            email="comm_b@su.edu.ye",
            full_name="Committee B",
            password="Password123!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
        )
        self.student_a = User.objects.create_user(
            email="stud_a@su.edu.ye",
            full_name="Student A",
            password="Password123!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            department=self.dept_cs,
            student_id="20260001",
        )
        self.student_b = User.objects.create_user(
            email="stud_b@su.edu.ye",
            full_name="Student B",
            password="Password123!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            department=self.dept_it,
            student_id="20260002",
        )

        # Teams & Proposals & Projects
        self.team_a = Team.objects.create(name="Team Alpha", leader=self.student_a)
        TeamMember.objects.create(team=self.team_a, user=self.student_a, status=TeamMember.Status.APPROVED)
        self.prop_a = Proposal.objects.create(
            team=self.team_a,
            title="Alpha AI System",
            abstract="AI graduation project",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        self.proj_a = Project.objects.create(
            proposal=self.prop_a,
            team=self.team_a,
            supervisor=self.sup_a,
            status=Project.Status.IN_PROGRESS,
        )

        self.team_b = Team.objects.create(name="Team Beta", leader=self.student_b)
        TeamMember.objects.create(team=self.team_b, user=self.student_b, status=TeamMember.Status.APPROVED)
        self.prop_b = Proposal.objects.create(
            team=self.team_b,
            title="Beta Security Platform",
            abstract="Cybersecurity graduation project",
            domain="CYS",
            status=Proposal.Status.APPROVED,
        )
        self.proj_b = Project.objects.create(
            proposal=self.prop_b,
            team=self.team_b,
            supervisor=self.sup_b,
            status=Project.Status.IN_PROGRESS,
        )

        # Plagiarism reports
        PlagiarismReport.objects.create(
            proposal=self.prop_a,
            overall_similarity=10.0,
            is_flagged=False,
        )
        PlagiarismReport.objects.create(
            proposal=self.prop_b,
            overall_similarity=42.5,
            is_flagged=True,
        )

        # Documents, Versions, Feedback, Quality Reports
        doc_a = Document.objects.create(project=self.proj_a, title="Thesis Ch1", created_by=self.student_a)
        ver_a1 = DocumentVersion.objects.create(
            document=doc_a,
            version_number=1,
            file=SimpleUploadedFile("ch1_v1.docx", b"dummy"),
            uploaded_by=self.student_a,
        )
        ver_a2 = DocumentVersion.objects.create(
            document=doc_a,
            version_number=2,
            file=SimpleUploadedFile("ch1_v2.docx", b"dummy"),
            uploaded_by=self.student_a,
        )
        Feedback.objects.create(document_version=ver_a1, user=self.sup_a, comment="Good start")
        # ver_a2 has no feedback yet from sup_a

        DocumentQualityReport.objects.create(
            document_version=ver_a1,
            quality_score=65.0,
            is_compliant=False,
            section_checks=[{"section": "Dedication", "present": False}],
            formatting_checks=[{"criterion": "Numbered Figure Captions", "passed": False}],
        )
        DocumentQualityReport.objects.create(
            document_version=ver_a2,
            quality_score=85.0,
            is_compliant=True,
            section_checks=[{"section": "Dedication", "present": True}],
            formatting_checks=[{"criterion": "Numbered Figure Captions", "passed": True}],
        )

        # Milestones & Tasks for proj_a
        today = timezone.now().date()
        m1 = Milestone.objects.create(
            project=self.proj_a,
            title="Literature Review",
            weight=30.0,
            due_date=today - timedelta(days=2),
            status=Milestone.Status.COMPLETED,
        )
        m2 = Milestone.objects.create(
            project=self.proj_a,
            title="Implementation",
            weight=70.0,
            due_date=today + timedelta(days=10),
            status=Milestone.Status.IN_PROGRESS,
        )
        Task.objects.create(milestone=m1, title="Read papers", status=Task.Status.DONE)
        Task.objects.create(milestone=m2, title="Build API", status=Task.Status.IN_PROGRESS)
        Task.objects.create(milestone=m2, title="Write tests", status=Task.Status.TODO)

        # Milestone for proj_b (unrelated to sup_a / student_a)
        Milestone.objects.create(
            project=self.proj_b,
            title="Beta Milestone",
            weight=100.0,
            due_date=today + timedelta(days=5),
            status=Milestone.Status.PENDING,
        )

        # Rubric, Evaluations, Defenses
        EvaluationRubric.objects.create(
            title="Default Rubric",
            criteria=[
                {"name": "Documentation", "max_score": 30},
                {"name": "Implementation", "max_score": 70},
            ],
            is_active=True,
        )
        Evaluation.objects.create(
            project=self.proj_a,
            evaluator=self.comm_a,
            scores={"Documentation": 27, "Implementation": 65},
            total_score=92.0,
        )
        Evaluation.objects.create(
            project=self.proj_b,
            evaluator=self.comm_b,
            scores={"Documentation": 21, "Implementation": 52},
            total_score=73.0,
        )

        def_a = Defense.objects.create(
            project=self.proj_a,
            defense_date=date.today() + timedelta(days=3),
            defense_time=time(10, 0),
            room="Lab 1",
            status="COMPLETED",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=def_a, member=self.comm_a)

        def_b = Defense.objects.create(
            project=self.proj_b,
            defense_date=date.today() + timedelta(days=4),
            defense_time=time(11, 0),
            room="Lab 2",
            status="SCHEDULED",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=def_b, member=self.comm_b)

    def test_unauthenticated_users_redirected_to_login(self):
        for url_name in (
            "projects:ai_quality_analytics",
            "projects:evaluation_analytics",
            "projects:supervisor_analytics",
            "projects:student_analytics",
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse("login"), resp["Location"])

    def test_role_based_access_control(self):
        matrix = [
            ("projects:ai_quality_analytics", [self.coordinator, self.admin], [self.student_a, self.sup_a, self.comm_a]),
            ("projects:evaluation_analytics", [self.coordinator, self.admin, self.comm_a], [self.student_a, self.sup_a]),
            ("projects:supervisor_analytics", [self.sup_a], [self.student_a, self.comm_a, self.coordinator]),
            ("projects:student_analytics", [self.student_a], [self.sup_a, self.comm_a, self.coordinator]),
        ]
        for url_name, allowed, denied in matrix:
            url = reverse(url_name)
            for user in allowed:
                self.client.force_login(user)
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200, f"{user.role} should access {url_name}")
            for user in denied:
                self.client.force_login(user)
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 403, f"{user.role} should get 403 on {url_name}")

    def test_ai_quality_metrics_accuracy(self):
        metrics = get_ai_quality_metrics()
        self.assertEqual(metrics["total_plagiarism_reports"], 2)
        self.assertEqual(metrics["flagged_count"], 1)
        self.assertEqual(metrics["flagged_pct"], 50.0)
        self.assertEqual(metrics["similarity_chart"]["counts"], [1, 0, 1])
        self.assertEqual(metrics["total_quality_reports"], 2)
        self.assertEqual(metrics["compliant_count"], 1)
        self.assertEqual(metrics["compliance_rate"], 50.0)
        self.assertEqual(metrics["avg_quality_score"], 75.0)
        issue_names = {i["name"] for i in metrics["recurring_issues"]}
        self.assertIn("Dedication", issue_names)
        self.assertIn("Numbered Figure Captions", issue_names)

    def test_evaluation_defense_metrics_and_committee_scoping(self):
        coord_metrics = get_evaluation_defense_metrics(self.coordinator)
        self.assertEqual(coord_metrics["total_evaluations"], 2)
        self.assertEqual(coord_metrics["avg_total_score"], 82.5)
        self.assertEqual(coord_metrics["total_defenses"], 2)
        self.assertEqual(coord_metrics["completed_defenses"], 1)
        self.assertEqual(coord_metrics["scheduled_defenses"], 1)
        self.assertEqual(coord_metrics["defense_completion_rate"], 50.0)

        comm_a_metrics = get_evaluation_defense_metrics(self.comm_a)
        self.assertTrue(comm_a_metrics["is_committee_scoped"])
        self.assertEqual(comm_a_metrics["total_evaluations"], 1)
        self.assertEqual(comm_a_metrics["avg_total_score"], 92.0)
        self.assertEqual(comm_a_metrics["total_defenses"], 1)
        self.assertEqual(comm_a_metrics["completed_defenses"], 1)

    def test_supervisor_metrics_scoping_and_accuracy(self):
        sup_metrics = get_supervisor_metrics(self.sup_a)
        self.assertEqual(sup_metrics["total_projects"], 1)
        self.assertEqual(sup_metrics["active_projects_count"], 1)
        self.assertEqual(sup_metrics["max_capacity"], 4)
        self.assertEqual(sup_metrics["overall_milestone_rate"], 50.0)
        self.assertEqual(sup_metrics["pending_feedback_count"], 1)
        project_ids = [r["project"].project_id for r in sup_metrics["project_progress"]]
        self.assertIn(self.proj_a.project_id, project_ids)
        self.assertNotIn(self.proj_b.project_id, project_ids)

    def test_student_metrics_scoping_and_accuracy(self):
        stu_metrics = get_student_progress_metrics(self.student_a)
        self.assertTrue(stu_metrics["has_project"])
        self.assertEqual(stu_metrics["project"].project_id, self.proj_a.project_id)
        self.assertNotEqual(stu_metrics["project"].project_id, self.proj_b.project_id)
        self.assertEqual(stu_metrics["total_milestones"], 2)
        self.assertEqual(stu_metrics["completed_milestones"], 1)
        self.assertEqual(stu_metrics["remaining_milestones"], 1)
        self.assertEqual(stu_metrics["milestone_completion_pct"], 50.0)
        self.assertEqual(stu_metrics["task_counts"], {"TODO": 1, "IN_PROGRESS": 1, "DONE": 1})
        self.assertEqual(stu_metrics["quality_chart"]["scores"], [65.0, 85.0])


class AIModelComparisonTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin_ai@su.edu.ye",
            full_name="Admin AI",
            password="Password123!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
        )
        self.coordinator = User.objects.create_user(
            email="coord_ai@su.edu.ye",
            full_name="Coord AI",
            password="Password123!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
        )
        self.student = User.objects.create_user(
            email="stud_ai@su.edu.ye",
            full_name="Student AI",
            password="Password123!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
        )
        self.window = SubmissionWindow.objects.create(
            proposal_deadline=timezone.now() + timedelta(days=14),
            is_active=True,
        )

    def test_comparison_metrics_returns_all_three_models(self):
        metrics = get_ai_model_comparison_metrics()
        self.assertEqual(metrics["active_model"], SubmissionWindow.AIModelChoice.MINILM_TFIDF)
        self.assertEqual(len(metrics["model_profiles"]), 3)
        keys = {m["key"] for m in metrics["model_profiles"]}
        self.assertEqual(
            keys,
            {
                SubmissionWindow.AIModelChoice.MINILM_TFIDF,
                SubmissionWindow.AIModelChoice.MINILM_BM25,
                SubmissionWindow.AIModelChoice.MINILM_BGE_RERANKER,
            },
        )

    def test_admin_can_select_active_ai_model_and_non_admin_cannot(self):
        url = reverse("projects:ai_model_comparison")

        # Student cannot access GET or POST
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.post(url, {"active_ai_model": SubmissionWindow.AIModelChoice.MINILM_BM25}).status_code,
            403,
        )

        # Coordinator cannot POST to change model
        self.client.force_login(self.coordinator)
        self.assertEqual(
            self.client.post(url, {"active_ai_model": SubmissionWindow.AIModelChoice.MINILM_BM25}).status_code,
            403,
        )

        # Admin can POST to select model
        self.client.force_login(self.admin)
        resp = self.client.post(
            url,
            {"active_ai_model": SubmissionWindow.AIModelChoice.MINILM_BGE_RERANKER},
        )
        self.assertEqual(resp.status_code, 302)
        self.window.refresh_from_db()
        self.assertEqual(
            self.window.active_ai_model,
            SubmissionWindow.AIModelChoice.MINILM_BGE_RERANKER,
        )
        self.assertEqual(
            SubmissionWindow.get_active_ai_model(),
            SubmissionWindow.AIModelChoice.MINILM_BGE_RERANKER,
        )
