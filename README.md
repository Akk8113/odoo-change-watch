# odoo-change-watch

A small AI agent that runs unattended on GitHub Actions, reviews public Odoo code changes for upgrade risk, and opens GitHub issues in the owner's repo for a human to check.

## What It Does

- Runs on an hourly schedule (GitHub Actions cron)
- Checks recent public changes to selected Odoo source directories
- For each change, an LLM picks which files to review and writes a short upgrade-risk review
- If the change is unclear/unsafe, it flags it for the human instead
- Creates a GitHub issue in the owner's repo for a person to check

## Design

Two GitHub Actions jobs:

1. **ANALYSE** (has OpenRouter API key, read-only GitHub token)
   - Fetches changes, runs model, produces result JSON

2. **PUBLISH** (no AI key, issues:write permission)
   - Validates the result file, creates issues in owner's repo

## Key Security Features

- GitHub token for Job 1 is **read-only**
- OpenRouter key only passed to Job 1
- Job 2 validates untrusted result before creating issues
- No prompt injection allowed to escalate
- Read-only tools for the model only

## Status

**Q1, Q2 complete.** Q3 in progress (Docker + workflow + publish job).

## Quick Start

See `PLAN.md` and `PROGRESS.md` for the full build plan and current status.
