from core.models import Enrollment

STAFF_ROLES = (Enrollment.Role.INSTRUCTOR, Enrollment.Role.TA)


def navigation(request):
    """What the header and side menu offer: Courses to staff, My projects to students, both to
    someone who is each, and nothing to someone who must change their password first.
    `nav_can_create_course` says whether to offer Add course. It's on every page, so it costs
    one query however many courses the user is in."""
    user = request.user
    if not user.is_authenticated or user.must_change_password:
        return {
            "nav_staff": False,
            "nav_student": False,
            "nav_restricted": user.is_authenticated,
            "nav_can_create_course": False,
        }
    roles = set(Enrollment.objects.filter(user=user).order_by().values_list("role", flat=True).distinct())
    return {
        "nav_staff": bool(roles & set(STAFF_ROLES)),
        "nav_student": Enrollment.Role.STUDENT in roles,
        "nav_restricted": False,
        # The same rule as services.can_create_course, from the roles already fetched.
        "nav_can_create_course": user.is_staff or Enrollment.Role.INSTRUCTOR in roles,
    }
