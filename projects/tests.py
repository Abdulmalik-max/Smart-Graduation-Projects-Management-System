import importlib
from pathlib import Path
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from datetime import date, time
from django.urls import clear_url_caches, reverse

from accounts.models import User
from projects.models import Defense, DefenseCommittee, Project, Proposal, Team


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
