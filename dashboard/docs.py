"""STRIVE's in-app documentation: the guides, in the order the index lists them.

Each guide's text is a template at `dashboard/docs/<slug>.html`. Add a guide by adding it here
and writing its template; the index, the page's sidebar and its URL all come from this list.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Guide:
    slug: str
    title: str
    summary: str


# (heading, guides), in the order the index and sidebar show them.
SECTIONS = (
    (
        "Everyone",
        (
            Guide("getting-started", "Getting started", "What STRIVE does, logging in, and finding your way around."),
            Guide("change-your-password", "Change your password", "Replace a temporary password or choose a new one."),
        ),
    ),
    (
        "Instructors and TAs",
        (
            Guide("add-a-course", "Add a course", "Create a course for a class and semester."),
            Guide("edit-a-course", "Edit a course", "Rename a course, add instructors and TAs, or delete it."),
            Guide("set-up-a-project", "Set up a project and its sprints", "Create a project, then the sprints it's reported in."),
            Guide("add-requirements", "Add requirements to a sprint", "Import a PDF or text, add them by hand, or copy them from an earlier sprint."),
            Guide("create-a-team", "Create a team", "Add teams, students and each team's repo, one at a time or from a CSV."),
            Guide("student-passwords", "Give students their passwords", "Set temporary passwords one at a time or for a whole project."),
            Guide("generate-summaries", "Generate summaries", "Pull a team's GitHub activity and write each student's sprint summary."),
            Guide("read-reports", "Read reports and flags", "The course overview, team page, summaries and disputes."),
            Guide("peer-evaluations", "Run a peer evaluation", "Open a round of teammate ratings and read the results."),
        ),
    ),
    (
        "Students",
        (
            Guide("your-projects", "Your projects page", "Your teams, teammates' flags and disputing a flag about you."),
            Guide("offline-contributions", "Record offline contributions", "Report work that isn't on GitHub, and confirm your teammates' work."),
            Guide("rate-your-teammates", "Rate your teammates", "Answer an open peer evaluation."),
        ),
    ),
)

GUIDES = {guide.slug: guide for _, guides in SECTIONS for guide in guides}

# Every guide in reading order, with its section's heading: the dots of a guide page's progress track.
ORDER = tuple((heading, guide) for heading, guides in SECTIONS for guide in guides)
