"""Constants and defaults for the odoo-change-watch agent."""

AGENT_LABEL = "odoo-change-watch"
BOT_ISSUE_MARKER_PREFIX = "ODCCW-"

SCHEDULE_CRON = "23 * * * *"
SCHEDULE_ENABLED = False  # Not enabled yet — must ask before enabling

GITHUB_PERMISSIONS = {
    # Job 1 (ANALYSE): contents read, issues read
    # Job 2 (PUBLISH): contents read, issues write
}

OPENROUTER_BASE_URL = "https://openrouter.ai/api"
OPENROUTER_DAILY_FREE_LIMIT = 1000
OPENROUTER_REQUESTS_PER_MINUTE = 8
OPENROUTER_OUTPUT_TOKENS = 4000
OPENROUTER_MAX_ATTEMPTS_PER_CHANGE = 7
OPENROUTER_MAX_ATTEMPTS_PER_RUN = 14
OPENROUTER_TIME_LIMIT_PER_CHANGE = 5 * 60  # 5 minutes

FREE_MODEL_IDS = [
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "particle-ai/particle-1:free",
    "baidu/ernie-5.5-flash-preview:free",
    "google/gemma-4-31b-it:free",
]
