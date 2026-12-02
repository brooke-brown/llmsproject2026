from django.conf import settings
from django.contrib import messages
from django.db.models import Count
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView, RedirectURLMixin
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from contributions import services as contributions
from contributions.models import Contribution
from core import services as setup
from core import tokens
from core.forms import ChangePasswordForm, RequirementImportForm, SprintForm
from core.models import Enrollment, Sprint
from peereval import services as peereval_services
from peereval.models import PeerRating
from peereval.questions import QUESTIONS
from summaries.models import Summary

from . import services
from .models import FlagDispute


@login_required
def home(request):
    # Login lands here, so this is also what sends each person to the right place. Links that
    # mean this page, such as the header's Courses, add ?all=1 so one course doesn't skip it.
    courses = services.course_cards(request.user)
    student_courses = services.student_courses(request.user)
    if student_courses and not courses:
        return redirect("dashboard:student_home")
    if len(courses) == 1 and not student_courses and request.GET.get("all") != "1":
        return redirect("dashboard:course_overview", course_id=courses[0].id)
    return render(
        request, "dashboard/home.html", {"courses": courses, "student_courses": student_courses}
    )


@login_required
@require_GET
def menu(request):
    # The links come from the navigation context processor, as they do for the panel.
    return render(request, "dashboard/menu.html")


@login_required
def student_home(request):
    services.check_any_course_student(request.user)
    return render(
        request,
        "dashboard/student_home.html",
        {"courses": services.student_home_courses(request.user)},
    )


@login_required
@require_http_methods(["GET", "POST"])
def flag_dispute(request, team_id, rule, sprint_id):
    page = services.get_dispute_page(request.user, team_id, rule, sprint_id)
    explanation = page.dispute.explanation if page.dispute else ""
    error = ""
    if request.method == "POST":
        explanation = request.POST.get("explanation", "")
        try:
            _, created = services.submit_dispute(page.flag, explanation)
        except services.DisputeError as refusal:
            # Rendered here rather than redirected, so what was typed is still there.
            error = str(refusal)
        else:
            if created:
                messages.success(request, "Your dispute was sent to your instructor.")
            else:
                messages.success(request, "Your dispute was updated.")
            return redirect("dashboard:student_home")
    return render(
        request,
        "dashboard/flag_dispute.html",
        {
            "page": page,
            "dispute": page.dispute,
            "explanation": explanation,
            "error": error,
            "limit": services.DISPUTE_EXPLANATION_LIMIT,
        },
    )


class ChangePasswordView(RedirectURLMixin, PasswordChangeView):
    # Not Django's default name: the admin ships a template with that name, and it comes first.
    template_name = "dashboard/password_change.html"
    form_class = ChangePasswordForm
    # Where to go with no `next`, or one on another site.
    next_page = "dashboard:home"

    def get_form_kwargs(self):
        # The form needs the request for the address that wrong old passwords came from.
        return {**super().get_form_kwargs(), "request": self.request}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "password_min_length": settings.PASSWORD_MIN_LENGTH}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Your password was changed.")
        return response


@login_required
def course_overview(request, course_id):
    course = services.get_course_for_staff(request.user, course_id)
    query = request.GET.copy()
    query.pop("edit", None)
    back = _with_query(request.path, query)
    for result in services.take_run_results(request.session):
        add_message = messages.success if result["succeeded"] else messages.error
        add_message(request, result["message"])
    return render(
        request,
        "dashboard/course_overview.html",
        {
            "course": course,
            "projects": services.course_projects_with_teams(
                course, services.parse_ids(request.GET.getlist("sprint"))
            ),
            "generating_team_ids": services.generating_team_ids(course),
            "retry_team_ids": services.team_ids_to_retry(course),
            "can_set_up": services.is_course_instructor(request.user, course),
            "has_github_token": services.has_github_token(course),
            "editing": request.GET.get("edit") == "1",
            # The overview's forms return here, keeping the sprints chosen in its menus but
            # not the open rename field.
            "next": back,
            "rename_link": _with_query(request.path, query, edit="1"),
        },
    )


