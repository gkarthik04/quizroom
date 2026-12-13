import os
import tempfile

# Point the app at a throwaway SQLite file BEFORE any app module is imported.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DEMO_EMAIL"] = "demo@test.local"
os.environ["DEMO_PASSWORD"] = "demo-pass"
os.environ["DEMO_MCP_KEY"] = "demo-key"
os.environ["BASE_URL"] = "https://quizroom.test"

import pytest  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    seed()
    yield
