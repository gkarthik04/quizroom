"""Teacher pages: login, dashboard, test editor, results."""
import time
from collections import defaultdict, deque
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import attempts, services
from app.db import get_db
from app.models import Teacher, utcnow
from app.routes_student import attempt_url
from app.security import verify_password
from app.web import check_csrf, current_teacher, flash, render

router = APIRouter()


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)  # 303 = after a POST, GET the new page


def own_test_or_404(db: Session, teacher: Teacher, test_id: int):
    try:
        return services.get_own_test(db, teacher, test_id)
    except services.ValidationError:
        return None


# ---------- login ----------

# Simple brute-force guard: max 10 failed logins per IP in 15 minutes (kept in memory).
MAX_FAILS, WINDOW_SECONDS = 10, 15 * 60
_failed_logins: dict[str, deque] = defaultdict(deque)


def _too_many_failures(ip: str) -> bool:
    fails = _failed_logins[ip]
    while fails and fails[0] < time.monotonic() - WINDOW_SECONDS:
        fails.popleft()
    return len(fails) >= MAX_FAILS

@router.get("/login")
def login_page(request: Request):
    if request.session.get("teacher_id"):
        return redirect("/teacher")
    return render(request, "login.html", email="", error=None)


@router.post("/login", dependencies=[Depends(check_csrf)])
async def login(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    ip = request.client.host if request.client else "unknown"
    if _too_many_failures(ip):
        return render(request, "login.html", status_code=429, email=email,
                      error="Too many failed attempts. Please wait 15 minutes and try again.")
    teacher = db.scalar(select(Teacher).where(Teacher.email == email))
    if teacher is None or not verify_password(password, teacher.password_hash):
        _failed_logins[ip].append(time.monotonic())
        return render(request, "login.html", status_code=401, email=email, error="Wrong email or password.")
    request.session.clear()  # fresh session on login
    request.session["teacher_id"] = teacher.id
    return redirect("/teacher")


@router.post("/logout", dependencies=[Depends(check_csrf)])
def logout(request: Request):
    request.session.clear()
    return redirect("/")


# ---------- dashboard ----------

@router.get("/teacher")
def dashboard(request: Request, teacher: Teacher = Depends(current_teacher), db: Session = Depends(get_db)):
    base = services.base_url(str(request.base_url))
    for test in teacher.tests:  # grade attempts whose time ran out without a submit
        attempts.finalize_expired(db, test)
    db.commit()
    rows = services.list_tests(db, teacher)
    for r in rows:
        r.update(services.links(r["test"], str(request.base_url)))
    return render(request, "dashboard.html", teacher=teacher, rows=rows,
                  mcp_url=f"{base}/mcp?key={teacher.mcp_key}")


# ---------- editor ----------

@router.get("/teacher/tests/{test_id}/edit")
def edit_page(test_id: int, request: Request, teacher: Teacher = Depends(current_teacher),
              db: Session = Depends(get_db)):
    test = own_test_or_404(db, teacher, test_id)
    if test is None:
        return render(request, "error.html", status_code=404, title="Test not found",
                      message="This test does not exist or belongs to another teacher.")
    return _editor(request, db, test, services.test_to_draft(test), error=None)


@router.post("/teacher/tests/{test_id}/edit", dependencies=[Depends(check_csrf)])
async def edit_save(test_id: int, request: Request, teacher: Teacher = Depends(current_teacher),
                    db: Session = Depends(get_db)):
    test = own_test_or_404(db, teacher, test_id)
    if test is None:
        return render(request, "error.html", status_code=404, title="Test not found",
                      message="This test does not exist or belongs to another teacher.")
    form = await request.form()
    draft = services.draft_from_form(test, form)
    action = str(form.get("action", "save"))
    try:
        message = services.apply_editor(db, test, draft, action)
        db.commit()
    except services.ValidationError as e:
        db.rollback()
        # Show the form again with what the teacher typed, so nothing is lost.
        return _editor(request, db, test, draft, error=str(e), status_code=400)
    flash(request, message)
    anchor = ""
    verb, _, target = action.partition(":")
    if verb in ("up", "down") and target.isdigit():
        anchor = f"#q{target}"
    return redirect(f"/teacher/tests/{test.id}/edit{anchor}")


@router.post("/teacher/tests/{test_id}/delete", dependencies=[Depends(check_csrf)])
def delete_test(test_id: int, request: Request, teacher: Teacher = Depends(current_teacher),
                db: Session = Depends(get_db)):
    test = own_test_or_404(db, teacher, test_id)
    if test is not None:
        title = test.title
        db.delete(test)
        db.commit()
        flash(request, f"Deleted “{title}”.")
    return redirect("/teacher")


def _editor(request, db, test, draft, error, status_code=200):
    attempt_count = sum(1 for a in test.attempts if a.submitted_at is not None)
    return render(request, "editor.html", status_code=status_code, test=test, draft=draft, error=error,
                  attempt_count=attempt_count, **services.links(test, str(request.base_url)))


# ---------- results ----------

@router.get("/teacher/tests/{test_id}/results")
def results_page(test_id: int, request: Request, teacher: Teacher = Depends(current_teacher),
                 db: Session = Depends(get_db)):
    test = own_test_or_404(db, teacher, test_id)
    if test is None:
        return render(request, "error.html", status_code=404, title="Test not found",
                      message="This test does not exist or belongs to another teacher.")
    now = utcnow()
    attempts.finalize_expired(db, test, now)  # grade attempts whose time ran out
    db.commit()
    results = services.compute_results(test)
    by_id = {a.id: a for a in test.attempts}
    for row in results["leaderboard"]:
        row["answers_url"] = attempt_url(by_id[row["attempt_id"]], "/result")
    in_progress = sum(1 for a in test.attempts if a.submitted_at is None)
    return render(request, "results.html", test=test, r=results, in_progress=in_progress,
                  **services.links(test, str(request.base_url)))
