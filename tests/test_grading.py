from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.grading import grade, is_within_deadline

QUESTIONS = [SimpleNamespace(id=1, correct_index=0),
             SimpleNamespace(id=2, correct_index=3),
             SimpleNamespace(id=3, correct_index=2)]


def test_all_correct():
    score, rows = grade(QUESTIONS, {1: 0, 2: 3, 3: 2})
    assert score == 3
    assert all(r["is_correct"] for r in rows)


def test_wrong_and_blank_answers_score_zero():
    score, rows = grade(QUESTIONS, {1: 1, 2: None})  # q3 missing entirely
    assert score == 0
    assert [r["chosen_index"] for r in rows] == [1, None, None]


def test_invalid_choices_count_as_blank():
    score, rows = grade(QUESTIONS, {1: 7, 2: -1, 3: True})
    assert score == 0
    assert all(r["chosen_index"] is None for r in rows)


def test_deadline_check():
    deadline = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    assert is_within_deadline(deadline, deadline - timedelta(minutes=1))
    assert is_within_deadline(deadline, deadline + timedelta(seconds=10))  # inside grace period
    assert not is_within_deadline(deadline, deadline + timedelta(seconds=16))
    assert not is_within_deadline(deadline, deadline + timedelta(hours=1))