@login_required
@require_GET
def course_generating_status(request, course_id):
    course = services.get_course_for_staff(request.user, course_id)
    runs = services.active_generation_runs(course=course)
    progress = {
        team_id: render_to_string("dashboard/_generation_progress.html", {"run": run})
        for team_id, run in runs.items()
    }
    return JsonResponse({"team_ids": sorted(runs), "progress": progress})


@login_required
def team(request, team_id):
    team = services.get_team_for_staff(request.user, team_id)
    sprints = services.team_page_sprints(team.project)
    sprint = services.team_page_sprint(team, sprints, request.GET.get("sprint"))
    memberships = list(services.team_memberships_with_summaries(team, sprint))
    in_progress_through = services.add_sprint_summaries(memberships, sprint)
    memberships = services.add_contribution_shares(team, memberships, sprint)
    services.add_disputes(memberships)
    offline = contributions.contributions_by_student(team)
    for membership in memberships:
        membership.offline_contributions = offline.get(membership.user_id, [])
    peer_rating_count = services.add_peer_rating_counts(team, memberships)
    has_sprints = bool(sprints) or team.project.sprints.exists()
    # Teammates' ratings: staff only (get_team_for_staff above), and kept apart from shares
    # and flags, which never read them.
    peer_evaluations = peereval_services.project_evaluations(team.project)
    peer_evaluation = peereval_services.team_page_evaluation(
        peer_evaluations, request.GET.get("evaluation")
    )
    peer_results = (
        peereval_services.rating_summary(team, peer_evaluation) if peer_evaluation else []
    )
    return render(
        request,
        "dashboard/team.html",
        {
            "generation_run": services.active_generation_runs(team_ids=[team.id]).get(team.id),
            "team": team,
            "repos": services.team_repos(team),
            "has_sprints": has_sprints,
            "sprints": sprints,
            "sprint": sprint,
            "in_progress_through": in_progress_through,
            "every_student_has_summary": (
                sprint is not None and services.every_student_has_summary(memberships, sprint)
            ),
            "team_flags": services.team_wide_flags(team, sprint),
            "memberships": memberships,
            "peer_rating_count": peer_rating_count,
            "peer_evaluations": peer_evaluations,
            "peer_evaluation": peer_evaluation,
            "peer_results": peer_results,
            "peer_still_rating": [row for row in peer_results if not row.finished_rating],
            "legend": services.pie_legend(memberships),
            "team_status": (
                services.team_sprint_status(team, sprint)
                if has_sprints
                else services.team_status(team)
            ),
            "equal_share": round(100 / len(memberships)) if memberships else None,
            "can_set_up": services.is_course_instructor(request.user, team.project.course),
            "has_github_token": services.has_github_token(team.project.course),
            "editing": request.GET.get("edit") == "1",
            "changing_repo_id": services.parse_id(request.GET.get("change_repo")),
            "editing_membership_id": services.parse_id(request.GET.get("edit_student")),
        },
    )


def _with_query(path, query, **extra):
    """The path with the query, plus any extra parameters."""
    query = query.copy()
    query.update(extra)
    return f"{path}?{query.urlencode()}" if query else path


def _redirect_back(request, default):
    """Return to the page a form came from, if it named one on this site, or else `default`."""
    next_url = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return default


def _back_to_overview(request, team):
    """Return to the course overview the form came from, keeping its chosen sprints."""
    return _redirect_back(
        request, redirect("dashboard:course_overview", course_id=team.project.course_id)
    )


def _show_refusal(request, team, error):
    """Say why nothing ran. The overview lists every team, so the message says which one."""
    messages.error(request, f"{team.name}: {error}")
    return _back_to_overview(request, team)


