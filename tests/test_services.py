import pytest
from sqlalchemy import select

from app import services
from app.db import session_scope
from app.models import Teacher
from app.models import Test as TestModel
from app.security import hash_password, verify_password


def q(text="What is 2+2?", options=None, correct=1, topic="Maths"):
    return {"text": text, "options": options or ["3", "4", "5", "6"], "correct_index": correct,
            "explanation": "2+2=4", "topic": topic}


def demo(db):
    return db.scalar(select(Teacher).where(Teacher.email == "demo@test.local"))


def test_seed_creates_demo_teacher_and_sample_test():
    with session_scope() as db:
        teacher = demo(db)
        assert teacher.mcp_key == "demo-key"
        assert verify_password("demo-pass", teacher.password_hash)
        assert len(teacher.tests) == 1 and teacher.tests[0].is_published


@pytest.mark.parametrize("bad, message", [
    (q(options=["a", "b", "c"]), "exactly 4"),
    (q(correct=4), "correct_index"),
    (q(options=["a", "a", "b", "c"]), "different"),
    (q(text="   "), "cannot be empty"),
])
def test_bad_questions_are_rejected(bad, message):
    with session_scope() as db:
        with pytest.raises(services.ValidationError, match=message):
            services.create_test(db, demo(db), "Quiz", "Maths", 10, [q(), bad])


def test_error_says_which_question():
    with pytest.raises(services.ValidationError, match="Question 2"):
        services.validate_questions([q(), q(correct=9)])


def test_create_and_add_questions_keep_order():
    with session_scope() as db:
        test = services.create_test(db, demo(db), "Quiz", "Maths", 10, [q("A?"), q("B?")])
        services.add_questions(db, test, [q("C?")])
        assert [x.position for x in test.questions] == [1, 2, 3]
        assert not test.is_published  # drafts by default


def test_teacher_cannot_see_another_teachers_test():
    with session_scope() as db:
        other = Teacher(name="Other", email="o@test.local", password_hash=hash_password("x"))
        db.add(other)
        db.flush()
        sample = db.scalar(select(TestModel))
        with pytest.raises(services.ValidationError, match="not found"):
            services.get_own_test(db, other, sample.id)
        assert services.list_tests(db, other) == []


def test_results_for_sample_test():
    with session_scope() as db:
        results = services.compute_results(db.scalar(select(TestModel)))
    assert results["attempt_count"] == 4
    assert results["leaderboard"][0]["score"] == 6  # Aarav got all 6 right
    by_topic = {t["topic"]: t["accuracy_percent"] for t in results["per_topic"]}
    assert by_topic["Refraction"] == 50.0
    assert results["weakest_topics"] == ["Refraction"]
