"""Student pages (no login): join a test, take it against a server-side clock, see the result."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import attempts, config, services
from app.db import get_db
from app.models import Attempt, Test, utcnow
from app.web import check_csrf, flash, render

router = APIRouter()

# Attempt links carry the attempt id signed with SECRET_KEY, so students cannot
# open someone else's attempt by changing a number in the URL.
_signer = URLSafeSerializer(config.SECRET_KEY, salt="quizroom-attempt")


def attempt_token(attempt: Attempt) -> str:
    return _signer.dumps(attempt.id)


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def not_open(request: Request):
    return render(request, "error.html", status_code=404, title="Test not available",
                  message="This test link is wrong, or the teacher has not opened the test yet. Check with your teacher.")


def load_test(db: Session, code: str) -> Test | None:
    test = db.scalar(select(Test).where(Test.share_code == code.upper()))
    return test if test and test.is_published else None


def load_attempt(db: Session, code: str, token: str) -> Attempt | None:
    try:
        attempt_id = _signer.loads(token)
    except BadSignature:
        return None
    attempt = db.get(Attempt, attempt_id)
    if attempt is None or attempt.test.share_code != code.upper():
        return None
    return attempt


def attempt_url(attempt: Attempt, suffix: str = "") -> str:
    return f"/t/{attempt.test.share_code}/a/{attempt_token(attempt)}{suffix}"


# ---------- join ----------

@router.get("/t/{code}")
def join_page(code: str, request: Request, db: Session = Depends(get_db)):
    test = load_test(db, code)
    if test is None:
        return not_open(request)
    return render(request, "student_join.html", test=test, name="", roll_no="", error=None)


@router.post("/t/{code}/start", dependencies=[Depends(check_csrf)])
async def start(code: str, request: Request, db: Session = Depends(get_db)):
    test = load_test(db, code)
    if test is None:
        return not_open(request)
    form = await request.form()
    name, roll = str(form.get("student_name", "")).strip(), str(form.get("roll_no", "")).strip()

    def again(error):
        return render(request, "student_join.html", status_code=400, test=test, name=name, roll_no=roll, error=error)

    now = utcnow()
    mine = request.session.get("my_attempts", [])
    existing = attempts.latest_attempt_for_roll(db, test, roll) if roll else None
    if existing is not None:
        if attempts.is_open(existing, now):
            if existing.id in mine:  # same browser: resume (e.g. after a refresh)
                return redirect(attempt_url(existing))
            return again(f"Roll number {roll} has already started this test on another device. "
                         "Ask your teacher if this is a mistake.")
        attempts.finalize(db, existing, now)
        db.commit()
        return again(f"Roll number {roll} has already submitted this test.")
    try:
        attempt = attempts.start_attempt(db, test, name, roll, now)
        db.commit()
    except services.ValidationError as e:
        db.rollback()
        return again(str(e))
    request.session["my_attempts"] = (mine + [attempt.id])[-20:]
    return redirect(attempt_url(attempt))


# ---------- take the test ----------

@router.get("/t/{code}/a/{token}")
def take_page(code: str, token: str, request: Request, db: Session = Depends(get_db)):
    attempt = load_attempt(db, code, token)
    if attempt is None:
        return not_open(request)
    now = utcnow()
    if not attempts.is_open(attempt, now):
        if attempt.submitted_at is None:
            attempts.finalize(db, attempt, now)
            db.commit()
            flash(request, "Time is up. Your saved answers were submitted automatically.", "warn")
        return redirect(attempt_url(attempt, "/result"))
    saved = {a.question_id: a.chosen_index for a in attempt.answers}
    return render(request, "student_take.html", attempt=attempt, test=attempt.test, saved=saved,
                  seconds_left=attempts.seconds_left(attempt, now), base=attempt_url(attempt))


@router.post("/t/{code}/a/{token}/save", dependencies=[Depends(check_csrf)])
async def save(code: str, token: str, request: Request, db: Session = Depends(get_db)):
    attempt = load_attempt(db, code, token)
    if attempt is None:
        return JSONResponse({"ok": False, "error": "Attempt not found."}, status_code=404)
    form = await request.form()
    try:
        question_id = int(form.get("question_id", ""))
        chosen = form.get("chosen_index", "")
        chosen_index = int(chosen) if chosen != "" else None
    except ValueError:
        return JSONResponse({"ok": False, "error": "Bad request."}, status_code=400)
    try:
        attempts.save_answer(db, attempt, question_id, chosen_index)
        db.commit()
    except services.ValidationError as e:
        db.rollback()
        return JSONResponse({"ok": False, "error": str(e)}, status_code=409)
    return {"ok": True, "seconds_left": attempts.seconds_left(attempt, utcnow())}


@router.post("/t/{code}/a/{token}/submit", dependencies=[Depends(check_csrf)])
async def submit(code: str, token: str, request: Request, db: Session = Depends(get_db)):
    attempt = load_attempt(db, code, token)
    if attempt is None:
        return not_open(request)
    form = await request.form()
    picks = {}
    for q in attempt.test.questions:
        value = form.get(f"q{q.id}")
        picks[q.id] = int(value) if value in ("0", "1", "2", "3") else None
    if attempt.submitted_at is None:
        on_time = attempts.submit(db, attempt, picks)
        db.commit()
        if not on_time:
            flash(request, "Time was up before this submit arrived, so only answers saved before the deadline were graded.", "warn")
    return redirect(attempt_url(attempt, "/result"))


# ---------- result ----------

@router.get("/t/{code}/a/{token}/result")
def result_page(code: str, token: str, request: Request, db: Session = Depends(get_db)):
    attempt = load_attempt(db, code, token)
    if attempt is None:
        return not_open(request)
    if attempt.submitted_at is None:
        return redirect(attempt_url(attempt))
    answers = {a.question_id: a for a in attempt.answers}
    # Only questions that were part of this attempt (the teacher may have edited the test since).
    rows = [{"q": q, "answer": answers[q.id]} for q in attempt.test.questions if q.id in answers]
    return render(request, "student_result.html", attempt=attempt, test=attempt.test, rows=rows,
                  percent=services.pct(attempt.score or 0, attempt.total or 0))
