"""Grading and deadline rules. Plain code, no AI."""
from datetime import datetime, timedelta

# Allow a few seconds after the deadline for slow networks / the auto-submit request in flight.
GRACE_SECONDS = 15


def is_within_deadline(deadline: datetime, now: datetime, grace_seconds: int = GRACE_SECONDS) -> bool:
    return now <= deadline + timedelta(seconds=grace_seconds)


def grade(questions, chosen: dict[int, int | None]) -> tuple[int, list[dict]]:
    """Grade one attempt.

    questions: Question rows (need .id and .correct_index).
    chosen: {question_id: chosen option index 0-3, or None if left blank}.
    Returns (score, [{"question_id", "chosen_index", "is_correct"}, ...]).
    Anything that is not a valid option index counts as blank.
    """
    rows = []
    for q in questions:
        pick = chosen.get(q.id)
        if isinstance(pick, bool) or not isinstance(pick, int) or not 0 <= pick <= 3:
            pick = None
        rows.append({"question_id": q.id, "chosen_index": pick, "is_correct": pick == q.correct_index})
    return sum(r["is_correct"] for r in rows), rows
