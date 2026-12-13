"""QuizRoom web app: FastAPI for web pages + the MCP server at /mcp, in one process."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.mcp_server import mcp
from app.seed import seed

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


app = FastAPI(title="QuizRoom", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def landing():
    return "<h1>QuizRoom</h1><p>Claude writes the test. QuizRoom runs it.</p>"


# Add the MCP route (/mcp) to our app's routes, so /mcp works exactly
# (no /mcp/ redirect) and all other URLs stay with FastAPI.
app.router.routes.extend(mcp_app.routes)
