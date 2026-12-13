"""Shared helpers for the web pages: templates, login sessions, CSRF protection."""
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.models import Teacher

templates = Jinja2Templates(directory=str(config.APP_DIR / "templates"))
LOCAL_TZ = ZoneInfo(config.TIMEZONE)


def local_time(dt: datetime | None, fmt: str = "%d %b %Y, %I:%M %p") -> str:
    """Show times in the teacher's timezone (default India). SQLite returns naive UTC times."""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ).strftime(fmt)


templates.env.filters["local_time"] = local_time


# ---------- CSRF ----------
# Every form carries a random token that also lives in the user's signed session cookie.
# A malicious site can make the browser POST to us, but it cannot read the token, so the POST is refused.

def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


templates.env.globals["csrf_token"] = csrf_token


class CSRFError(Exception):
    pass


async def check_csrf(request: Request) -> None:
    form = await request.form()
    sent = form.get("csrf_token", "")
    expected = request.session.get("csrf", "")
    if not expected or not secrets.compare_digest(str(sent), expected):
        raise CSRFError()


# ---------- login ----------

class LoginRequired(Exception):
    pass


def current_teacher(request: Request, db: Session = Depends(get_db)) -> Teacher:
    teacher_id = request.session.get("teacher_id")
    teacher = db.get(Teacher, teacher_id) if teacher_id else None
    if teacher is None:
        raise LoginRequired()
    return teacher


def render(request: Request, template_name: str, status_code: int = 200, **context):
    return templates.TemplateResponse(request, template_name, context, status_code=status_code)


def flash(request: Request, message: str, kind: str = "ok") -> None:
    """Store a one-time message shown on the next page."""
    request.session["flash"] = {"message": message, "kind": kind}


def pop_flash(request: Request):
    if "session" not in request.scope:  # e.g. the 500 page, rendered outside the session middleware
        return None
    return request.session.pop("flash", None)


templates.env.globals["pop_flash"] = pop_flash
