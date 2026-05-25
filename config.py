import os
from datetime import date, timedelta
from dotenv import load_dotenv

load_dotenv()

# Rolling 30-day window ending yesterday (ensures data is fully collected)
END_DATE = date.today() - timedelta(days=1)
START_DATE = END_DATE - timedelta(days=29)

# API credentials
META_SYSTEM_USER_TOKEN = os.environ.get("META_SYSTEM_USER_TOKEN", "")
GA4_SERVICE_ACCOUNT_JSON = os.environ.get("GA4_SERVICE_ACCOUNT_JSON", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN", "")

# Cloud Run middleware base URL
MIDDLEWARE_BASE_URL = os.environ.get("MIDDLEWARE_BASE_URL", "")

# Claude model — Sonnet 4.5 default per spec
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-5")

# Slack
SLACK_CHANNEL_ID = "C0ATR6KHT7B"

# Reports
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")

# Severity thresholds (percentage points)
CRITICAL_ENGAGEMENT_GAP_PP = 15.0
WATCH_ENGAGEMENT_GAP_PP = 5.0

# Spend signal thresholds (currency-agnostic; adjust to match account currency)
SPEND_HIGH_THRESHOLD = 10_000
SPEND_MED_THRESHOLD = 1_000


def require_env(name: str) -> str:
    val = os.environ.get(name, "")
    if not val:
        raise EnvironmentError(f"Required env var {name} is not set")
    return val
