"""All settings come from environment variables (a local .env file is loaded too)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

APP_DIR = Path(__file__).parent


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///./quizroom.db")
    # Railway gives "postgresql://..."; tell SQLAlchemy to use the psycopg 3 driver.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _database_url()
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret-change-me")
DEMO_EMAIL = os.getenv("DEMO_EMAIL", "").strip().lower()
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
DEMO_NAME = os.getenv("DEMO_NAME", "Demo Teacher")
# Optional: fix the demo teacher's MCP key so the claude.ai connector URL never changes.
DEMO_MCP_KEY = os.getenv("DEMO_MCP_KEY", "").strip()

# Public address of the app, used to build links we hand back to Claude.
# Railway sets RAILWAY_PUBLIC_DOMAIN automatically; BASE_URL overrides it.
_railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
BASE_URL = os.getenv("BASE_URL") or (f"https://{_railway_domain}" if _railway_domain else "")
BASE_URL = BASE_URL.rstrip("/")

# Times are shown in this timezone on web pages (stored in UTC).
TIMEZONE = os.getenv("TIMEZONE", "Asia/Kolkata")
