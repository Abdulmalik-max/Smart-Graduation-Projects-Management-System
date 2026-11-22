from django.urls import path
from . import views

app_name = "projects"

urlpatterns = [
    # Team Formation & Member Management
    path("team/", views.team_dashboard_view, name="team_dashboard"),
    path("team/create/", views.create_team_view, name="create_team"),
    path("team/join/", views.join_team_view, name="join_team"),
    path("team/<uuid:team_id>/manage/", views.manage_team_member_view, name="manage_team_member"),

    # Proposal Submission & Resubmission (UC-06, Figure 12)
    path("proposals/submit/", views.submit_proposal_view, name="submit_proposal"),
    path(
        "proposals/<uuid:proposal_id>/resubmit/",
        views.submit_proposal_view,
        name="resubmit_proposal",
    ),

    # Coordinator & Supervisor
    path("proposals/", views.proposal_list_view, name="proposal_list"),
    path("proposals/<uuid:proposal_id>/review/", views.review_proposal_view, name="review_proposal"),

    # AI Plagiarism & AI Supervisor Matching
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
]