"""MCP server: the tools Claude can call.

Claude (in claude.ai) connects to https://<app>/mcp?key=<teacher's secret key>.
Every tool call is a normal HTTP POST to that URL, so we can read the `key`
query parameter from the request to know which teacher is calling.
"""
from mcp.server.mcpserver import Context, MCPServer

mcp = MCPServer(
    name="QuizRoom",
    instructions=(
        "QuizRoom hosts timed multiple-choice tests for tuition teachers. "
        "Use these tools to create tests in the teacher's QuizRoom account "
        "and to read their students' results."
    ),
)


def get_key(ctx: Context) -> str | None:
    """Read ?key=... from the HTTP request that carried this tool call."""
    request = ctx.request_context.request
    if request is None:
        return None
    return request.query_params.get("key")


@mcp.tool()
def ping(ctx: Context) -> str:
    """Check that the QuizRoom connection works. Returns 'pong' and whether a teacher key was sent."""
    key = get_key(ctx)
    return f"pong (teacher key received: {'yes' if key else 'no'})"
