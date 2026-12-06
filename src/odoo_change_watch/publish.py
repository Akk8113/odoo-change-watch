"""Q3: PUBLISH job entrypoint — validates result.json and creates issues.

Run in Job 2 (PUBLISH) of the GitHub Actions workflow. No AI key, no model.
Has issues:write permission for the OWN repo only.

Reads result.json from the working directory, validates it against the
configured source repo and branch, then creates one GitHub issue per
validated change using the GITHUB_TOKEN and GITHUB_REPOSITORY env vars.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import requests

from ._config import BRANCH, SOURCE_REPO
from ._result_format import (
    AGENT_LABEL,
    DISCLAIMER,
    MAX_RESULT_BYTES,
    ResultFormatError,
    validate_result_file,
)

ISSUE_TITLE_PREFIX = "[odoo-change-watch]"


def _clean_issue_title(title: str) -> str:
    """Clean issue title: no @mentions, no links, no HTML, no markdown."""
    if not title:
        return ISSUE_TITLE_PREFIX
    cleaned = title.replace("@", "").replace("#", "").replace("http", "http")
    cleaned = cleaned.replace("<", "").replace(">", "")
    cleaned = cleaned.replace("\n", " ").replace("\r", " ")
    if len(cleaned) > 200:
        cleaned = cleaned[:197] + "..."
    return cleaned.strip()


def _build_issue_body(
    review: dict[str, Any] | None,
    flag: dict[str, Any] | None,
    change: dict[str, Any],
    source_repo: str,
    source_sha: str,
) -> str:
    """Build the GitHub issue body from a validated review or flag."""
    if review is not None:
        risk = review.get("risk", "low")
        risk_emoji = {"low": "🟢", "medium": "🟡", "high": "🔴"}.get(risk, "⚪")
        body = (
            f"## AI Upgrade-Risk Review — {risk_emoji} {risk.upper()} risk\n\n"
            f"**SHA:** {change.get('sha', '')}\n"
            f"**Source:** {source_repo}\n"
            f"**Commit:** https://github.com/{source_repo}/commit/{change.get('sha','')}\n\n"
            f"**Summary:** {review.get('summary', '')}\n\n"
            f"**What to test:** {review.get('what_to_test', '')}\n\n"
            f"**Evidence files:**\n"
        )
        for p in review.get("evidence_paths", []):
            body += f"- `{p}`\n"
        body += (
            f"\n\n{DISCLAIMER}\n\n"
            "---\n"
            "*This is an AI-generated review. It may be wrong. A person must "
            "check it before any action. This project isn't affiliated with Odoo.*"
        )
        return body

    if flag is not None:
        reason = flag.get("reason", "Agent flagged this change for human review.")
        return (
            "## Change Flagged for Human Review\n\n"
            f"**SHA:** {change.get('sha', '')}\n"
            f"**Source:** {source_repo}\n"
            f"**Commit:** https://github.com/{source_repo}/commit/{change.get('sha','')}\n\n"
            f"**Flag reason:** {reason}\n\n"
            f"{DISCLAIMER}\n\n"
            "---\n"
            "*This issue was created automatically by odoo-change-watch agent. "
            "A human must review before any action.*"
        )

    return f"{DISCLAIMER}"


def publish_result_file(
    result_file_path: str,
    github_token: str,
    repo: str,
    source_repo: str = SOURCE_REPO,
    source_branch: str = BRANCH,
) -> list[str]:
    """Validate the Job 1 result file and create issues in the given repo.

    Returns list of created issue URLs (or error markers).
    """
    with open(result_file_path, "r", encoding="utf-8") as f:
        raw = f.read()

    if len(raw.encode("utf-8")) > MAX_RESULT_BYTES:
        raise ResultFormatError(f"Result file exceeds max size {MAX_RESULT_BYTES}")

    data = json.loads(raw)
    validated = validate_result_file(data, source_repo, source_branch)

    source_sha = validated.get("source_sha", "")

    headers = {
        "Authorization": f"token {github_token}",
        "Accept": "application/vnd.github+json",
    }
    base_url = "https://api.github.com"

    created = []
    for change in validated.get("changes", []):
        if change.get("error"):
            print(f"Skipping errored change: {change.get('sha', 'unknown')}")
            continue

        title = change.get("title", "Unknown change")
        issue_title = f"{ISSUE_TITLE_PREFIX} {_clean_issue_title(title)[:100]}"

        body = _build_issue_body(
            change.get("review"),
            change.get("flag_for_human"),
            change,
            source_repo,
            source_sha,
        )

        body += f"\n\n<!-- {AGENT_LABEL} SHA:{change.get('sha','')} -->"
        payload = {
            "title": issue_title,
            "body": body,
            "labels": [AGENT_LABEL],
        }

        resp = requests.post(
            f"{base_url}/repos/{repo}/issues",
            headers=headers,
            json=payload,
            timeout=30,
        )

        if resp.status_code == 201:
            issue = resp.json()
            print(f"Created issue #{issue['number']}: {issue['html_url']}")
            created.append(issue["html_url"])
        else:
            print(f"FAILED to create issue: {resp.status_code} {resp.text}")
            created.append(f"error:{resp.status_code}")

    return created


def main() -> None:
    """Main entrypoint for the PUBLISH job."""
    result_file = "result.json"
    if not os.path.exists(result_file):
        print("ERROR: result.json not found", file=sys.stderr)
        sys.exit(1)

    github_token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not github_token or not repo:
        print("ERROR: GITHUB_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        sys.exit(1)

    try:
        created = publish_result_file(
            result_file,
            github_token=github_token,
            repo=repo,
        )
        if created:
            print(f"Created {len(created)} issue(s)")
        else:
            print("No issues created (no valid changes)")
    except (ResultFormatError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
