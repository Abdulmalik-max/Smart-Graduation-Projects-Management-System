from django.urls import path
from . import analytics_views, dashboard_views, views

app_name = "projects"

urlpatterns = [
    # Team Formation and Member Management
    path("team/", views.team_dashboard_view, name="team_dashboard"),
    path("team/create/", views.create_team_view, name="create_team"),
    path("team/join/", views.join_team_view, name="join_team"),
    path("team/<uuid:team_id>/manage/", views.manage_team_member_view, name="manage_team_member"),

    # Proposal Submission and Resubmission
    path("proposals/submit/", views.submit_proposal_view, name="submit_proposal"),
    path(
        "proposals/<uuid:proposal_id>/resubmit/",
        views.submit_proposal_view,
        name="resubmit_proposal",
    ),

    # Coordinator and Supervisor
    path("proposals/", views.proposal_list_view, name="proposal_list"),
    path("proposals/<uuid:proposal_id>/review/", views.review_proposal_view, name="review_proposal"),

    # Role-Based Projects Workspace
    path("projects/", views.project_list_view, name="project_list"),

    # Milestones and Task Tracking
    path(
        "<uuid:project_id>/milestones/",
        views.milestones_dashboard_view,
        name="milestones_dashboard",
    ),

    # Document Versioning, Threaded Feedback and Template Quality Evaluation
    path(
        "<uuid:project_id>/documents/",
        views.document_workspace_view,
        name="document_workspace",
    ),
    path(
        "documents/version/<uuid:version_id>/quality-report/",
        views.quality_report_detail_view,
        name="quality_report_detail",
    ),

    # AI Plagiarism and AI Supervisor Matching
    path(
        "proposals/<uuid:proposal_id>/plagiarism/",
        views.plagiarism_report_view,
        name="plagiarism_report",
    ),
    path(
        "proposals/<uuid:proposal_id>/match-supervisor/",
        views.supervisor_matching_view,
        name="supervisor_matching",
    ),
    # Rubric-Based Evaluation
    path("<uuid:project_id>/evaluate/", views.evaluate_project_view, name="evaluate_project"),

    # Conflict-Free Defense Scheduling
    path("<uuid:project_id>/schedule-defense/", views.schedule_defense_view, name="schedule_defense"),

    # Operational Dashboard
    path("dashboard/", dashboard_views.operational_dashboard_view, name="operational_dashboard"),
    path(
        "dashboard/actions/approve-proposal/<uuid:proposal_id>/",
        dashboard_views.dashboard_approve_proposal_view,
        name="dashboard_approve_proposal",
    ),
    path(
        "dashboard/actions/assign-advisor/<uuid:project_id>/",
        dashboard_views.dashboard_assign_advisor_view,
        name="dashboard_assign_advisor",
    ),
    path(
        "dashboard/actions/send-reminder/",
        dashboard_views.dashboard_send_reminder_view,
        name="dashboard_send_reminder",
    ),

    # Project Archiving & Coordinator Analytics Dashboard
    path("<uuid:project_id>/archive/", views.archive_project_view, name="archive_project"),
    path("coordinator/analytics/", views.coordinator_analytics_view, name="coordinator_analytics"),
    path("analytics/ai-quality/", analytics_views.ai_quality_analytics_view, name="ai_quality_analytics"),
    path("analytics/ai-models/", analytics_views.ai_model_comparison_view, name="ai_model_comparison"),
    path("analytics/evaluations/", analytics_views.evaluation_analytics_view, name="evaluation_analytics"),
    path("analytics/supervisor/", analytics_views.supervisor_analytics_view, name="supervisor_analytics"),
    path("analytics/my-progress/", analytics_views.student_analytics_view, name="student_analytics"),
    path("coordinator/analytics/export/archive/", views.export_archive_csv_view, name="export_archive_csv"),
    path("coordinator/analytics/export/workload/", views.export_workload_csv_view, name="export_workload_csv"),
    path("coordinator/analytics/export/defenses/", views.export_defense_schedule_csv_view, name="export_defense_schedule_csv"),
    path("coordinator/settings/", views.coordinator_settings_view, name="coordinator_settings"),

    # Notifications
    path(
        "notifications/<uuid:notification_id>/read/",
        views.mark_notification_read_view,
        name="mark_notification_read",
    ),
    path(
        "notifications/read-all/",
        views.mark_all_notifications_read_view,
        name="mark_all_notifications_read",
    ),
    path("jobs/<uuid:job_id>/status/", views.job_status_view, name="job_status"),
]