def _show_generation(request, generation):
    """Keep how the run went for the course overview, and go there."""
    services.save_run_result(request.session, generation)
    return _back_to_overview(request, generation.team)


@login_required
@require_POST
def generate_team_summaries(request, team_id):
    team = services.get_team_for_staff(request.user, team_id)
    try:
        services.check_github_token(request.user, team.project.course)
        sprint = services.parse_sprint(team, request.POST.get("sprint"))
        generation = services.generate_team_sprint_summaries(team, sprint)
    except services.GenerationError as error:
        return _show_refusal(request, team, error)
    return _show_generation(request, generation)


@login_required
@require_POST
def retry_failed_summaries(request, team_id):
    team = services.get_team_for_staff(request.user, team_id)
    try:
        generation = services.retry_failed_summaries(team)
    except services.GenerationError as error:
        return _show_refusal(request, team, error)
    if generation is None:
        messages.info(request, f"{team.name} has no failed summaries to retry.")
        return _back_to_overview(request, team)
    return _show_generation(request, generation)


@login_required
@require_POST
def dispute_decide(request, dispute_id):
    dispute = services.get_dispute_for_instructor(request.user, dispute_id)
    decision = request.POST.get("decision", "")
    try:
        services.decide_dispute(dispute, decision, request.POST.get("note", ""), request.user)
    except services.DisputeError as error:
        messages.error(request, str(error))
    else:
        verb = "Kept" if decision == "keep" else "Withdrew"
        messages.success(request, f"{verb} the flag about {dispute.student.display_name}.")
    return redirect("dashboard:team", team_id=dispute.team_id)


@login_required
def summary(request, summary_id):
    summary = services.get_summary_for_staff(request.user, summary_id)
    claims = services.verified_claims(summary)
    period_start, period_end = services.summary_period(summary)
    # Offline work stops where the claims do, so a partial summary doesn't list later work.
    offline_through = services.summary_covered_through(summary)
    return render(
        request,
        "dashboard/summary.html",
        {
            "summary": summary,
            "period_start": period_start,
            "period_end": period_end,
            "claims": claims,
            "tied_count": sum(1 for claim in claims if claim.requirement_ids),
            "unverified_count": summary.unverified_count,
            "sprint_summaries": services.student_sprint_summaries(summary),
            "offline_contributions": contributions.contributions_for(
                summary.team, summary.user, summary.sprint, through=offline_through
            ),
            # Set only when the summary stops before its sprint's last day.
            "offline_through": (
                offline_through if offline_through < summary.sprint.end_date else None
            ),
        },
    )


