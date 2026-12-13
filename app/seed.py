"""Create tables and the demo data reviewers see on first login."""
import logging
from datetime import timedelta

from sqlalchemy import select

from app import config
from app.db import Base, engine, session_scope
from app.grading import grade
from app.models import Answer, Attempt, Question, Teacher, Test, utcnow
from app.security import hash_password
from app.services import new_share_code

log = logging.getLogger("quizroom.seed")

SAMPLE_QUESTIONS = [
    ("Which law says the angle of incidence equals the angle of reflection?",
     ["First law of reflection", "Second law of reflection", "Snell's law", "Newton's third law"], 1,
     "The second law of reflection states that the angle of incidence is equal to the angle of reflection.",
     "Reflection"),
    ("The image formed by a plane mirror is:",
     ["Real and inverted", "Virtual and erect", "Real and erect", "Virtual and inverted"], 1,
     "A plane mirror forms a virtual, erect image of the same size as the object.",
     "Reflection"),
    ("When light goes from air into glass, it:",
     ["Bends away from the normal", "Bends towards the normal", "Does not bend", "Is fully reflected"], 1,
     "Glass is optically denser than air, so light slows down and bends towards the normal.",
     "Refraction"),
    ("A pencil in a glass of water looks bent because of:",
     ["Reflection", "Dispersion", "Refraction", "Scattering"], 2,
     "Light from the pencil bends as it leaves water and enters air, so the pencil appears bent.",
     "Refraction"),
    ("Splitting of white light into seven colours is called:",
     ["Dispersion", "Reflection", "Diffraction", "Absorption"], 0,
     "A prism disperses white light into its seven constituent colours (VIBGYOR).",
     "Dispersion"),
    ("Which part of the eye controls how much light enters it?",
     ["Retina", "Cornea", "Lens", "Iris (pupil)"], 3,
     "The iris changes the size of the pupil to control the amount of light entering the eye.",
     "Human Eye"),
]

# Sample students and the option each one picked for questions 1-6 (None = left blank).
SAMPLE_ATTEMPTS = [
    ("Aarav Sharma (sample)", "8A-01", [1, 1, 1, 2, 0, 3]),
    ("Diya Patel (sample)", "8A-02", [1, 1, 0, 2, 0, 0]),
    ("Kabir Singh (sample)", "8A-03", [0, 1, 0, 0, 0, 3]),
    ("Meera Iyer (sample)", "8A-04", [1, 0, 1, 1, None, 3]),
]


def create_sample_test(db, teacher: Teacher) -> Test:
    test = Test(teacher_id=teacher.id, title="Class 8 Science - Light (sample)", subject="Science",
                duration_minutes=10, share_code=new_share_code(db), is_published=True)
    test.questions = [
        Question(position=i + 1, text=t, options=o, correct_index=c, explanation=e, topic=tp)
        for i, (t, o, c, e, tp) in enumerate(SAMPLE_QUESTIONS)
    ]
    db.add(test)
    db.flush()

    now = utcnow()
    for n, (name, roll, picks) in enumerate(SAMPLE_ATTEMPTS):
        started = now - timedelta(hours=2, minutes=10 * n)
        chosen = {q.id: p for q, p in zip(test.questions, picks)}
        score, rows = grade(test.questions, chosen)
        attempt = Attempt(test_id=test.id, student_name=name, roll_no=roll, started_at=started,
                          deadline=started + timedelta(minutes=test.duration_minutes),
                          submitted_at=started + timedelta(minutes=6), score=score, total=len(rows))
        attempt.answers = [Answer(**r) for r in rows]
        db.add(attempt)
    return test


def seed() -> None:
    Base.metadata.create_all(engine)
    if not config.DEMO_EMAIL or not config.DEMO_PASSWORD:
        log.warning("DEMO_EMAIL / DEMO_PASSWORD not set: skipping demo teacher.")
        return
    with session_scope() as db:
        teacher = db.scalar(select(Teacher).where(Teacher.email == config.DEMO_EMAIL))
        if teacher is None:
            teacher = Teacher(name=config.DEMO_NAME, email=config.DEMO_EMAIL,
                              password_hash=hash_password(config.DEMO_PASSWORD))
            if config.DEMO_MCP_KEY:
                teacher.mcp_key = config.DEMO_MCP_KEY
            db.add(teacher)
            db.flush()
            create_sample_test(db, teacher)
            log.info("Created demo teacher %s with a sample test.", config.DEMO_EMAIL)
        elif config.DEMO_MCP_KEY and teacher.mcp_key != config.DEMO_MCP_KEY:
            teacher.mcp_key = config.DEMO_MCP_KEY
