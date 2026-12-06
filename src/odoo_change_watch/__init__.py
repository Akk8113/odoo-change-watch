"""odoo_change_watch: Odoo Change Review Agent.

A Python LLM agent that runs unattended on GitHub Actions, reviews public
Odoo code changes for upgrade risk, and creates issues for a person to check.

Two-job design:
- Job 1 (ANALYSE): Has the OpenRouter API key and read-only GitHub access.
  Runs the model, produces a result JSON file.
- Job 2 (PUBLISH): No AI key, has issues:write permission. Validates the
  result file, verifies SHAs, creates issues in the owner's repo.
"""

from __future__ import annotations

__version__ = "0.1.0"
