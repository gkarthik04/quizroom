"""QuizRoom web app: FastAPI web pages + the MCP server at /mcp, in one process."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import config
from app.mcp_server import mcp
from app.routes_student import router as student_router
from app.routes_teacher import router as teacher_router
from app.seed import seed
from app.web import CSRFError, LoginRequired, render

# Build the MCP Starlette app. stateless_http=True: every request stands alone,
# so restarts/redeploys never break Claude's connection. json_response=True:
# plain JSON replies instead of an event stream (simpler, works with claude.ai).
# host="0.0.0.0": we are a public server, so skip the localhost-only host check.
mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    host="0.0.0.0",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed()  # create tables + demo teacher and sample test (safe to run on every start)
    # The MCP session manager must run for the whole life of the app.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="QuizRoom", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

# Login sessions live in a signed cookie (signed with SECRET_KEY, so it cannot be forged).
app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    session_cookie="quizroom_session",
    same_site="lax",
    https_only=config.BASE_URL.startswith("https://"),
    max_age=14 * 24 * 3600,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Attempt links contain a secret token: never send our URLs to other sites as a Referer.
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


app.mount("/static", StaticFiles(directory=str(config.APP_DIR / "static")), name="static")
app.include_router(teacher_router)
app.include_router(student_router)


@app.exception_handler(LoginRequired)
def login_required(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(CSRFError)
def csrf_failed(request: Request, exc: CSRFError):
    return render(request, "error.html", status_code=400, title="Page expired",
                  message="This form was open too long or came from another site. Go back, reload the page and try again.")


@app.exception_handler(StarletteHTTPException)
def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return render(request, "error.html", status_code=404, title="Page not found",
                      message="We couldn't find that page. Check the link and try again.")
    return render(request, "error.html", status_code=exc.status_code, title="Something went wrong",
                  message=str(exc.detail))


@app.exception_handler(Exception)
def server_error(request: Request, exc: Exception):
    logging.getLogger("quizroom").exception("Unhandled error on %s", request.url.path)
    return render(request, "error.html", status_code=500, title="Something went wrong",
                  message="Sorry, that didn't work. Please try again in a moment.")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def landing(request: Request):
    return render(request, "landing.html", logged_in=bool(request.session.get("teacher_id")))


# Add the MCP route (/mcp) to our app's routes, so /mcp works exactly
# (no /mcp/ redirect) and all other URLs stay with FastAPI.
app.router.routes.extend(mcp_app.routes)
