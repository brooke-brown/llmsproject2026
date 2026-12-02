from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("student/", views.student_home, name="student_home"),
    # The side menu's links, for when JavaScript is off.
    path("menu/", views.menu, name="menu"),
    # Keyed on what a recomputed flag keeps, not Flag.pk, which changes on every run.
    path(
        "teams/<int:team_id>/flags/<slug:rule>/<int:sprint_id>/dispute/",
        views.flag_dispute,
        name="flag_dispute",
    ),
    path("courses/new/", views.course_create, name="course_create"),
    path("courses/<int:course_id>/", views.course_overview, name="course_overview"),
    path("courses/<int:course_id>/rename/", views.course_rename, name="course_rename"),
    path("courses/<int:course_id>/delete/", views.course_delete, name="course_delete"),
    path(
        "courses/<int:course_id>/generating/",
        views.course_generating_status,
        name="course_generating_status",
    ),
    path("teams/<int:team_id>/", views.team, name="team"),
    path(
        "teams/<int:team_id>/generate/",
        views.generate_team_summaries,
        name="generate_team_summaries",
    ),
    path(
        "teams/<int:team_id>/retry/",
        views.retry_failed_summaries,
        name="retry_failed_summaries",
    ),
    path("summaries/<int:summary_id>/", views.summary, name="summary"),
    path("disputes/<int:dispute_id>/decide/", views.dispute_decide, name="dispute_decide"),
    path(
        "courses/<int:course_id>/github-token/",
        views.course_github_token,
        name="course_github_token",
    ),
    path(
        "courses/<int:course_id>/github-token/set/",
        views.course_github_token_set,
        name="course_github_token_set",
    ),
    path(
        "courses/<int:course_id>/github-token/remove/",
        views.course_github_token_remove,
        name="course_github_token_remove",
    ),
    path("courses/<int:course_id>/people/", views.course_people, name="course_people"),
    path("courses/<int:course_id>/people/add/", views.course_people_add, name="course_people_add"),
    path("enrollments/<int:enrollment_id>/role/", views.enrollment_role, name="enrollment_role"),
    path(
        "enrollments/<int:enrollment_id>/remove/",
        views.enrollment_remove,
        name="enrollment_remove",
    ),
    path("courses/<int:course_id>/projects/new/", views.project_create, name="project_create"),
    path("projects/<int:project_id>/setup/", views.project_setup, name="project_setup"),
    path("projects/<int:project_id>/delete/", views.project_delete, name="project_delete"),
    path("projects/<int:project_id>/rename/", views.project_rename, name="project_rename"),
    path("requirements/<int:requirement_id>/edit/", views.requirement_edit, name="requirement_edit"),
    path(
        "requirements/<int:requirement_id>/delete/",
        views.requirement_delete,
        name="requirement_delete",
    ),
    path("projects/<int:project_id>/teams/new/", views.team_create, name="team_create"),
    path("projects/<int:project_id>/teams/import/", views.team_import, name="team_import"),
    path(
        "projects/<int:project_id>/teams/import/template.csv",
        views.team_import_template,
        name="team_import_template",
    ),
    path(
        "projects/<int:project_id>/teams/import/confirm/",
        views.team_import_confirm,
        name="team_import_confirm",
    ),
    path("projects/<int:project_id>/sprints/new/", views.sprint_create, name="sprint_create"),
    path("sprints/<int:sprint_id>/", views.sprint, name="sprint"),
    path("sprints/<int:sprint_id>/edit/", views.sprint_edit, name="sprint_edit"),
    path("sprints/<int:sprint_id>/delete/", views.sprint_delete, name="sprint_delete"),
    path(
        "sprints/<int:sprint_id>/requirements/import/",
        views.sprint_requirements_import,
        name="sprint_requirements_import",
    ),
    path(
        "sprints/<int:sprint_id>/requirements/add/",
        views.sprint_requirement_add,
        name="sprint_requirement_add",
    ),
    path(
        "sprints/<int:sprint_id>/requirements/copy/",
        views.sprint_requirements_copy,
        name="sprint_requirements_copy",
    ),
    path("projects/<int:project_id>/passwords/", views.passwords, name="passwords"),
    path(
        "projects/<int:project_id>/passwords/generate/",
        views.passwords_generate,
        name="passwords_generate",
    ),
    path("teams/<int:team_id>/rename/", views.team_rename, name="team_rename"),
    path("teams/<int:team_id>/delete/", views.team_delete, name="team_delete"),
    path("teams/<int:team_id>/students/add/", views.student_add, name="student_add"),
    path("memberships/<int:membership_id>/edit/", views.membership_edit, name="membership_edit"),
    path(
        "memberships/<int:membership_id>/remove/",
        views.membership_remove,
        name="membership_remove",
    ),
    path("teams/<int:team_id>/repos/add/", views.repo_add, name="repo_add"),
    path("repos/<int:repo_id>/change/", views.repo_change, name="repo_change"),
    path("repos/<int:repo_id>/remove/", views.repo_remove, name="repo_remove"),
]
