"""Business logic shared by the MCP tools and the web pages.

Plain Python only: validation, creating tests, and results analytics.
"""
import secrets
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.models import Attempt, Question, Teacher, Test

MAX_QUESTIONS = 100
SHARE_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I, easy to read aloud


class ValidationError(Exception):
    """Bad input. The message is safe to show to the teacher (or to Claude)."""


# ---------- links ----------

def base_url(fallback: str = "") -> str:
    return config.BASE_URL or fallback.rstrip("/")


def links(test: Test, fallback_base: str = "") -> dict:
    base = base_url(fallback_base)
    return {
        "edit_url": f"{base}/teacher/tests/{test.id}/edit",
        "results_url": f"{base}/teacher/tests/{test.id}/results",
        "student_link": f"{base}/t/{test.share_code}",
    }


# ---------- validation ----------

def _clean_text(value, field: str, where: str, max_len: int, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{where}: '{field}' must be text.")
    value = value.strip()
    if required and not value:
        raise ValidationError(f"{where}: '{field}' cannot be empty.")
    if len(value) > max_len:
        raise ValidationError(f"{where}: '{field}' is too long (max {max_len} characters).")
    return value


def validate_question(q: dict, number: int) -> dict:
    """Check one question and return a cleaned copy. `number` is 1-based, for error messages."""
    where = f"Question {number}"
    if not isinstance(q, dict):
        raise ValidationError(f"{where}: must be an object with text, options, correct_index, explanation, topic.")
    text = _clean_text(q.get("text"), "text", where, 2000)
    options = q.get("options")
    if not isinstance(options, list) or len(options) != 4:
        got = len(options) if isinstance(options, list) else "none"
        raise ValidationError(f"{where}: 'options' must be a list of exactly 4 answer choices (got {got}).")
    options = [_clean_text(o, f"options[{i}]", where, 500) for i, o in enumerate(options)]
    if len({o.lower() for o in options}) != 4:
        raise ValidationError(f"{where}: the 4 options must all be different.")
    correct = q.get("correct_index")
    if isinstance(correct, bool) or not isinstance(correct, int) or not 0 <= correct <= 3:
        raise ValidationError(
            f"{where}: 'correct_index' must be 0, 1, 2 or 3 (0 = first option), got {correct!r}."
        )
    explanation = _clean_text(q.get("explanation"), "explanation", where, 2000, required=False)
    topic = _clean_text(q.get("topic"), "topic", where, 100, required=False) or "General"
    return {"text": text, "options": options, "correct_index": correct,
            "explanation": explanation, "topic": topic}


def validate_questions(questions, start_number: int = 1) -> list[dict]:
    if not isinstance(questions, list) or not questions:
        raise ValidationError("'questions' must be a non-empty list.")
    return [validate_question(q, start_number + i) for i, q in enumerate(questions)]


def validate_test_fields(title, subject, duration_minutes) -> tuple[str, str, int]:
    title = _clean_text(title, "title", "Test", 200)
    subject = _clean_text(subject, "subject", "Test", 100, required=False)
    if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int) or not 1 <= duration_minutes <= 300:
        raise ValidationError(f"'duration_minutes' must be a whole number from 1 to 300, got {duration_minutes!r}.")
    return title, subject, duration_minutes


# ---------- tests ----------

def new_share_code(db: Session) -> str:
    while True:
        code = "".join(secrets.choice(SHARE_CODE_ALPHABET) for _ in range(6))
        if not db.scalar(select(Test.id).where(Test.share_code == code)):
            return code


def get_teacher_by_key(db: Session, key: str | None) -> Teacher | None:
    if not key:
        return None
    return db.scalar(select(Teacher).where(Teacher.mcp_key == key))


def get_own_test(db: Session, teacher: Teacher, test_id) -> Test:
    """Load a test only if it belongs to this teacher. Same error either way, so we never leak other tests."""
    test = db.get(Test, test_id) if isinstance(test_id, int) and not isinstance(test_id, bool) else None
    if test is None or test.teacher_id != teacher.id:
        raise ValidationError(f"Test {test_id!r} not found in your account. Use list_tests to see your test ids.")
    return test


def create_test(db: Session, teacher: Teacher, title, subject, duration_minutes, questions,
                publish: bool = False) -> Test:
    title, subject, duration_minutes = validate_test_fields(title, subject, duration_minutes)
    cleaned = validate_questions(questions)
    if len(cleaned) > MAX_QUESTIONS:
        raise ValidationError(f"A test can have at most {MAX_QUESTIONS} questions.")
    test = Test(teacher_id=teacher.id, title=title, subject=subject, duration_minutes=duration_minutes,
                share_code=new_share_code(db), is_published=bool(publish))
    test.questions = [Question(position=i + 1, **q) for i, q in enumerate(cleaned)]
    db.add(test)
    db.flush()  # assigns test.id
    return test


