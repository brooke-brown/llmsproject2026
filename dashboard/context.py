from django.db.models import Prefetch

from core.models import Enrollment, Project

STAFF_ROLES = (Enrollment.Role.INSTRUCTOR, Enrollment.Role.TA)


def navigation(request):
    """What the header and side menu offer: Courses to staff, My projects to students, both to
    someone who is each, and nothing to someone who must change their password first.
    `nav_can_create_course` says whether to offer Add course.

    `nav_menu_courses` is the courses the user staffs, by name, each with `menu_is_instructor`
    and `menu_projects` (oldest first). It's on every page, so it costs the same two queries
    however many courses and projects there are."""
    user = request.user
    if not user.is_authenticated or user.must_change_password:
        return {
            "nav_staff": False,
            "nav_student": False,
            "nav_restricted": user.is_authenticated,
            "nav_menu_courses": [],
            "nav_can_create_course": False,
        }
    enrollments = (
        Enrollment.objects.filter(user=user)
        .select_related("course")
        .prefetch_related(
            Prefetch("course__projects", queryset=Project.objects.order_by("id"), to_attr="menu_projects")
        )
        .order_by("course__name", "course_id")
    )
    roles = set()
    menu_courses = []
    for enrollment in enrollments:
        roles.add(enrollment.role)
        if enrollment.role in STAFF_ROLES:
            course = enrollment.course
            course.menu_is_instructor = enrollment.role == Enrollment.Role.INSTRUCTOR
            menu_courses.append(course)
    return {
        "nav_staff": bool(roles & set(STAFF_ROLES)),
        "nav_student": Enrollment.Role.STUDENT in roles,
        "nav_restricted": False,
        "nav_menu_courses": menu_courses,
        # The same rule as services.can_create_course, from the enrollments already fetched.
        "nav_can_create_course": user.is_staff or Enrollment.Role.INSTRUCTOR in roles,
    }
