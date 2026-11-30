import importlib
from pathlib import Path
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from datetime import date, time, timedelta
from django.urls import clear_url_caches, reverse
from django.utils import timezone

from accounts.models import Department, User
from projects.models import Defense, DefenseCommittee, Project, Proposal, SubmissionWindow, Team


class MediaServingTests(TestCase):
    def test_uploaded_media_is_served_in_debug_mode(self):
        import mashrooi.urls as root_urls

        with override_settings(DEBUG=True):
            importlib.reload(root_urls)
            clear_url_caches()
            saved_name = default_storage.save(
                "proposals/_test_verify.docx",
                SimpleUploadedFile("_test_verify.docx", b"PK\x03\x04dummy-docx"),
            )
            try:
                url = default_storage.url(saved_name)
                self.assertTrue(url.startswith(settings.MEDIA_URL))
                self.assertTrue((Path(settings.MEDIA_ROOT) / saved_name).exists())
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(b"".join(resp.streaming_content), b"PK\x03\x04dummy-docx")
            finally:
                default_storage.delete(saved_name)
        importlib.reload(root_urls)
        clear_url_caches()


class RoleBasedPageVisibilityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@su.edu.ye",
            full_name="Admin User",
            password="Passw0rd!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
            is_staff=True,
            is_superuser=True,
        )
        self.coordinator = User.objects.create_user(
            email="coord@su.edu.ye",
            full_name="Coordinator User",
            password="Passw0rd!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
        )
        self.supervisor = User.objects.create_user(
            email="sup@su.edu.ye",
            full_name="Supervisor One",
            password="Passw0rd!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
        )
        self.other_supervisor = User.objects.create_user(
            email="sup2@su.edu.ye",
            full_name="Supervisor Two",
            password="Passw0rd!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
        )
        self.committee = User.objects.create_user(
            email="comm@su.edu.ye",
            full_name="Committee Member",
            password="Passw0rd!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
        )
        self.student = User.objects.create_user(
            email="stu@su.edu.ye",
            full_name="Student Leader",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="24160001",
        )
        self.other_student = User.objects.create_user(
            email="stu2@su.edu.ye",
            full_name="Other Student",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="24160002",
        )

        self.team = Team.objects.create(name="Alpha Team", leader=self.student)
        self.team.add_member(self.student)
        self.proposal = Proposal.objects.create(
            team=self.team,
            title="Smart Campus Portal",
            abstract="Campus management system.",
            domain="Web & Mobile Cloud Applications",
            status=Proposal.Status.APPROVED,
        )
        self.project = Project.objects.create(
            proposal=self.proposal,
            team=self.team,
            supervisor=self.supervisor,
            status=Project.Status.IN_PROGRESS,
        )

        self.other_team = Team.objects.create(name="Beta Team", leader=self.other_student)
        self.other_team.add_member(self.other_student)
        self.other_proposal = Proposal.objects.create(
            team=self.other_team,
            title="Unrelated Security Project",
            abstract="Network defense.",
            domain="Cybersecurity & Networks",
            status=Proposal.Status.APPROVED,
        )
        self.other_project = Project.objects.create(
            proposal=self.other_proposal,
            team=self.other_team,
            supervisor=self.other_supervisor,
            status=Project.Status.APPROVED,
        )

        self.defense = Defense.objects.create(
            project=self.project,
            defense_date=date(2027, 1, 20),
            defense_time=time(9, 0),
            room="Lab 3 - CS Faculty",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=self.defense, member=self.committee)

    def test_student_sees_milestones_and_documents_in_nav_and_team_dashboard(self):
        self.client.force_login(self.student)
        milestones_url = reverse("projects:milestones_dashboard", args=[self.project.project_id])
        docs_url = reverse("projects:document_workspace", args=[self.project.project_id])

        resp = self.client.get(reverse("projects:team_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, milestones_url)
        self.assertContains(resp, docs_url)
        self.assertNotContains(resp, reverse("projects:project_list"))

        self.assertEqual(self.client.get(milestones_url).status_code, 200)
        self.assertEqual(self.client.get(docs_url).status_code, 200)
        self.assertEqual(self.client.get(reverse("projects:project_list")).status_code, 403)

    def test_supervisor_sees_assigned_projects_and_not_coordinator_only_actions(self):
        self.client.force_login(self.supervisor)
        project_list_resp = self.client.get(reverse("projects:project_list"))
        self.assertEqual(project_list_resp.status_code, 200)
        self.assertContains(project_list_resp, "Smart Campus Portal")
        self.assertNotContains(project_list_resp, "Unrelated Security Project")
        self.assertContains(
            project_list_resp,
            reverse("projects:milestones_dashboard", args=[self.project.project_id]),
        )
        self.assertContains(
            project_list_resp,
            reverse("projects:document_workspace", args=[self.project.project_id]),
        )
        self.assertContains(
            project_list_resp,
            reverse("projects:evaluate_project", args=[self.project.project_id]),
        )
        self.assertNotContains(
            project_list_resp,
            reverse("projects:schedule_defense", args=[self.project.project_id]),
        )

        proposal_list_resp = self.client.get(reverse("projects:proposal_list"))
        self.assertEqual(proposal_list_resp.status_code, 200)
        self.assertNotContains(
            proposal_list_resp,
            reverse("projects:supervisor_matching", args=[self.proposal.proposal_id]),
        )

    def test_committee_member_sees_assigned_projects_and_can_evaluate(self):
        self.client.force_login(self.committee)
        profile_resp = self.client.get(reverse("profile"))
        self.assertContains(profile_resp, reverse("projects:project_list"))

        project_list_resp = self.client.get(reverse("projects:project_list"))
        self.assertEqual(project_list_resp.status_code, 200)
        self.assertContains(project_list_resp, "Smart Campus Portal")
        self.assertNotContains(project_list_resp, "Unrelated Security Project")

        eval_url = reverse("projects:evaluate_project", args=[self.project.project_id])
        milestones_url = reverse("projects:milestones_dashboard", args=[self.project.project_id])
        docs_url = reverse("projects:document_workspace", args=[self.project.project_id])

        self.assertEqual(self.client.get(milestones_url).status_code, 200)
        self.assertEqual(self.client.get(docs_url).status_code, 200)
        self.assertEqual(self.client.get(eval_url).status_code, 200)

        post_resp = self.client.post(
            eval_url,
            {
                "Documentation & Quality": 20,
                "System Implementation": 30,
                "Presentation & Demo": 18,
                "Q&A & Defense": 18,
                "comments": "Strong work.",
            },
        )
        self.assertRedirects(post_resp, milestones_url)

    def test_coordinator_sees_all_projects_and_can_open_schedule_defense(self):
        self.client.force_login(self.coordinator)
        project_list_resp = self.client.get(reverse("projects:project_list"))
        self.assertEqual(project_list_resp.status_code, 200)
        self.assertContains(project_list_resp, "Smart Campus Portal")
        self.assertContains(project_list_resp, "Unrelated Security Project")
        self.assertContains(
            project_list_resp,
            reverse("projects:schedule_defense", args=[self.other_project.project_id]),
        )
        self.assertContains(
            project_list_resp,
            reverse("projects:archive_project", args=[self.other_project.project_id]),
        )

        # Regression test: schedule_defense on a project without a defense must not fail with NameError
        sched_resp = self.client.get(
            reverse("projects:schedule_defense", args=[self.other_project.project_id])
        )
        self.assertEqual(sched_resp.status_code, 200)

    def test_admin_sees_all_workspace_and_admin_navigation(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("projects:project_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("projects:proposal_list"))
        self.assertContains(resp, reverse("projects:coordinator_analytics"))
        self.assertContains(resp, reverse("user_list"))
        self.assertContains(resp, reverse("staff_invite"))
        self.assertContains(resp, reverse("audit_log"))


class LocalizationAndLayoutTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="i18n_admin@su.edu.ye",
            full_name="I18N Admin",
            password="Passw0rd!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
            is_staff=True,
            is_superuser=True,
        )

    def test_english_home_uses_ltr_and_no_duplicate_department_names(self):
        resp = self.client.get(reverse("landing"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('lang="en"', html)
        self.assertIn('dir="ltr"', html)
        self.assertIn("bootstrap.min.css", html)
        self.assertNotIn("bootstrap.rtl.min.css", html)
        self.assertIn("logo-light.png", html)
        self.assertIn("logo-dark.png", html)
        self.assertEqual(html.count("Information Systems"), 1)  # footer chip only, no duplicates

    def test_arabic_switch_uses_rtl_and_compiled_translations(self):
        self.client.force_login(self.admin)
        switch_resp = self.client.post(
            reverse("set_language"),
            {"language": "ar", "next": reverse("projects:project_list")},
        )
        self.assertRedirects(switch_resp, reverse("projects:project_list"))

        resp = self.client.get(reverse("projects:project_list"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('lang="ar"', html)
        self.assertIn('dir="rtl"', html)
        self.assertIn("bootstrap.rtl.min.css", html)
        self.assertIn("المشاريع", html)
        self.assertIn("الإدارة", html)
        self.assertIn("روابط البوابة", html)

        landing_ar = self.client.get(reverse("landing")).content.decode()
        self.assertIn("الأرشيف الرقمي العام", landing_ar)


class LandingPageTests(TestCase):
    def test_empty_db_renders_gracefully_with_zero_counts(self):
        resp = self.client.get(reverse("landing"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["active_projects_count"], 0)
        self.assertEqual(resp.context["archived_projects_count"], 0)
        self.assertEqual(resp.context["supervisors_count"], 0)
        self.assertEqual(resp.context["departments_count"], 0)
        self.assertContains(resp, "Proposal Submissions Closed")
        self.assertContains(resp, "Student Registration")
        self.assertContains(resp, "No graduation projects have been archived yet.")

    def test_live_metrics_submission_window_archive_search_and_auth_cta(self):
        Department.objects.create(name="CS")
        Department.objects.create(name="AI")
        sup = User.objects.create_user(
            email="land_sup@su.edu.ye",
            full_name="Dr. Tariq",
            password="Passw0rd!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
        )
        stu1 = User.objects.create_user(
            email="land_s1@su.edu.ye",
            full_name="Student A",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="24161001",
        )
        stu2 = User.objects.create_user(
            email="land_s2@su.edu.ye",
            full_name="Student B",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="24161002",
        )
        SubmissionWindow.objects.create(
            academic_year="2026-2027",
            proposal_deadline=timezone.now() + timedelta(days=10),
            is_active=True,
        )

        t1 = Team.objects.create(name="Active Innovators", leader=stu1)
        p1 = Proposal.objects.create(
            team=t1, title="Active Smart Grid", abstract="...", domain="AI", status=Proposal.Status.APPROVED
        )
        Project.objects.create(proposal=p1, team=t1, supervisor=sup, status=Project.Status.IN_PROGRESS)

        t2 = Team.objects.create(name="Archive Pioneers", leader=stu2)
        p2 = Proposal.objects.create(
            team=t2, title="Archived Medical Vision", abstract="...", domain="Computer Vision", status=Proposal.Status.APPROVED
        )
        Project.objects.create(
            proposal=p2, team=t2, supervisor=sup, status=Project.Status.ARCHIVED, ended_at=timezone.now()
        )

        # Guest view
        resp = self.client.get(reverse("landing"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["active_projects_count"], 1)
        self.assertEqual(resp.context["archived_projects_count"], 1)
        self.assertEqual(resp.context["supervisors_count"], 1)
        self.assertEqual(resp.context["departments_count"], 2)
        self.assertTrue(resp.context["submission_is_open"])
        self.assertContains(resp, "Proposal Submissions Open")
        self.assertContains(resp, "Archived Medical Vision")
        self.assertNotContains(resp, "Active Smart Grid")

        # Archive search filter
        search_resp = self.client.get(reverse("landing"), {"q": "Medical"}, HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(search_resp, "Archived Medical Vision")
        empty_search = self.client.get(reverse("landing"), {"q": "NonExistentXYZ"}, HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(empty_search, "No archived graduation projects matched your search query.")

        # Authenticated CTA switches to Go to My Dashboard
        self.client.force_login(sup)
        auth_resp = self.client.get(reverse("landing"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(auth_resp, "Go to My Dashboard")
        self.assertContains(auth_resp, reverse("projects:project_list"))
        self.assertEqual(auth_resp.content.decode().count("btn-beam"), 1)

    def test_beam_buttons_and_typing_headline_across_core_pages(self):
        coord = User.objects.create_user(
            email="beam_coord@su.edu.ye",
            full_name="Beam Coordinator",
            password="Passw0rd!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
        )
        stu = User.objects.create_user(
            email="beam_stu@su.edu.ye",
            full_name="Beam Student",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="24162001",
        )
        team = Team.objects.create(name="Beam Team", leader=stu)
        prop = Proposal.objects.create(
            team=team, title="Beam Proposal", abstract="AI proposal abstract.", domain="AI"
        )

        login_html = self.client.get(reverse("login")).content.decode()
        self.assertIn("btn btn-beam btn-beam-rect w-100", login_html)

        reg_html = self.client.get(reverse("student_register")).content.decode()
        self.assertIn("btn btn-beam btn-beam-rect w-100", reg_html)

        self.client.force_login(coord)

        match_html = self.client.get(
            reverse("projects:supervisor_matching", args=[prop.proposal_id])
        ).content.decode()
        self.assertIn("btn btn-beam btn-beam-rect btn-beam-sm", match_html)

        plag_html = self.client.get(
            reverse("projects:plagiarism_report", args=[prop.proposal_id])
        ).content.decode()
        self.assertEqual(plag_html.count("btn btn-beam btn-beam-rect btn-beam-sm"), 2)

    def test_tubes_background_and_typing_headline_on_landing(self):
        landing_html = self.client.get(reverse("landing")).content.decode()
        self.assertIn('id="heroTubesCanvas"', landing_html)
        self.assertIn("ms-hero-scrim", landing_html)
        self.assertIn("ms-hero-foreground", landing_html)
        self.assertIn("tubes-bg.js", landing_html)
        self.assertIn("data-typing-headline", landing_html)
        self.assertIn("data-typing-target", landing_html)
        self.assertIn("ms-typing-placeholder", landing_html)
        self.assertIn("headline-typing.js", landing_html)

        login_html = self.client.get(reverse("login")).content.decode()
        self.assertNotIn("heroTubesCanvas", login_html)
        self.assertNotIn("tubes-bg.js", login_html)
        self.assertNotIn("headline-typing.js", login_html)
