"""Server-side deadline enforcement and grading of a whole attempt."""
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import attempts
from app.db import session_scope
from app.main import app
from app.models import Attempt, utcnow
from app.models import Test as TestModel
from app.services import ValidationError


def sample(db):
    return db.scalar(select(TestModel))


def test_answers_saved_in_time_are_graded():
    now = utcnow()
    with session_scope() as db:
        test = sample(db)
        a = attempts.start_attempt(db, test, "Ravi", "R1", now)
        q1, q2 = test.questions[0], test.questions[1]
        attempts.save_answer(db, a, q1.id, q1.correct_index, now + timedelta(minutes=1))
        attempts.save_answer(db, a, q2.id, (q2.correct_index + 1) % 4, now + timedelta(minutes=2))
        on_time = attempts.submit(db, a, {}, now + timedelta(minutes=3))
        assert on_time and a.score == 1 and a.total == len(test.questions)
        assert len(a.answers) == len(test.questions)  # blanks are recorded too


def test_server_refuses_answers_after_deadline():
    now = utcnow()
    with session_scope() as db:
        test = sample(db)  # 10 minute test
        a = attempts.start_attempt(db, test, "Ravi", "R1", now)
        with pytest.raises(ValidationError, match="Time is up"):
            attempts.save_answer(db, a, test.questions[0].id, 0, now + timedelta(minutes=11))


def test_late_submit_ignores_form_answers():
    now = utcnow()
    with session_scope() as db:
        test = sample(db)
        a = attempts.start_attempt(db, test, "Ravi", "R1", now)
        q1 = test.questions[0]
        attempts.save_answer(db, a, q1.id, q1.correct_index, now + timedelta(minutes=5))
        # A tampered browser submits "all correct" 20 minutes later.
        all_right = {q.id: q.correct_index for q in test.questions}
        on_time = attempts.submit(db, a, all_right, now + timedelta(minutes=30))
        assert not on_time
        assert a.score == 1  # only the answer saved before the deadline counts
        assert attempts.aware(a.submitted_at) == attempts.aware(a.deadline)


def test_abandoned_attempt_is_graded_after_deadline():
    now = utcnow() - timedelta(hours=1)
    with session_scope() as db:
        test = sample(db)
        a = attempts.start_attempt(db, test, "Ravi", "R1", now)
        q1 = test.questions[0]
        attempts.save_answer(db, a, q1.id, q1.correct_index, now + timedelta(minutes=1))
        assert attempts.finalize_expired(db, test) == 1
        assert a.submitted_at is not None and a.score == 1


def test_unpublished_test_cannot_be_started():
    with session_scope() as db:
        test = sample(db)
        test.is_published = False
        with pytest.raises(ValidationError, match="not open"):
            attempts.start_attempt(db, test, "Ravi", "R1")


# ---------- the same flow through the web pages ----------

def csrf(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def test_student_web_flow():
    client = TestClient(app, base_url="https://quizroom.test")
    with session_scope() as db:
        test = sample(db)
        code, questions = test.share_code, [(q.id, q.correct_index) for q in test.questions]

    join = client.get(f"/t/{code}")
    assert join.status_code == 200 and "Start test" in join.text
    r = client.post(f"/t/{code}/start", data={"student_name": "Ravi", "roll_no": "R9", "csrf_token": csrf(join.text)},
                    follow_redirects=False)
    take_url = r.headers["location"]
    take = client.get(take_url)
    assert "Submit test" in take.text
    token = csrf(take.text)

    # autosave one answer, then submit the rest from the form
    (q1, c1), (q2, c2) = questions[0], questions[1]
    assert client.post(f"{take_url}/save", data={"csrf_token": token, "question_id": q1, "chosen_index": c1}).json()["ok"]
    result = client.post(f"{take_url}/submit", data={"csrf_token": token, f"q{q2}": str(c2)})
    assert "you scored" in result.text
    assert re.search(r"class=\"bigscore\">2 <span>/ 6", result.text)

    # same roll number cannot start again
    join = client.get(f"/t/{code}")
    again = client.post(f"/t/{code}/start", data={"student_name": "Ravi", "roll_no": "R9", "csrf_token": csrf(join.text)})
    assert again.status_code == 400 and "already submitted" in again.text

    # a tampered attempt link is refused
    assert client.get(take_url + "x").status_code == 404


def test_draft_test_link_is_closed():
    client = TestClient(app)
    with session_scope() as db:
        test = sample(db)
        test.is_published = False
        code = test.share_code
    assert client.get(f"/t/{code}").status_code == 404
