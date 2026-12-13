"""Drive the real /mcp endpoint in-process with the official MCP client.

The MCP session manager can only start once per process, so all checks share one app lifespan.
"""
import asyncio
import json

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.main import app

QUESTION = {"text": "What is 2+2?", "options": ["3", "4", "5", "6"], "correct_index": 1,
            "explanation": "2+2=4", "topic": "Addition"}


async def call(http, key, tool, args=None):
    async with streamable_http_client(f"http://testserver/mcp?key={key}", http_client=http) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            return await session.call_tool(tool, args or {})


def data(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


async def scenario():
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http:
            # create -> list -> add -> results
            created = data(await call(http, "demo-key", "create_test",
                                      {"title": "Addition", "duration_minutes": 5, "questions": [QUESTION]}))
            assert created["status"] == "draft"
            assert created["student_link"].startswith("https://quizroom.test/t/")

            assert data(await call(http, "demo-key", "list_tests"))["test_count"] == 2

            added = data(await call(http, "demo-key", "add_questions",
                                    {"test_id": created["test_id"], "questions": [QUESTION]}))
            assert added["question_count"] == 2 and added["added_question_numbers"] == [2]

            results = data(await call(http, "demo-key", "get_results", {"test_id": created["test_id"]}))
            assert results["attempt_count"] == 0

            # wrong key: refused with a helpful message
            bad_key = await call(http, "not-a-key", "list_tests")
            assert bad_key.is_error and "teacher key" in bad_key.content[0].text

            # 3 options instead of 4: refused
            bad_q = {**QUESTION, "options": ["1", "2", "3"]}
            invalid = await call(http, "demo-key", "create_test",
                                 {"title": "X", "duration_minutes": 5, "questions": [bad_q]})
            assert invalid.is_error
            print("\nvalidation error Claude sees:", invalid.content[0].text[:300])

            # duplicate options: caught by our own validation
            dup = {**QUESTION, "options": ["4", "4", "5", "6"]}
            invalid2 = await call(http, "demo-key", "create_test",
                                  {"title": "X", "duration_minutes": 5, "questions": [QUESTION, dup]})
            assert invalid2.is_error and "Question 2" in invalid2.content[0].text


def test_mcp_tools_end_to_end():
    asyncio.run(scenario())