def add_questions(db: Session, test: Test, questions) -> list[Question]:
    existing = len(test.questions)
    cleaned = validate_questions(questions, start_number=existing + 1)
    if existing + len(cleaned) > MAX_QUESTIONS:
        raise ValidationError(f"A test can have at most {MAX_QUESTIONS} questions (it already has {existing}).")
    new = [Question(position=existing + i + 1, **q) for i, q in enumerate(cleaned)]
    test.questions.extend(new)
    db.flush()
    return new


def list_tests(db: Session, teacher: Teacher) -> list[dict]:
    """This teacher's tests, newest first, with question and submitted-attempt counts."""
    attempt_counts = dict(db.execute(
        select(Attempt.test_id, func.count(Attempt.id))
        .join(Test, Test.id == Attempt.test_id)
        .where(Test.teacher_id == teacher.id, Attempt.submitted_at.is_not(None))
        .group_by(Attempt.test_id)
    ).all())
    tests = db.scalars(select(Test).where(Test.teacher_id == teacher.id).order_by(Test.created_at.desc(), Test.id.desc()))
    return [{
        "test": t,
        "question_count": len(t.questions),
        "attempt_count": attempt_counts.get(t.id, 0),
    } for t in tests]


# ---------- results analytics ----------

def pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def compute_results(test: Test) -> dict:
    """Everything the results page and get_results need, computed from submitted attempts."""
    attempts = [a for a in test.attempts if a.submitted_at is not None]
    attempts.sort(key=lambda a: (-(a.score or 0), a.submitted_at))

    leaderboard = []
    for rank, a in enumerate(attempts, start=1):
        leaderboard.append({
            "rank": rank,
            "student_name": a.student_name,
            "roll_no": a.roll_no,
            "score": a.score,
            "total": a.total,
            "percent": pct(a.score or 0, a.total or 0),
            "submitted_at": a.submitted_at,
            "attempt_id": a.id,
        })

    # Per question: how many got it right, and which wrong option was most popular.
    q_stats = {q.id: {"answered": 0, "correct": 0, "picks": [0, 0, 0, 0]} for q in test.questions}
    for a in attempts:
        for ans in a.answers:
            s = q_stats.get(ans.question_id)
            if s is None:
                continue  # question was deleted after this attempt
            s["answered"] += 1  # every graded question counts; a blank answer is a wrong answer
            s["correct"] += 1 if ans.is_correct else 0
            if ans.chosen_index is not None and 0 <= ans.chosen_index <= 3:
                s["picks"][ans.chosen_index] += 1

    per_question = []
    topic_totals = defaultdict(lambda: {"answered": 0, "correct": 0, "questions": 0})
    for q in test.questions:
        s = q_stats[q.id]
        wrong_picks = [(n, i) for i, n in enumerate(s["picks"]) if i != q.correct_index and n > 0]
        common_wrong = max(wrong_picks)[1] if wrong_picks else None
        per_question.append({
            "position": q.position,
            "question_id": q.id,
            "text": q.text,
            "topic": q.topic,
            "correct_answer": q.options[q.correct_index],
            "answered": s["answered"],
            "correct": s["correct"],
            "accuracy_percent": pct(s["correct"], s["answered"]),
            "most_common_wrong_answer": q.options[common_wrong] if common_wrong is not None else None,
        })
        t = topic_totals[q.topic]
        t["answered"] += s["answered"]
        t["correct"] += s["correct"]
        t["questions"] += 1

    per_topic = sorted(
        ({"topic": name, "questions": t["questions"], "answered": t["answered"], "correct": t["correct"],
          "accuracy_percent": pct(t["correct"], t["answered"])} for name, t in topic_totals.items()),
        key=lambda r: (r["accuracy_percent"] if r["accuracy_percent"] is not None else 101, r["topic"]),
    )
    # Weakest topics: below 60% accuracy, worst first. If none are below 60%, the lowest one still shows.
    scored_topics = [t for t in per_topic if t["accuracy_percent"] is not None]
    weakest = [t["topic"] for t in scored_topics if t["accuracy_percent"] < 60] or [t["topic"] for t in scored_topics[:1]]

    total_points = sum(a.total or 0 for a in attempts)
    return {
        "attempt_count": len(attempts),
        "average_score": round(sum(a.score or 0 for a in attempts) / len(attempts), 2) if attempts else None,
        "average_percent": pct(sum(a.score or 0 for a in attempts), total_points),
        "highest_percent": max((r["percent"] for r in leaderboard if r["percent"] is not None), default=None),
        "lowest_percent": min((r["percent"] for r in leaderboard if r["percent"] is not None), default=None),
        "leaderboard": leaderboard,
        "per_question": per_question,
        "per_topic": per_topic,
        "weakest_topics": weakest,
    }


