from datetime import date, time, timedelta

from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditLog, Department, User
from projects.dashboard_services import get_operational_dashboard_context
from projects.dashboard_views import operational_dashboard_view
from projects.models import (
    Defense,
    DefenseCommittee,
    Document,
    DocumentVersion,
    Milestone,
    Notification,
    Project,
    Proposal,
    SubmissionWindow,
    Task,
    Team,
    TeamMember,
)


class OperationalDashboardTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.dept = Department.objects.create(name="CS")
        self.student = User.objects.create_user(
            email="student@su.edu.ye",
            full_name="Student One",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            department=self.dept,
            student_id="20260001",
        )
        self.supervisor = User.objects.create_user(
            email="sup@su.edu.ye",
            full_name="Dr. Supervisor",
            password="Passw0rd!",
            role=User.Role.SUPERVISOR,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.committee = User.objects.create_user(
            email="comm@su.edu.ye",
            full_name="Dr. Committee",
            password="Passw0rd!",
            role=User.Role.COMMITTEE,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.coordinator = User.objects.create_user(
            email="coord@su.edu.ye",
            full_name="Dr. Coordinator",
            password="Passw0rd!",
            role=User.Role.COORDINATOR,
            status=User.Status.ACTIVE,
            department=self.dept,
        )
        self.admin = User.objects.create_user(
            email="admin@su.edu.ye",
            full_name="System Admin",
            password="Passw0rd!",
            role=User.Role.ADMIN,
            status=User.Status.ACTIVE,
            is_staff=True,
            is_superuser=True,
        )
        self.window = SubmissionWindow.objects.create(
            proposal_deadline=timezone.now() + timedelta(days=10),
            is_active=True,
        )

    def _render_dashboard_for(self, user):
        request = self.factory.get(reverse("projects:operational_dashboard"))
        request.user = user
        request.session = self.client.session
        request._messages = FallbackStorage(request)
        return operational_dashboard_view(request)

    def test_unauthenticated_user_redirected_to_login(self):
        resp = self.client.get(reverse("projects:operational_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("login"), resp["Location"])

    def test_empty_dashboards_render_200_for_all_roles(self):
        for user in (
            self.student,
            self.supervisor,
            self.committee,
            self.coordinator,
            self.admin,
        ):
            with self.subTest(role=user.role):
                resp = self._render_dashboard_for(user)
                self.assertEqual(resp.status_code, 200)

    def test_student_operational_context_tracks_team_milestones_tasks_and_docs(self):
        team = Team.objects.create(name="Alpha Team", leader=self.student)
        TeamMember.objects.create(team=team, user=self.student, status=TeamMember.Status.APPROVED)
        proposal = Proposal.objects.create(
            team=team,
            title="AI Graduation Assistant",
            abstract="Abstract text",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        project = Project.objects.create(
            proposal=proposal,
            team=team,
            supervisor=self.supervisor,
            status=Project.Status.IN_PROGRESS,
        )
        today = timezone.localdate()
        overdue = Milestone.objects.create(
            project=project,
            title="Chapter 1",
            weight=20.0,
            due_date=today - timedelta(days=2),
            status=Milestone.Status.OVERDUE,
        )
        Task.objects.create(
            milestone=overdue,
            assigned_to=self.student,
            title="Write Introduction",
            status=Task.Status.TODO,
        )
        doc = Document.objects.create(project=project, title="Thesis Draft", created_by=self.student)
        DocumentVersion.objects.create(
            document=doc,
            version_number=1,
            file=SimpleUploadedFile("draft.docx", b"dummy"),
            uploaded_by=self.student,
        )
        Notification.objects.create(
            user=self.student,
            title="Welcome",
            message="Project created",
        )

        ctx = get_operational_dashboard_context(self.student)
        self.assertEqual(ctx["dashboard_role"], User.Role.STUDENT)
        self.assertEqual(ctx["team"], team)
        self.assertEqual(ctx["project"], project)
        self.assertEqual(len(ctx["overdue_milestones"]), 1)
        self.assertEqual(len(ctx["open_tasks"]), 1)
        self.assertEqual(len(ctx["recent_doc_versions"]), 1)
        self.assertEqual(ctx["unread_notifications_count"], 1)

        resp = self._render_dashboard_for(self.student)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "AI Graduation Assistant")

    def test_supervisor_committee_coordinator_and_admin_operational_contexts(self):
        team = Team.objects.create(name="Beta Team", leader=self.student)
        TeamMember.objects.create(team=team, user=self.student, status=TeamMember.Status.APPROVED)
        proposal_pending = Proposal.objects.create(
            team=team,
            title="Pending Proposal",
            abstract="Pending abstract",
            domain="Security",
            status=Proposal.Status.PENDING_REVIEW,
        )
        proposal_approved = Proposal.objects.create(
            team=team,
            title="Approved Project",
            abstract="Approved abstract",
            domain="Data",
            status=Proposal.Status.APPROVED,
        )
        project = Project.objects.create(
            proposal=proposal_approved,
            team=team,
            supervisor=self.supervisor,
            status=Project.Status.IN_PROGRESS,
        )
        doc = Document.objects.create(project=project, title="Report", created_by=self.student)
        DocumentVersion.objects.create(
            document=doc,
            version_number=1,
            file=SimpleUploadedFile("report.docx", b"dummy"),
            uploaded_by=self.student,
        )
        defense = Defense.objects.create(
            project=project,
            defense_date=date.today() + timedelta(days=5),
            defense_time=time(10, 0),
            room="Hall A",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=defense, member=self.committee)
        User.objects.create_user(
            email="pending@su.edu.ye",
            full_name="Pending User",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.PENDING_VERIFICATION,
        )
        AuditLog.objects.create(
            user=self.admin,
            action="TEST_ACTION",
            entity_type="Project",
            entity_id=str(project.project_id),
        )

        sup_ctx = get_operational_dashboard_context(self.supervisor)
        self.assertEqual(sup_ctx["active_projects_count"], 1)
        self.assertEqual(len(sup_ctx["pending_doc_reviews"]), 1)
        self.assertEqual(len(sup_ctx["upcoming_defenses"]), 1)

        comm_ctx = get_operational_dashboard_context(self.committee)
        self.assertEqual(len(comm_ctx["upcoming_defenses"]), 1)
        self.assertEqual(len(comm_ctx["pending_evaluations"]), 1)

        coord_ctx = get_operational_dashboard_context(self.coordinator)
        self.assertEqual(coord_ctx["pending_proposals_count"], 1)
        proposal_items = [i for i in coord_ctx["action_queue"] if i["issue_key"] == "proposal_pending"]
        self.assertEqual(len(proposal_items), 1)
        self.assertEqual(proposal_items[0]["target_id"], str(proposal_pending.proposal_id))
        # Healthy project with supervisor + defense + room + jury + no overdue milestones is NOT in action_queue
        self.assertFalse(
            any(i["project_title"] == "Approved Project" for i in coord_ctx["action_queue"])
        )
        # Upcoming defense within 7 days appears in schedule_agenda with Ready status
        self.assertEqual(len(coord_ctx["schedule_agenda"]), 1)
        self.assertEqual(coord_ctx["schedule_agenda"][0]["kind"], "defense")
        self.assertEqual(coord_ctx["schedule_agenda"][0]["readiness_label"], "Ready")

        admin_ctx = get_operational_dashboard_context(self.admin)
        self.assertEqual(admin_ctx["pending_users_count"], 1)
        self.assertGreaterEqual(len(admin_ctx["recent_audit_logs"]), 1)

    def test_exception_queue_filtering_and_workload_tracker(self):
        today = timezone.localdate()
        student2 = User.objects.create_user(
            email="stu2@su.edu.ye",
            full_name="Unassigned Student",
            password="Passw0rd!",
            role=User.Role.STUDENT,
            status=User.Status.ACTIVE,
            student_id="20260002",
        )
        team = Team.objects.create(name="Late Team", leader=self.student)
        TeamMember.objects.create(team=team, user=self.student, status=TeamMember.Status.APPROVED)
        prop = Proposal.objects.create(
            team=team,
            title="Late Project",
            abstract="Abstract",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        project = Project.objects.create(
            proposal=prop,
            team=team,
            supervisor=None,
            status=Project.Status.IN_PROGRESS,
        )
        Milestone.objects.create(
            project=project,
            title="Overdue 48h",
            weight=25.0,
            due_date=today - timedelta(days=2),
            status=Milestone.Status.OVERDUE,
        )

        ctx_all = get_operational_dashboard_context(self.admin)
        self.assertEqual(ctx_all["unassigned_students_count"], 1)
        self.assertEqual(ctx_all["unassigned_projects_count"], 1)
        self.assertEqual(ctx_all["overdue_deliverables_24_72h_count"], 1)
        self.assertEqual(ctx_all["unscheduled_defenses_count"], 1)
        self.assertIn(self.supervisor.full_name, ctx_all["advisor_workload_chart"]["labels"])

        ctx_overdue = get_operational_dashboard_context(self.admin, issue_filter="overdue")
        self.assertTrue(all(i["issue_key"] == "missed_milestone" for i in ctx_overdue["action_queue"]))
        self.assertEqual(len(ctx_overdue["action_queue"]), 1)
        self.assertEqual(ctx_overdue["action_queue"][0]["days_overdue"], 2)

        ctx_search = get_operational_dashboard_context(self.admin, search_query=student2.full_name)
        self.assertEqual(len(ctx_search["action_queue"]), 1)
        self.assertEqual(ctx_search["action_queue"][0]["issue_key"], "unassigned_student")

    def test_one_click_actions_and_rbac(self):
        team = Team.objects.create(name="Action Team", leader=self.student)
        TeamMember.objects.create(team=team, user=self.student, status=TeamMember.Status.APPROVED)
        proposal = Proposal.objects.create(
            team=team,
            title="One-Click Proposal",
            abstract="Abstract",
            domain="Cloud",
            status=Proposal.Status.PENDING_REVIEW,
        )

        # Student cannot invoke admin/coordinator 1-click actions
        self.client.force_login(self.student)
        resp_forbidden = self.client.post(
            reverse("projects:dashboard_approve_proposal", args=[proposal.proposal_id])
        )
        self.assertEqual(resp_forbidden.status_code, 403)

        # Admin 1-click approve proposal
        self.client.force_login(self.admin)
        resp_approve = self.client.post(
            reverse("projects:dashboard_approve_proposal", args=[proposal.proposal_id])
        )
        self.assertEqual(resp_approve.status_code, 302)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, Proposal.Status.APPROVED)
        project = Project.objects.get(proposal=proposal)

        # Admin 1-click assign advisor
        resp_assign = self.client.post(
            reverse("projects:dashboard_assign_advisor", args=[project.project_id]),
            {"supervisor_id": str(self.supervisor.user_id)},
        )
        self.assertEqual(resp_assign.status_code, 302)
        project.refresh_from_db()
        self.assertEqual(project.supervisor, self.supervisor)

        # Admin 1-click send reminder for milestone
        milestone = Milestone.objects.create(
            project=project,
            title="Reminder Milestone",
            weight=10.0,
            due_date=timezone.localdate() - timedelta(days=1),
            status=Milestone.Status.OVERDUE,
        )
        before_notifs = Notification.objects.count()
        resp_remind = self.client.post(
            reverse("projects:dashboard_send_reminder"),
            {"target_type": "milestone", "target_id": str(milestone.milestone_id)},
        )
        self.assertEqual(resp_remind.status_code, 302)
        self.assertGreater(Notification.objects.count(), before_notifs)

    def test_evaluate_project_view_renders_enhanced_ui_and_saves_scores(self):
        from projects.models import Evaluation
        from projects.views import evaluate_project_view

        team = Team.objects.create(name="Eval Team", leader=self.student)
        TeamMember.objects.create(team=team, user=self.student, status=TeamMember.Status.APPROVED)
        proposal = Proposal.objects.create(
            team=team,
            title="Enhanced Eval Project",
            abstract="Abstract",
            domain="AI",
            status=Proposal.Status.APPROVED,
        )
        project = Project.objects.create(
            proposal=proposal,
            team=team,
            supervisor=self.supervisor,
            status=Project.Status.IN_PROGRESS,
        )
        defense = Defense.objects.create(
            project=project,
            defense_date=date.today() + timedelta(days=3),
            defense_time=time(11, 0),
            room="Hall B",
            scheduled_by=self.coordinator,
        )
        DefenseCommittee.objects.create(defense=defense, member=self.committee)

        req_get = self.factory.get(reverse("projects:evaluate_project", args=[project.project_id]))
        req_get.user = self.committee
        req_get.session = self.client.session
        req_get._messages = FallbackStorage(req_get)
        resp_get = evaluate_project_view(req_get, project.project_id)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, "liveTotalScore")
        self.assertContains(resp_get, "criterion-slider")
        self.assertContains(resp_get, "Enhanced Eval Project")

        self.client.force_login(self.committee)
        resp_post = self.client.post(
            reverse("projects:evaluate_project", args=[project.project_id]),
            {
                "Documentation & Quality": "22.5",
                "System Implementation": "31.0",
                "Presentation & Demo": "18.0",
                "Q&A & Defense": "17.5",
                "comments": "Well executed defense.",
            },
        )
        self.assertEqual(resp_post.status_code, 302)
        ev = Evaluation.objects.get(project=project, evaluator=self.committee)
        self.assertEqual(ev.total_score, 89.0)
        self.assertEqual(ev.comments, "Well executed defense.")