@login_required
def course_github_token(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    saved = services.github_token_status(course)
    return render(
        request,
        "dashboard/course_github_token.html",
        {
            "course": course,
            "saved": saved,
            "can_store_tokens": tokens.can_store_tokens(),
            # Development only: the course has no token, so GITHUB_TOKEN is read instead.
            "uses_server_token": not saved and services.has_github_token(course),
        },
    )


@login_required
@require_POST
def course_github_token_set(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    try:
        access = setup.set_course_github_token(course, request.POST.get("token", ""), request.user)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        add_message = messages.warning if access.unreadable or access.unchecked else messages.success
        add_message(request, f"Saved the GitHub token for {access.login}. {access.summary}".strip())
    return redirect("dashboard:course_github_token", course_id=course.id)


@login_required
@require_POST
def course_github_token_remove(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    setup.remove_course_github_token(course)
    messages.success(request, "Removed the GitHub token. Its repos can't be read until you save another.")
    return redirect("dashboard:course_github_token", course_id=course.id)


@login_required
def course_people(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    return render(
        request,
        "dashboard/course_people.html",
        {
            "course": course,
            "staff": services.course_staff(course),
            "student_count": setup.students_on_teams_count(course),
            "projects": course.projects.order_by("name"),
            "roles": Enrollment.Role,
        },
    )


@login_required
@require_POST
def course_people_add(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    try:
        added = setup.add_course_staff(
            course,
            request.POST.get("username", ""),
            request.POST.get("full_name", ""),
            request.POST.get("email", ""),
            request.POST.get("role", ""),
        )
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        enrollment = added.enrollment
        name = enrollment.user.display_name
        role = enrollment.get_role_display()
        if added.existing_account:
            messages.success(
                request,
                f"Added {name} as {role}, using the existing account {enrollment.user.username}. "
                "Its name, email and password weren't changed.",
            )
        else:
            messages.success(
                request,
                f"Added {name} as {role}. They can't log in until a site admin sets their "
                "password, since temporary passwords are for students only.",
            )
    return redirect("dashboard:course_people", course_id=course.id)


@login_required
@require_POST
def enrollment_role(request, enrollment_id):
    enrollment = services.get_enrollment_for_instructor(request.user, enrollment_id)
    try:
        enrollment = setup.change_staff_role(enrollment, request.POST.get("role", ""))
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"{enrollment.user.display_name} is now {enrollment.get_role_display()}.",
        )
        if not services.is_course_instructor(request.user, enrollment.course):
            # They demoted themselves, so the People page is no longer theirs.
            return redirect("dashboard:course_overview", course_id=enrollment.course_id)
    return redirect("dashboard:course_people", course_id=enrollment.course_id)


@login_required
@require_POST
def enrollment_remove(request, enrollment_id):
    enrollment = services.get_enrollment_for_instructor(request.user, enrollment_id)
    try:
        setup.remove_staff(enrollment)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Removed {enrollment.user.display_name} from {enrollment.course.name}. "
            "Their account and other courses stay.",
        )
        if enrollment.user_id == request.user.id:
            return redirect("dashboard:home")
    return redirect("dashboard:course_people", course_id=enrollment.course_id)


@login_required
@require_http_methods(["GET", "POST"])
def course_create(request):
    services.check_can_create_course(request.user)
    name = request.POST.get("name", "")
    if request.method == "POST":
        try:
            course = setup.create_course(request.user, name)
        except setup.ProjectSetupError as error:
            # Rendered here rather than redirected, so what was typed is still there.
            messages.error(request, str(error))
        else:
            messages.success(request, f"Created {course.name}. Now create its first project.")
            return redirect("dashboard:course_overview", course_id=course.id)
    return render(request, "dashboard/course_new.html", {"name": name})


@login_required
@require_POST
def course_rename(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    try:
        setup.rename_course(course, request.POST.get("name", ""))
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Renamed the course to {course.name}.")
    return _redirect_back(request, redirect("dashboard:course_overview", course_id=course.id))


@login_required
@require_POST
def course_delete(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    try:
        setup.delete_course(course)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
        return redirect("dashboard:course_overview", course_id=course.id)
    messages.success(request, f"Deleted {course.name}.")
    return redirect("dashboard:home")


@login_required
@require_http_methods(["GET", "POST"])
def project_create(request, course_id):
    course = services.get_course_for_instructor(request.user, course_id)
    name = request.POST.get("name", "")
    if request.method == "POST":
        try:
            project = setup.create_project(course, name)
        except setup.ProjectSetupError as error:
            # Rendered here rather than redirected, so what was typed is still there.
            messages.error(request, str(error))
        else:
            messages.success(request, f"Created {project.name}. Now add its teams and requirements.")
            return redirect("dashboard:project_setup", project_id=project.id)
    return render(request, "dashboard/project_new.html", {"course": course, "name": name})


@login_required
def project_setup(request, project_id):
    project = services.get_project_for_instructor(request.user, project_id)
    return render(
        request,
        "dashboard/project_setup.html",
        {
            "project": project,
            "teams": services.project_setup_teams(project),
            "sprints": project.sprints.annotate(requirement_count=Count("requirements")).order_by(
                "start_date", "end_date"
            ),
            "summary_count": Summary.objects.filter(team__project=project).count(),
            "dispute_count": FlagDispute.objects.filter(team__project=project).count(),
            "contribution_count": Contribution.objects.filter(team__project=project).count(),
            "peer_evaluations": peereval_services.project_evaluations(project),
            "open_peer_evaluation": peereval_services.open_evaluation(project),
            "peer_questions": QUESTIONS,
            "peer_rating_count": PeerRating.objects.filter(evaluation__project=project).count(),
            "editing": request.GET.get("edit") == "1",
        },
    )


@login_required
@require_POST
def project_rename(request, project_id):
    project = services.get_project_for_instructor(request.user, project_id)
    try:
        setup.rename_project(project, request.POST.get("name", ""))
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Renamed the project to {project.name}.")
    return _redirect_back(
        request, redirect("dashboard:course_overview", course_id=project.course_id)
    )


@login_required
@require_POST
def project_delete(request, project_id):
    project = services.get_project_for_instructor(request.user, project_id)
    setup.delete_project(project)
    messages.success(request, f"Deleted {project.name}.")
    return redirect("dashboard:course_overview", course_id=project.course_id)


def _requirements_page(requirement):
    """Where to go after changing a requirement: its sprint's page."""
    return redirect("dashboard:sprint", sprint_id=requirement.sprint_id)


# Tags a message about a requirement, so the sprint page shows its requirements open.
REQUIREMENT_MESSAGE = "requirement-change"


def _change_requirement(request, destination, change, *args, success=""):
    """Run a change, say how it went, and return to the requirements page."""
    try:
        change(*args)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error), extra_tags=REQUIREMENT_MESSAGE)
    else:
        if success:
            messages.success(request, success, extra_tags=REQUIREMENT_MESSAGE)
    return destination


@login_required
@require_POST
def requirement_edit(request, requirement_id):
    requirement = services.get_requirement_for_instructor(request.user, requirement_id)
    text = request.POST.get("text", "")
    return _change_requirement(
        request, _requirements_page(requirement), setup.edit_requirement, requirement, text,
        success=f"Saved requirement {requirement.number}.",
    )


@login_required
@require_POST
def requirement_delete(request, requirement_id):
    requirement = services.get_requirement_for_instructor(request.user, requirement_id)
    return _change_requirement(
        request, _requirements_page(requirement), setup.delete_requirement, requirement,
        success=f"Deleted requirement {requirement.number}.",
    )


@login_required
@require_POST
def team_create(request, project_id):
    project = services.get_project_for_instructor(request.user, project_id)
    try:
        team = setup.create_team(project, request.POST.get("name", ""))
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Created {team.name}.")
    return _redirect_back(
        request, redirect("dashboard:course_overview", course_id=project.course_id)
    )


def _change_team(request, team_id, success, change, *args):
    """Run a change, say how it went, and return to the team page. `success` is a message, or
    a function making one from what the change returned."""
    try:
        result = change(*args)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, success(result) if callable(success) else success)
    return redirect("dashboard:team", team_id=team_id)


def _login_note(student, password):
    """Which username to share with a password, when it isn't the GitHub one pages tell
    students to use. Only an older account can differ."""
    if password and student.username != student.github_login:
        return f" They log in with the username {student.username}, not their GitHub username."
    return ""


@login_required
@require_POST
def team_rename(request, team_id):
    team = services.get_team_for_instructor(request.user, team_id)
    name = request.POST.get("name", "")
    success = f"Renamed the team to {name.strip()}."
    return _change_team(request, team.id, success, setup.rename_team, team, name)


@login_required
@require_POST
def team_delete(request, team_id):
    team = services.get_team_for_instructor(request.user, team_id)
    setup.delete_team(team)
    messages.success(request, f"Deleted {team.name}.")
    return redirect("dashboard:course_overview", course_id=team.project.course_id)


@login_required
@require_POST
def student_add(request, team_id):
    team = services.get_team_for_instructor(request.user, team_id)
    github_login = request.POST.get("github_login", "")
    password = request.POST.get("temporary_password", "")
    return _change_team(
        request,
        team.id,
        lambda student: (
            f"Added {github_login.strip()} to {team.name}"
            f"{' with a temporary password' if password else ''}."
            f"{_login_note(student, password)}"
        ),
        setup.add_student,
        team,
        request.POST.get("full_name", ""),
        github_login,
        request.POST.get("email", ""),
        password,
        request.user,
    )


@login_required
@require_POST
def membership_edit(request, membership_id):
    membership = services.get_membership_for_instructor(request.user, membership_id)
    password = request.POST.get("temporary_password", "")
    return _change_team(
        request,
        membership.team_id,
        lambda student: (
            f"Updated the student's name{' and temporary password' if password else ''}."
            f"{_login_note(student, password)}"
        ),
        setup.edit_student,
        membership.user,
        request.POST.get("full_name", ""),
        password,
        request.user,
    )


@login_required
@require_POST
def membership_remove(request, membership_id):
    membership = services.get_membership_for_instructor(request.user, membership_id)
    success = f"Removed {membership.user.display_name} from {membership.team.name}."
    return _change_team(request, membership.team_id, success, services.remove_student, membership)


@login_required
@require_POST
def repo_add(request, team_id):
    team = services.get_team_for_instructor(request.user, team_id)
    url = request.POST.get("url", "")
    return _change_team(request, team.id, "Added the repo.", setup.add_repo, team, url)


@login_required
@require_POST
def repo_change(request, repo_id):
    repo = services.get_repo_for_instructor(request.user, repo_id)
    url = request.POST.get("url", "")
    return _change_team(request, repo.team_id, "Changed the repo.", setup.change_repo, repo, url)


@login_required
@require_POST
def repo_remove(request, repo_id):
    repo = services.get_repo_for_instructor(request.user, repo_id)
    success = f"Removed {repo.full_name}."
    return _change_team(request, repo.team_id, success, setup.remove_repo, repo)


def _render_sprint(request, sprint, import_form=None, edit_form=None, can_edit=True):
    """The sprint's page. Only instructors (`can_edit`) get controls that change it; TAs can
    only read its dates and requirements."""
    locked = sprint.summaries.exists()
    editing = can_edit and (edit_form is not None or request.GET.get("edit") == "1")
    requirements = list(sprint.requirements.order_by("number"))
    editing_requirement_id = None
    if can_edit:
        wanted = services.parse_id(request.GET.get("edit_requirement"))
        if any(requirement.id == wanted for requirement in requirements):
            editing_requirement_id = wanted
    # The requirements are hidden until asked for, but stay open while one is being edited or
    # the page is saying how a change to one went.
    requirements_open = editing_requirement_id is not None or any(
        REQUIREMENT_MESSAGE in message.extra_tags.split() for message in messages.get_messages(request)
    )
    copy_sources = []
    if can_edit and not requirements:
        copy_sources = list(
            sprint.project.sprints.exclude(pk=sprint.pk)
            .annotate(requirement_count=Count("requirements"))
            .filter(requirement_count__gt=0)
            .order_by("start_date")
        )
    return render(
        request,
        "dashboard/sprint.html",
        {
            "sprint": sprint,
            "project": sprint.project,
            "requirements": requirements,
            "editing_requirement_id": editing_requirement_id,
            "requirements_open": requirements_open,
            "can_edit": can_edit,
            "import_form": import_form or RequirementImportForm(),
            "editing": editing,
            "edit_form": edit_form
            or (SprintForm(instance=sprint, project=sprint.project, dates_locked=locked) if editing else None),
            "dates_locked": locked,
            "copy_sources": copy_sources,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def sprint_create(request, project_id):
    project = services.get_project_for_instructor(request.user, project_id)
    if request.method == "POST":
        form = SprintForm(request.POST, project=project)
        if form.is_valid():
            sprint = form.save()
            messages.success(request, f"Added {sprint.name}.")
            return redirect("dashboard:sprint", sprint_id=sprint.id)
    else:
        start, end = setup.default_sprint_dates(project)
        form = SprintForm(project=project, initial={"start_date": start, "end_date": end})
    return render(request, "dashboard/sprint_new.html", {"project": project, "form": form})


@login_required
def sprint(request, sprint_id):
    sprint = services.get_sprint_for_staff(request.user, sprint_id)
    can_edit = services.is_course_instructor(request.user, sprint.project.course)
    return _render_sprint(request, sprint, can_edit=can_edit)


@login_required
@require_POST
def sprint_edit(request, sprint_id):
    sprint = services.get_sprint_for_instructor(request.user, sprint_id)
    # The form edits a fresh copy, so a rejected edit doesn't change the name the page shows.
    form = SprintForm(
        request.POST,
        instance=Sprint.objects.get(pk=sprint.pk),
        project=sprint.project,
        dates_locked=sprint.summaries.exists(),
    )
    if form.is_valid():
        form.save()
        messages.success(request, "Saved the sprint.")
        return redirect("dashboard:sprint", sprint_id=sprint.id)
    return _render_sprint(request, sprint, edit_form=form)


@login_required
@require_POST
def sprint_delete(request, sprint_id):
    sprint = services.get_sprint_for_instructor(request.user, sprint_id)
    setup.delete_sprint(sprint)
    messages.success(request, f"Deleted {sprint.name}.")
    return redirect("dashboard:project_setup", project_id=sprint.project_id)


@login_required
@require_POST
def sprint_requirements_import(request, sprint_id):
    sprint = services.get_sprint_for_instructor(request.user, sprint_id)
    if sprint.requirements.exists():
        messages.error(request, setup.SPRINT_ALREADY_HAS_REQUIREMENTS)
        return redirect("dashboard:sprint", sprint_id=sprint.id)
    form = RequirementImportForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            requirements = setup.import_sprint_requirements(sprint, form.cleaned_data["text"])
        except setup.RequirementImportError as error:
            messages.error(request, str(error))
        else:
            count = len(requirements)
            messages.success(
                request, f"Imported {count} {ngettext('requirement', 'requirements', count)}."
            )
            return redirect("dashboard:sprint", sprint_id=sprint.id)
    return _render_sprint(request, sprint, import_form=form)


@login_required
@require_POST
def sprint_requirement_add(request, sprint_id):
    sprint = services.get_sprint_for_instructor(request.user, sprint_id)
    destination = redirect("dashboard:sprint", sprint_id=sprint.id)
    return _change_requirement(
        request, destination, setup.add_sprint_requirement, sprint, request.POST.get("text", "")
    )


@login_required
@require_POST
def sprint_requirements_copy(request, sprint_id):
    sprint = services.get_sprint_for_instructor(request.user, sprint_id)
    destination = redirect("dashboard:sprint", sprint_id=sprint.id)
    source = Sprint.objects.filter(
        pk=services.parse_id(request.POST.get("source")), project_id=sprint.project_id
    ).first()
    if source is None:
        messages.error(request, "Choose a sprint from this project.")
        return destination
    try:
        copied = setup.copy_sprint_requirements(source, sprint)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
    else:
        count = len(copied)
        noun = ngettext("requirement", "requirements", count)
        messages.success(request, f"Copied {count} {noun} from {source.name}.")
    return destination


def _render_team_import(request, project, error=""):
    return render(request, "dashboard/team_import.html", {"project": project, "error": error})


def _render_team_import_preview(request, project, text, plan):
    return render(
        request,
        "dashboard/team_import_preview.html",
        {
            "project": project,
            "csv": text,
            "plan": plan,
            "checked_repos": setup.sign_checked_repos(plan.checked_repos),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def team_import(request, project_id):
    """Upload a CSV and preview what importing it would do. Nothing is saved."""
    project = services.get_project_for_instructor(request.user, project_id)
    if request.method == "GET":
        return _render_team_import(request, project)
    upload = request.FILES.get("file")
    if upload is None:
        return _render_team_import(request, project, "Choose a CSV file to upload.")
    try:
        # One byte past the limit is enough to tell the file is too big, without reading it all.
        text = setup.read_team_csv(upload.read(setup.MAX_TEAM_CSV_BYTES + 1))
        plan = setup.plan_team_import(project, text)
    except setup.TeamImportError as error:
        return _render_team_import(request, project, str(error))
    return _render_team_import_preview(request, project, text, plan)


@login_required
@require_GET
def team_import_template(request, project_id):
    services.get_project_for_instructor(request.user, project_id)
    response = HttpResponse(setup.TEAM_CSV_TEMPLATE, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="strive-teams-template.csv"'
    return response


@login_required
@require_POST
def team_import_confirm(request, project_id):
    """Recheck the CSV carried from the preview, then import it all or none of it."""
    project = services.get_project_for_instructor(request.user, project_id)
    text = request.POST.get("csv", "")
    try:
        checked = setup.read_checked_repos(request.POST.get("checked_repos", ""))
        plan = setup.plan_team_import(project, text, checked)
        if not plan.ok:
            return _render_team_import_preview(request, project, text, plan)
        if plan.nothing_to_add:
            messages.info(
                request, "Nothing was imported: everything in this file is already in the project."
            )
            return redirect("dashboard:project_setup", project_id=project.id)
        result = setup.run_team_import(project, plan)
    except setup.TeamImportError as error:
        return _render_team_import(request, project, str(error))
    messages.success(
        request,
        f"Added {result.teams} {ngettext('team', 'teams', result.teams)}, "
        f"{result.students} {ngettext('student', 'students', result.students)} and "
        f"{result.repos} {ngettext('repo', 'repos', result.repos)}.",
    )
    return redirect("dashboard:project_setup", project_id=project.id)


@login_required
@require_GET
def passwords(request, project_id):
    """Say how many students would get a temporary password. Nothing is changed here."""
    project = services.get_project_for_instructor(request.user, project_id)
    plan = setup.plan_temporary_passwords(project, request.user)
    token = services.issue_generate_token(request.session, project.id) if plan.count else ""
    return render(
        request, "dashboard/passwords.html", {"project": project, "plan": plan, "token": token}
    )


def _never_cached(response):
    # The only copy of these passwords, so no browser or proxy should keep one.
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_POST
def passwords_generate(request, project_id):
    """Generate the passwords and show them once, with an Email link for each student and a CSV."""
    project = services.get_project_for_instructor(request.user, project_id)
    if not setup.plan_temporary_passwords(project, request.user).count:
        messages.info(request, "No students need a temporary password.")
        return redirect("dashboard:passwords", project_id=project.id)
    if not services.use_generate_token(request.session, project.id, request.POST.get("nonce")):
        # A reload, or a stale tab: nothing is generated and no passwords are shown.
        return _never_cached(render(request, "dashboard/passwords_gone.html", {"project": project}))
    try:
        rows = setup.generate_temporary_passwords(project, request.user)
    except setup.ProjectSetupError as error:
        messages.error(request, str(error))
        return redirect("dashboard:passwords", project_id=project.id)
    login_url = request.build_absolute_uri(reverse("login"))
    for row in rows:
        row.mailto = setup.temporary_password_email_link(row, login_url)
    return _never_cached(
        render(
            request,
            "dashboard/passwords_result.html",
            {"project": project, "rows": rows, "csv": setup.temporary_passwords_csv(rows)},
        )
    )
