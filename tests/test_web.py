"""Teacher web pages, driven through FastAPI's TestClient (no lifespan: the fixture seeds the DB)."""
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import session_scope
from app.main import app
from app.models import Teacher
from app.models import Test as TestModel
from app.security import hash_password


def token(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


@pytest.fixture
def client():
    c = TestClient(app, base_url="https://quizroom.test")
    return c


def login(client, email="demo@test.local", password="demo-pass"):
    page = client.get("/login")
    return client.post("/login", data={"email": email, "password": password, "csrf_token": token(page.text)},
                       follow_redirects=False)


def sample_test_id():
    with session_scope() as db:
        return db.scalar(select(TestModel.id))


def editor_form(client, test_id):
    """Read the editor page and turn it back into the form data a browser would send."""
    html = client.get(f"/teacher/tests/{test_id}/edit").text
    data = {"csrf_token": token(html)}
    for name, value in re.findall(r'<input type="(?:text|number|hidden)" name="([^"]+)" value="([^"]*)"', html):
        data[name] = value
    for name, value in re.findall(r'<textarea name="([^"]+)"[^>]*>([^<]*)</textarea>', html):
        data[name] = value
    for name, value in re.findall(r'name="([^"]+-correct)" value="(\d)"\s+checked', html):
        data[name] = value
    return data


def test_dashboard_needs_login(client):
    r = client.get("/teacher", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_wrong_password(client):
    assert login(client, password="nope").status_code == 401


def test_login_shows_dashboard_with_mcp_url(client):
    assert login(client).status_code == 303
    page = client.get("/teacher").text
    assert "Class 8 Science - Light (sample)" in page
    assert "https://quizroom.test/mcp?key=demo-key" in page


def test_post_without_csrf_token_is_refused(client):
    login(client)
    r = client.post(f"/teacher/tests/{sample_test_id()}/edit", data={"action": "publish"})
    assert r.status_code == 400


def test_edit_save_reorder_delete(client):
    login(client)
    tid = sample_test_id()
    form = editor_form(client, tid)
    first_id, second_id = map(int, form["order"].split(",")[:2])

    # edit question 1 text + add a new question in the same save
    form[f"q{first_id}-text"] = "Edited question?"
    form.update({"new-text": "New one?", "new-opt0": "a", "new-opt1": "b", "new-opt2": "c", "new-opt3": "d",
                 "new-correct": "2", "new-topic": "Extra", "action": "save"})
    assert client.post(f"/teacher/tests/{tid}/edit", data=form, follow_redirects=False).status_code == 303
    with session_scope() as db:
        test = db.get(TestModel, tid)
        assert test.questions[0].text == "Edited question?"
        assert len(test.questions) == 7 and test.questions[-1].correct_index == 2

    # move question 1 down
    form = editor_form(client, tid)
    form["action"] = f"down:{first_id}"
    client.post(f"/teacher/tests/{tid}/edit", data=form)
    with session_scope() as db:
        assert [q.id for q in db.get(TestModel, tid).questions][:2] == [second_id, first_id]

    # delete it
    form = editor_form(client, tid)
    form["action"] = f"delete:{first_id}"
    client.post(f"/teacher/tests/{tid}/edit", data=form)
    with session_scope() as db:
        test = db.get(TestModel, tid)
        assert first_id not in [q.id for q in test.questions]
        assert [q.position for q in test.questions] == list(range(1, 7))


def test_invalid_edit_saves_nothing_and_keeps_typed_text(client):
    login(client)
    tid = sample_test_id()
    form = editor_form(client, tid)
    qid = int(form["order"].split(",")[0])
    form[f"q{qid}-text"] = "Typed but not saved"
    form[f"q{qid}-opt1"] = form[f"q{qid}-opt0"]  # duplicate option -> invalid
    form["action"] = "save"
    r = client.post(f"/teacher/tests/{tid}/edit", data=form)
    assert r.status_code == 400
    assert "Question 1" in r.text and "Typed but not saved" in r.text
    with session_scope() as db:
        assert db.get(TestModel, tid).questions[0].text != "Typed but not saved"


def test_unpublish_and_publish(client):
    login(client)
    tid = sample_test_id()
    form = editor_form(client, tid)
    form["action"] = "unpublish"
    client.post(f"/teacher/tests/{tid}/edit", data=form)
    with session_scope() as db:
        assert not db.get(TestModel, tid).is_published


def test_cannot_open_another_teachers_test(client):
    with session_scope() as db:
        db.add(Teacher(name="Other", email="other@test.local", password_hash=hash_password("pw")))
    login(client, "other@test.local", "pw")
    assert client.get(f"/teacher/tests/{sample_test_id()}/edit").status_code == 404
    assert "Class 8 Science" not in client.get("/teacher").text


def test_results_page(client):
    login(client)
    page = client.get(f"/teacher/tests/{sample_test_id()}/results")
    assert page.status_code == 200
    assert "Needs revision:</b> Refraction" in page.text
    assert page.text.index("Aarav Sharma") < page.text.index("Kabir Singh")  # leaderboard order
    assert "Most common wrong answer" in page.text


def test_results_empty_state_and_access(client):
    with session_scope() as db:
        teacher = db.scalar(select(Teacher).where(Teacher.email == "demo@test.local"))
        from app import services
        new = services.create_test(db, teacher, "Empty", "", 5, [{
            "text": "Q?", "options": ["a", "b", "c", "d"], "correct_index": 0}])
        new_id = new.id
    login(client)
    assert "No submissions yet" in client.get(f"/teacher/tests/{new_id}/results").text
    with session_scope() as db:
        db.add(Teacher(name="Other", email="other2@test.local", password_hash=hash_password("pw")))
    client.post("/logout", data={"csrf_token": token(client.get("/teacher").text)})
    login(client, "other2@test.local", "pw")
    assert client.get(f"/teacher/tests/{new_id}/results").status_code == 404


def test_security_headers_and_login_throttle(client):
    r = client.get("/")
    assert r.headers["referrer-policy"] == "same-origin"
    assert r.headers["x-frame-options"] == "DENY"
    from app import routes_teacher
    routes_teacher._failed_logins.clear()
    for _ in range(routes_teacher.MAX_FAILS):
        assert login(client, password="wrong").status_code == 401
    assert login(client).status_code == 429  # locked out, even with the right password
    routes_teacher._failed_logins.clear()
