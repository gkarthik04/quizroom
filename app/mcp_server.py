"""MCP server: the tools Claude can call.

Claude (in claude.ai) connects to https://<app>/mcp?key=<teacher's secret key>.
Every tool call is a normal HTTP POST to that URL, so we read the `key`
query parameter to find which teacher is calling. Each tool then only
touches that teacher's own tests.
"""
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from app import attempts, services
from app.db import session_scope
from app.models import Teacher

mcp = MCPServer(
    name="QuizRoom",
    instructions=(
        "QuizRoom hosts timed multiple-choice tests for tuition teachers and coaching centres. "
        "Write the questions yourself, then call create_test to save them in the teacher's account. "
        "Every question has exactly 4 options and one correct answer (correct_index 0-3). "
        "Give each question a short topic (e.g. 'Reflection', 'Refraction') so results can be "
        "broken down by topic. Share the returned edit_url with the teacher so they can review "
        "and publish, and the student_link once it is published. Use get_results to answer "
        "questions about how a class performed."
    ),
)


class QuestionInput(BaseModel):
    """One multiple-choice question."""

    text: str = Field(description="The question shown to the student.")
    options: Annotated[list[str], Field(min_length=4, max_length=4)] = Field(
        description="Exactly 4 answer choices, as plain text without 'A)' / 'B)' labels."
    )
    correct_index: int = Field(ge=0, le=3, description="Index of the correct option: 0 = first, 1 = second, 2 = third, 3 = fourth.")
    explanation: str = Field(default="", description="1-3 sentences explaining why the answer is correct. Shown to students after they submit.")
    topic: str = Field(default="General", description="Short topic name used for per-topic analytics, e.g. 'Refraction'. Reuse the same spelling for related questions.")


# ---------- helpers ----------

def _request(ctx: Context):
    return ctx.request_context.request


def get_key(ctx: Context) -> str | None:
    """Read ?key=... from the HTTP request that carried this tool call."""
    request = _request(ctx)
    return request.query_params.get("key") if request is not None else None


def _fallback_base(ctx: Context) -> str:
    request = _request(ctx)
    return str(request.base_url) if request is not None else ""


def _teacher(db, ctx: Context) -> Teacher:
    teacher = services.get_teacher_by_key(db, get_key(ctx))
    if teacher is None:
        raise ToolError(
            "This QuizRoom connector has no valid teacher key. Log in to QuizRoom, copy the MCP URL "
            "from the 'Connect to Claude' box on the dashboard, and use it as the connector URL."
        )
    return teacher


def _summary(test, ctx: Context) -> dict:
    return {
        "test_id": test.id,
        "title": test.title,
        "subject": test.subject,
        "duration_minutes": test.duration_minutes,
        "question_count": len(test.questions),
        "status": "published" if test.is_published else "draft",
        "share_code": test.share_code,
        **services.links(test, _fallback_base(ctx)),
    }


def _iso(dt):
    return dt.isoformat() if dt else None


# ---------- tools ----------

@mcp.tool()
def ping(ctx: Context) -> str:
    """Check that the QuizRoom connection works and show which teacher account it is linked to."""
    with session_scope() as db:
        teacher = services.get_teacher_by_key(db, get_key(ctx))
        if teacher is None:
            return "pong - connected, but the URL has no valid teacher key, so other tools will not work."
        return f"pong - connected to QuizRoom as {teacher.name}."


@mcp.tool()
def create_test(
    title: Annotated[str, Field(description="Test title, e.g. 'Class 8 Science - Light'.")],
    duration_minutes: Annotated[int, Field(ge=1, le=300, description="Time limit in minutes (1-300).")],
    questions: Annotated[list[QuestionInput], Field(min_length=1, max_length=services.MAX_QUESTIONS, description="The questions, in the order students will see them.")],
    ctx: Context,
    subject: Annotated[str, Field(description="Subject, e.g. 'Science'.")] = "",
    publish: Annotated[bool, Field(description="True = students can take it right away. Default false: saved as a draft so the teacher can review it first.")] = False,
) -> dict:
    """Create a new timed multiple-choice test in the teacher's QuizRoom account.

    Returns the test id, the teacher's edit URL (to review, edit and publish) and the
    student link to share with the class. Tests are saved as drafts unless publish=true;
    students can only open a published test.
    """
    with session_scope() as db:
        teacher = _teacher(db, ctx)
        try:
            test = services.create_test(
                db, teacher, title, subject, duration_minutes,
                [q.model_dump() for q in questions], publish=publish,
            )
        except services.ValidationError as e:
            raise ToolError(str(e)) from e
        result = _summary(test, ctx)
    result["next_step"] = (
        "Students can open the student_link now." if publish
        else "Saved as a draft. Open edit_url to review and click Publish; then share student_link."
    )
    return result


@mcp.tool()
def add_questions(
    test_id: Annotated[int, Field(description="Id of an existing test (from create_test or list_tests).")],
    questions: Annotated[list[QuestionInput], Field(min_length=1, max_length=services.MAX_QUESTIONS, description="Questions to append to the end of the test.")],
    ctx: Context,
) -> dict:
    """Append more questions to the end of one of the teacher's existing tests."""
    with session_scope() as db:
        teacher = _teacher(db, ctx)
        try:
            test = services.get_own_test(db, teacher, test_id)
            added = services.add_questions(db, test, [q.model_dump() for q in questions])
        except services.ValidationError as e:
            raise ToolError(str(e)) from e
        result = _summary(test, ctx)
        result["added_question_numbers"] = [q.position for q in added]
    return result


@mcp.tool()
def list_tests(ctx: Context) -> dict:
    """List the teacher's tests (newest first) with question counts, status and how many students have submitted."""
    with session_scope() as db:
        teacher = _teacher(db, ctx)
        for test in teacher.tests:
            attempts.finalize_expired(db, test)
        rows = services.list_tests(db, teacher)
        tests = [{
            **_summary(r["test"], ctx),
            "attempt_count": r["attempt_count"],
            "created_at": _iso(r["test"].created_at),
        } for r in rows]
    return {"teacher": teacher.name, "test_count": len(tests), "tests": tests}


@mcp.tool()
def get_results(
    test_id: Annotated[int, Field(description="Id of the test (from list_tests).")],
    ctx: Context,
) -> dict:
    """Get the class results for one test: every submitted attempt (leaderboard), the average
    score, accuracy for each question (with the most common wrong answer), accuracy per topic,
    and the weakest topics. Use this to answer questions like "which topics did my class
    struggle with?" or "who scored highest?". Percentages are 0-100.
    """
    with session_scope() as db:
        teacher = _teacher(db, ctx)
        try:
            test = services.get_own_test(db, teacher, test_id)
        except services.ValidationError as e:
            raise ToolError(str(e)) from e
        attempts.finalize_expired(db, test)
        results = services.compute_results(test)
        out = {**_summary(test, ctx), **results}
    for row in out["leaderboard"]:
        row["submitted_at"] = _iso(row["submitted_at"])
    if out["attempt_count"] == 0:
        out["note"] = "No student has submitted this test yet."
    return out
