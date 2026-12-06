"""Check if a change has already been reviewed by looking at existing GitHub issues.

The saved state is GitHub issues in the owner's repo. Each issue created by the
agent has a hidden HTML comment marker with the full SHA. Before choosing changes,
list ALL open AND closed issues in the repo (with pagination). Only trust markers
in issues created by the GitHub Actions bot that have the agent label.

This function does not publish anything. It reads existing issues to skip
already-processed changes.
"""

from __future__ import annotations

from typing import Any


def _issue_marker_sha(body: str, agent_label: str) -> str | None:
    """Extract the SHA from a valid agent-created issue's hidden marker.

    The marker line looks like:
      <!-- odoo-change-watch SHA:abcdef12 -->

    Returns the SHA if found and valid, or None otherwise.
    """
    if not body or not isinstance(body, str):
        return None

    lines = body.splitlines()
    for line in lines:
        line = line.strip()
        if not line.startswith("<!-- "):
            continue
        if agent_label not in line:
            continue
        # Marker format: <!-- odoo-change-watch SHA:abcdef12 -->
        if "SHA:" not in line:
            continue
        # Extract everything after SHA:
        after = line.split("SHA:", 1)[1]
        # Remove comment close
        after = after.split("-->", 1)[0]
        sha_candidate = after.strip()
        if sha_candidate and len(sha_candidate) >= 7:
            return sha_candidate
    return None


def check_existing_issues(
    client: Any,
    repo: str,
    agent_label: str,
    bot_login: str,
    owner_login: str,
) -> set[str]:
    """List all issues in the repo and return SHAs already processed.

    client: requests-like object with a `get` method returning parsed JSON.
    repo: full repo name, e.g. "owner/repo".
    agent_label: label used by this agent.
    bot_login: GitHub Actions bot login, e.g. "github-actions[bot]".
    owner_login: repo owner's GitHub login (not actually validated here,
        since GitHub API doesn't let us read other users' issue bodies reliably
        from a read-only token; we validate bot_login and label).

    Returns a set of SHAs already reviewed. If listing issues fails, raises
    RuntimeError — never assume there are none.
    """
    processed: set[str] = set()
    per_page = 100
    page = 1

    while True:
        url = f"/repos/{repo}/issues"
        params = {"state": "all", "per_page": str(per_page), "page": str(page)}
        data = client.get(url, params=params)
        if not isinstance(data, list):
            # If the check for existing issues fails, stop. Don't assume none exist.
            raise RuntimeError(f"Failed to list issues for {repo}")
        if not data:
            break

        for issue in data:
            if not isinstance(issue, dict):
                continue
            # Pull requests also appear in issue results — skip them
            if issue.get("pull_request"):
                continue

            # Must have the agent label
            labels = issue.get("labels", [])
            has_label = any(
                isinstance(lbl, dict) and lbl.get("name") == agent_label
                for lbl in labels
            )
            if not has_label:
                continue

            # Must be created by the expected bot
            user = issue.get("user", {})
            if not isinstance(user, dict):
                continue
            if user.get("login") != bot_login:
                continue

            body = issue.get("body", "")
            sha = _issue_marker_sha(body, agent_label)
            if sha:
                processed.add(sha)

        if len(data) < per_page:
            break
        page += 1

    return processed
