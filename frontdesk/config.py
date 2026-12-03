"""Settings, read from the environment (and a repo-root .env if present)."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DB_PATH = Path(os.environ.get("FRONTDESK_DB_PATH", ROOT / "frontdesk.db"))
AGENT_MODEL = os.environ.get("FRONTDESK_AGENT_MODEL", "claude-sonnet-5-5")
# Grades eval transcripts against a rubric. Kept at least as strong as the agent.
JUDGE_MODEL = os.environ.get("FRONTDESK_JUDGE_MODEL", "claude-opus-5-5")

# Single-shop MVP: every stored time is wall-clock time in this zone.
SHOP_TIMEZONE = "America/New_York"

# If set (e.g. "2026-12-01T10:00"), the clock starts frozen at this shop-local time.
NOW_OVERRIDE = os.environ.get("FRONTDESK_NOW") or None
