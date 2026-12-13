# QuizRoom

**Claude writes the test. QuizRoom runs it.**

QuizRoom lets tuition teachers and coaching centres run timed online tests. A teacher asks Claude
(claude.ai) for a test in plain words. Claude writes the questions and saves them into QuizRoom
through an MCP server. QuizRoom hosts the test, times it, grades it, and shows the results.
Students don't need Claude or an account: they just open a link.

- **Live app:** https://quizroom-production-854e77ee.up.railway.app
- **Demo login:** `demo@quizroom.app` / `hotbox@123`
- **MCP connector URL (demo teacher):** `https://quizroom-production-854e77ee.up.railway.app/mcp?key=B6ujx8Rj2LXkPFWjGss5rXxzlMF6Qqd5`

There is **no AI inside the app**: no AI SDK, model or API key. Claude only talks to QuizRoom
from the outside, through the MCP tools. Grading and analytics are plain Python.

---

## Try it as a reviewer (5 minutes)

1. **Connect Claude.** In claude.ai, go to **Settings → Connectors → Add custom connector**. (In the
   Claude desktop app: **Plugins → Add → Add custom connector**.) Paste the MCP connector URL above,
   name it `QuizRoom`, leave OAuth empty, and click **Add**.
2. **Ask Claude for a test.** In a new chat, turn QuizRoom on in the **+** menu, then ask:
   > Create a 5-question Class 7 maths test on fractions in QuizRoom, 10 minutes. Publish it.

   Claude calls `create_test` and replies with an edit link and a student link.
3. **Edit it.** Log in with the demo account. The test is on the dashboard. Open it, change a
   question or the correct answer, reorder, and save.
4. **Take it as a student.** Open the student link (a private window works well), enter any name and
   roll number, answer, and submit. You'll see your score with explanations.
5. **See results.** On the dashboard, click **Results**. Or ask Claude:
   > Which topics did my class struggle with in the sample Light test?

   Claude calls `get_results` and answers from the real data. (The sample test comes seeded with
   4 sample students, so the results are interesting from the start.)

---

## How it works

```
 Teacher ──chat──▶ Claude (claude.ai)
                      │  MCP over HTTPS: POST /mcp?key=<teacher's secret key>
                      ▼
 ┌──────────────────── one FastAPI app on Railway ────────────────────┐
 │  /mcp            MCP server (official Python SDK, Streamable HTTP)  │
 │  /teacher/...    login, dashboard, editor, results (Jinja2 pages)   │
 │  /t/<code>       student test: join → timed test → result           │
 │        └──────────── shared Python logic (services.py) ─────────────┤
 │                     SQLAlchemy ──▶ Postgres                         │
 └─────────────────────────────────────────────────────────────────────┘
```

- **One process, one deploy.** The MCP server is mounted inside the same FastAPI app at `/mcp`.
  The MCP tools and the web pages call the same functions, so Claude and the website always
  agree on the numbers.
- **Which teacher is calling?** Each teacher has a random secret `mcp_key`. Their connector URL is
  `/mcp?key=…`. Every tool call reads the key, finds the teacher, and only touches that teacher's
  tests. A test id from another account gets the same "not found" as one that doesn't exist.
  claude.ai custom connectors work with this as-is: public HTTPS, no OAuth.
- **Stateless MCP.** `stateless_http=True`, `json_response=True`: every MCP request stands alone,
  so redeploys never break Claude's connection.
- **The server owns the clock.** When a student starts, the server stores
  `deadline = start + duration`. Answers autosave as they are picked, and the server refuses any
  answer after the deadline (15 s grace for slow networks). The countdown in the page only
  displays time and auto-submits at zero. A tampered browser can't add time, and a tab closed
  mid-test is still graded from the answers saved in time.
- **Drafts first.** Tests created by Claude are drafts unless Claude is told to publish, so a
  teacher reviews AI-written questions before students see them.

### MCP tools

| Tool | What it does |
|---|---|
| `create_test(title, subject, duration_minutes, questions[], publish=false)` | Creates a test. Each question: `text`, `options` (exactly 4), `correct_index` (0-3), `explanation`, `topic`. Returns the test id, edit URL and student link. |
| `add_questions(test_id, questions[])` | Appends questions to one of your tests. |
| `list_tests()` | Your tests with status, question count and submissions. |
| `get_results(test_id)` | Leaderboard, average, accuracy per question (with the most common wrong answer) and per topic, and the weakest topics. |
| `ping()` | Checks the connection and shows which teacher the key belongs to. |

