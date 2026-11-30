"""Configuration for the odoo-change-watch agent.

All values come from PLAN-QUICK.md and can be overridden by GitHub Actions secrets
or environment variables. Nothing is hard-coded at runtime beyond the defaults shown.
"""

from ._constants import (
    AGENT_LABEL,
    BOT_ISSUE_MARKER_PREFIX,
    SCHEDULE_CRON,
    SCHEDULE_ENABLED,
    OPENROUTER_BASE_URL,
    OPENROUTER_DAILY_FREE_LIMIT,
    OPENROUTER_REQUESTS_PER_MINUTE,
    OPENROUTER_OUTPUT_TOKENS,
    OPENROUTER_MAX_ATTEMPTS_PER_CHANGE,
    OPENROUTER_MAX_ATTEMPTS_PER_RUN,
    OPENROUTER_TIME_LIMIT_PER_CHANGE,
    FREE_MODEL_IDS,
)

# Source repo: public Odoo repo on GitHub
SOURCE_REPO = "odoo/odoo"  # full Odoo GitHub org/repo

# Branch to monitor (the stable release branch most commonly used)
BRANCH = "19.0"

# Paths within the repo to watch (addons directories most relevant to upgrades)
PATHS = [
    "addons/account",
    "addons/sale",
    "addons/stock",
    "addons/mail",
    "odoo/addons/base",
]

# How many days back to look for changes (gives first runs a backlog)
DAYS_BACK = 14

# Max changes to process per run
CHANGES_PER_RUN = 2

# GitHub API config
GITHUB_GRAPHQL_ENDPOINT = "https://api.github.com/graphql"
GITHUB_REST_ENDPOINT = "https://api.github.com"

# Schedule: hourly at 23:00 UTC (5:30 AM India time)
# Only runs from default branch, no pull_request_target or issue triggers
# SCHEDULE_ENABLED = False — ask before enabling

# Fake model label — clearly marked so tests never accidentally use a real model
FAKE_MODEL_ID = "FAKE/model:fake"

# How many previous changes the agent has already processed — tracked via issue markers
# This is stored in created issues' hidden markers, not in code

# OpenRouter config (set via environment or GitHub secret)
# OpenRouter key is ONLY available to Job 1 (analyse). Job 2 has no AI key.
# OpenRouter key must be set as: gh secret set OPENROUTER_API_KEY
