"""Student attempts: start, save answers, submit, and finalize. The SERVER owns the clock.

Rules:
- The deadline is fixed when the student starts: started_at + duration.
- Each answer the student picks is saved to the server right away (autosave).
- The server refuses answers that arrive after the deadline (+ a few seconds of grace).
- When time is up, the attempt is graded with the answers saved before the deadline,
  even if the student closed the tab and never pressed Submit.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.grading import grade, is_within_deadline
from app.models import Answer, Attempt, Test, utcnow
from app.services import ValidationError


def aware(dt: datetime) -> datetime:
    """SQLite gives back naive datetimes; treat them as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def seconds_left(attempt: Attempt, now: datetime) -> int:
    return max(0, int((aware(attempt.deadline) - now).total_seconds()))


def is_open(attempt: Attempt, now: datetime) -> bool:
    return attempt.submitted_at is None and is_within_deadline(aware(attempt.deadline), now)


def latest_attempt_for_roll(db: Session, test: Test, roll_no: str) -> Attempt | None:
    return db.scalar(select(Attempt).where(Attempt.test_id == test.id, Attempt.roll_no == roll_no)
                     .order_by(Attempt.id.desc()))


def start_attempt(db: Session, test: Test, student_name: str, roll_no: str, now: datetime | None = None) -> Attempt:
    now = now or utcnow()
    name = (student_name or "").strip()
    roll = (roll_no or "").strip()
    if not name or not roll:
        raise ValidationError("Please enter your name and roll number.")
    if len(name) > 120 or len(roll) > 50:
        raise ValidationError("Name or roll number is too long.")
    if not test.is_published:
        raise ValidationError("This test is not open right now.")
    if not test.questions:
        raise ValidationError("This test has no questions yet.")
    attempt = Attempt(test_id=test.id, student_name=name, roll_no=roll, started_at=now,
                      deadline=now + timedelta(minutes=test.duration_minutes))
    db.add(attempt)
    db.flush()
    return attempt


def save_answer(db: Session, attempt: Attempt, question_id: int, chosen_index: int | None,
                now: datetime | None = None) -> None:
    """Autosave one pick. Raises ValidationError if time is up or the question is not in this test."""
    now = now or utcnow()
    if not is_open(attempt, now):
        raise ValidationError("Time is up. This answer was not saved.")
    if question_id not in {q.id for q in attempt.test.questions}:
        raise ValidationError("Unknown question.")
    if chosen_index is not None and not (isinstance(chosen_index, int) and 0 <= chosen_index <= 3):
        raise ValidationError("Invalid option.")
    existing = next((a for a in attempt.answers if a.question_id == question_id), None)
    if existing:
        existing.chosen_index = chosen_index
    else:
        attempt.answers.append(Answer(question_id=question_id, chosen_index=chosen_index))
    db.flush()


def finalize(db: Session, attempt: Attempt, now: datetime | None = None) -> None:
    """Grade the attempt from its saved answers and mark it submitted. Safe to call twice."""
    if attempt.submitted_at is not None:
        return
    now = now or utcnow()
    saved = {a.question_id: a.chosen_index for a in attempt.answers}
    score, rows = grade(attempt.test.questions, saved)
    # One graded Answer row per question (blanks included): update saved rows, add missing ones.
    by_qid = {a.question_id: a for a in attempt.answers}
    for r in rows:
        if r["question_id"] in by_qid:
            by_qid[r["question_id"]].chosen_index = r["chosen_index"]
            by_qid[r["question_id"]].is_correct = r["is_correct"]
        else:
            attempt.answers.append(Answer(**r))
    attempt.score = score
    attempt.total = len(rows)
    # A late (auto) submit is recorded at the deadline, never later.
    attempt.submitted_at = min(now, aware(attempt.deadline))
    db.flush()


def submit(db: Session, attempt: Attempt, picks: dict[int, int | None], now: datetime | None = None) -> bool:
    """Final submit. Returns True if the picks in the form were on time and counted.

    If the form arrives too late, its picks are ignored and only answers saved
    before the deadline are graded.
    """
    now = now or utcnow()
    if attempt.submitted_at is not None:
        return False
    on_time = is_open(attempt, now)
    if on_time:
        for qid, pick in picks.items():
            if pick is None:
                continue  # radio buttons cannot be un-picked: a missing value never erases a saved answer
            try:
                save_answer(db, attempt, qid, pick, now)
            except ValidationError:
                pass  # ignore unknown question ids / bad values
    finalize(db, attempt, now)
    return on_time


def finalize_expired(db: Session, test: Test, now: datetime | None = None) -> int:
    """Grade attempts whose time ran out without a submit (student closed the tab)."""
    now = now or utcnow()
    count = 0
    for attempt in test.attempts:
        if attempt.submitted_at is None and not is_within_deadline(aware(attempt.deadline), now):
            finalize(db, attempt, now)
            count += 1
    return count