Bad input gets a clear message Claude can fix, e.g. *"Question 3: 'options' must be a list of
exactly 4 answer choices (got 3)"*.

### Data model

`Teacher` (name, email, password_hash, mcp_key) → `Test` (title, subject, duration_minutes,
share_code, is_published) → `Question` (position, text, options[4], correct_index, explanation, topic).
`Attempt` (student_name, roll_no, started_at, deadline, submitted_at, score, total) → `Answer`
(question_id, chosen_index, is_correct). `Attempt.total` keeps old scores correct if questions are
edited later.

### Security, briefly

Passwords use PBKDF2-SHA256 (Python standard library). Sessions are signed cookies (`SECRET_KEY`;
`secure`, `httponly`, `samesite=lax`). Every form has a CSRF token. Login is throttled (10 failures
per IP per 15 min). Student attempt links are signed, so they can't be guessed. Security headers
include `Referrer-Policy: same-origin`, `X-Frame-Options: DENY` and `nosniff`. No secrets are in
the repo.

### Project layout

```
app/
  main.py            FastAPI app, MCP mount, middleware, error pages
  mcp_server.py      the MCP tools
  services.py        validation, test creation, editor saving, results analytics
  attempts.py        start / autosave / submit / deadline enforcement
  grading.py         grading + deadline check (pure functions)
  routes_teacher.py  login, dashboard, editor, results
  routes_student.py  join, take test, result
  models.py db.py config.py security.py seed.py web.py
  templates/ static/
tests/               pytest: grading, deadline, validation, ownership, web pages, MCP end to end
```

---

## Run it locally

Needs Python 3.11+. SQLite is used automatically when no `DATABASE_URL` is set.

```bash
git clone https://github.com/gkarthik04/quizroom.git
cd quizroom
python -m venv venv
venv\Scripts\activate          # Windows (PowerShell)
# source venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
cp .env.example .env           # Windows: copy .env.example .env  (then edit the values)
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000 and log in with the `DEMO_EMAIL` / `DEMO_PASSWORD` from your `.env`.
The MCP endpoint is `http://localhost:8000/mcp?key=<key shown on the dashboard>`. claude.ai needs a
public HTTPS URL, so connect Claude to the deployed app (or a tunnel).

Run the tests:

```bash
pytest -q
```

### Environment variables

| Name | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | yes (prod) | Signs session cookies and attempt links. Long random string. |
| `DATABASE_URL` | prod | Postgres URL. Defaults to local SQLite `quizroom.db`. |
| `DEMO_EMAIL`, `DEMO_PASSWORD` | for the demo | Seeds the demo teacher and a sample test on first start. |
| `DEMO_MCP_KEY` | optional | Fixes the demo teacher's MCP key so the connector URL stays the same. |
| `BASE_URL` | optional | Public URL used in links. On Railway it's taken from `RAILWAY_PUBLIC_DOMAIN`. |
| `TIMEZONE` | optional | Timezone for showing times (default `Asia/Kolkata`). |

---

## Deploy on Railway

1. Push this repo to GitHub.
2. Railway → **New Project → Deploy from GitHub repo** → pick the repo. `railway.json` sets the
   start command (`uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers ...`) and a
   health check on `/health`.
3. In the project: **Create → Database → PostgreSQL**.
4. On the web service, under **Variables**, add `DATABASE_URL` = `${{Postgres.DATABASE_URL}}`, plus
   `SECRET_KEY`, `DEMO_EMAIL`, `DEMO_PASSWORD` and (optionally) `DEMO_MCP_KEY`.
5. **Settings → Networking → Generate Domain** (port 8080 if asked).
6. Open `https://<domain>/health` to check it's running, then log in and copy the MCP URL from the
   dashboard's **Connect to Claude** box.

Tables are created on startup, and the demo data is seeded once. Every push to `main` redeploys.

---

## What I left out (on purpose)

Kept small so the one main flow works well: no teacher sign-up page (one seeded demo teacher), no
question images, no shuffling, no CSV export, and no migrations tool (tables are created on
start). With more time I would add sign-up, Alembic migrations, per-student question shuffling,
and a CSV export of results.