# ---------- editor ----------

def test_to_draft(test: Test) -> dict:
    """The shape the editor template renders (from the database, or from a submitted form)."""
    return {
        "title": test.title,
        "subject": test.subject,
        "duration_minutes": test.duration_minutes,
        "questions": [{"id": q.id, "text": q.text, "options": list(q.options), "correct_index": q.correct_index,
                       "explanation": q.explanation, "topic": q.topic} for q in test.questions],
        "new": {"text": "", "options": ["", "", "", ""], "correct_index": 0, "explanation": "", "topic": ""},
    }


def draft_from_form(test: Test, form) -> dict:
    """Read the editor form. Questions come back in the order the teacher sees them."""
    def to_int(value, default=None):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def read_q(prefix: str) -> dict:
        return {
            "text": form.get(f"{prefix}-text", ""),
            "options": [form.get(f"{prefix}-opt{i}", "") for i in range(4)],
            "correct_index": to_int(form.get(f"{prefix}-correct"), -1),
            "explanation": form.get(f"{prefix}-explanation", ""),
            "topic": form.get(f"{prefix}-topic", ""),
        }

    by_id = {q.id: q for q in test.questions}
    questions = [{"id": q.id, **read_q(f"q{q.id}")} for q in test.questions]
    # Keep the order of the form (ids listed in the hidden "order" field), ignoring unknown ids.
    order = [to_int(x) for x in str(form.get("order", "")).split(",")]
    order = [i for i in order if i in by_id]
    if sorted(order) == sorted(by_id):
        rank = {qid: n for n, qid in enumerate(order)}
        questions.sort(key=lambda q: rank[q["id"]])
    return {
        "title": form.get("title", ""),
        "subject": form.get("subject", ""),
        "duration_minutes": to_int(form.get("duration_minutes"), form.get("duration_minutes")),
        "questions": questions,
        "new": read_q("new"),
    }


def _new_is_blank(new: dict) -> bool:
    return not new["text"].strip() and not any(o.strip() for o in new["options"]) \
        and not new["explanation"].strip() and not new["topic"].strip()


def apply_editor(db: Session, test: Test, draft: dict, action: str) -> str:
    """Validate the whole form, save it, then do the button's action.

    Nothing is written unless everything is valid (raises ValidationError).
    action: "save", "publish", "unpublish", "up:<id>", "down:<id>", "delete:<id>".
    Returns a short message for the teacher.
    """
    verb, _, target = action.partition(":")
    target_id = int(target) if target.isdigit() else None
    if verb in ("up", "down", "delete") and target_id not in {q["id"] for q in draft["questions"]}:
        raise ValidationError("That question no longer exists. Reload the page.")

    title, subject, duration = validate_test_fields(draft["title"], draft["subject"], draft["duration_minutes"])

    # Validate every question that will remain (a question being deleted may be half-edited: skip it).
    keep = [q for q in draft["questions"] if not (verb == "delete" and q["id"] == target_id)]
    cleaned = {}
    for n, q in enumerate(keep, start=1):
        cleaned[q["id"]] = validate_question(q, n)
    new_q = None
    if not _new_is_blank(draft["new"]):
        new_q = validate_question(draft["new"], len(keep) + 1)
        if len(keep) + 1 > MAX_QUESTIONS:
            raise ValidationError(f"A test can have at most {MAX_QUESTIONS} questions.")

    order = [q["id"] for q in keep]
    if verb in ("up", "down"):
        i = order.index(target_id)
        j = i - 1 if verb == "up" else i + 1
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]

    if verb == "publish" and not (order or new_q):
        raise ValidationError("Add at least one question before publishing.")

    # --- everything is valid: write it ---
    test.title, test.subject, test.duration_minutes = title, subject, duration
    by_id = {q.id: q for q in test.questions}
    if verb == "delete":
        doomed = by_id.pop(target_id)
        test.questions.remove(doomed)
        db.delete(doomed)
    for position, qid in enumerate(order, start=1):
        q = by_id[qid]
        for field, value in cleaned[qid].items():
            setattr(q, field, value)
        q.position = position
    if new_q:
        test.questions.append(Question(position=len(order) + 1, **new_q))
    if verb == "publish":
        test.is_published = True
    elif verb == "unpublish":
        test.is_published = False
    db.flush()
    test.questions.sort(key=lambda q: q.position)

    return {
        "publish": "Saved and published. Students can now open the link.",
        "unpublish": "Saved. The test is now a draft; students cannot open it.",
        "delete": "Question deleted.",
        "up": "Question moved up.",
        "down": "Question moved down.",
    }.get(verb, "Question added and changes saved." if new_q else "Changes saved.")
