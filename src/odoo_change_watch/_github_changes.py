"""Read public Odoo changes from GitHub's REST API.

Reads commits on a configured branch and list of paths. Filters out
merge commits and translation-only changes. Processes oldest changes first.
Does NOT write to any repo — read-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Change:
    sha: str
    title: str
    message: str
    files: list[str]
    branch: str
    repo: str
    date: str


def _is_merge_commit(message: str) -> bool:
    """Heuristic: GitHub often prefixes merge commits."""
    lower = message.lower()
    return (
        lower.startswith("merge ")
        or lower.startswith("merge branch")
        or "merge pull request" in lower
    )


def _is_translation_only(files: list[str]) -> bool:
    """Skip changes that touch only translation or locale files."""
    if not files:
        return True
    for f in files:
        lower = f.lower()
        if not any(
            keyword in lower for keyword in ("locale", "translation", ".pot", ".po", ".mo")
        ):
            return False
    return True


def clean_message(message: str) -> str:
    """Remove names, emails, sign-off lines from a commit message where possible.

    Treats the message as untrusted data. Does not rewrite; strips
    common sign-off patterns (Signed-off-by, Co-authored-by, etc.).
    """
    lines = message.splitlines()
    cleaned: list[str] = []
    for line in lines:
        low = line.lower()
        if low.startswith("signed-off-by:") or low.startswith("co-authored-by:"):
            continue
        if re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", low.strip()):
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def parse_changes(data: list[dict[str, Any]], branch: str, repo: str) -> list[Change]:
    """Parse GitHub commits API responses into Change objects."""
    import re

    changes: list[Change] = []
    seen_shas: set[str] = set()

    for item in data:
        commit = item.get("commit", {}) if isinstance(item, dict) else {}
        message = commit.get("message", "") if isinstance(commit, dict) else ""
        if not message:
            continue
        if _is_merge_commit(message):
            continue

        sha = item.get("sha") if isinstance(item, dict) else None
        if not sha or sha in seen_shas:
            continue
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            continue
        seen_shas.add(sha)

        tree = commit.get("tree", {}) if isinstance(commit, dict) else {}
        files: list[str] = []
        if isinstance(tree, dict):
            tree_items = tree.get("tree") or []
            if isinstance(tree_items, list):
                for f in tree_items:
                    if isinstance(f, dict) and f.get("type") == "blob":
                        files.append(str(f.get("path", "")))

        if _is_translation_only(files):
            continue

        author = commit.get("author", {}) if isinstance(commit, dict) else {}
        date = author.get("date", "") if isinstance(author, dict) else ""

        changes.append(
            Change(
                sha=sha,
                title=commit.get("message", "").split("\n")[0][:200],
                message=clean_message(message),
                files=files,
                branch=branch,
                repo=repo,
                date=date,
            )
        )

    changes.sort(key=lambda c: c.date)
    return changes


def fetch_commit_files(client: Any, repo: str, sha: str) -> dict[str, str] | None:
    """Fetch per-file patches for one commit.

    Uses GET /repos/{repo}/commits/{sha}. Returns dict path -> patch text
    (the "patch" field of each file). Returns None if the request fails
    or the response is not usable.
    """
    url = f"/repos/{repo}/commits/{sha}"
    try:
        data = client.get(url, params=None)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    files = data.get("files")
    if not isinstance(files, list):
        return None
    patches: dict[str, str] = {}
    for f in files:
        if not isinstance(f, dict):
            continue
        path = f.get("filename")
        if not isinstance(path, str) or not path:
            continue
        patch = f.get("patch")
        if patch is None:
            continue
        patches[path] = str(patch)
    return patches


def fetch_changes(
    client: Any,
    repo: str,
    branch: str,
    paths: list[str],
    days_back: int,
    per_path_limit: int,
) -> list[Change]:
    """Fetch and parse changes from the GitHub commits API for given paths.

    client: an object with a `get` method that returns parsed JSON (requests-like).
    Returns changes sorted oldest-first, de-duplicated by full SHA.
    """
    import datetime as _dt

    all_changes: list[Change] = []
    since = (_dt.datetime.utcnow() - _dt.timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for path in paths:
        url = f"/repos/{repo}/commits"
        params = {
            "sha": branch,
            "path": path,
            "since": since,
            "per_page": str(min(per_path_limit, 100)),
        }
        page = 1
        while True:
            params["page"] = str(page)
            data = client.get(url, params=params)
            if not data:
                break
            parsed = parse_changes(data, branch, repo)
            all_changes.extend(parsed)
            if len(data) < per_page_limit(params):
                break
            page += 1

    seen: set[str] = set()
    unique: list[Change] = []
    for c in all_changes:
        if c.sha not in seen:
            seen.add(c.sha)
            unique.append(c)

    unique.sort(key=lambda c: c.date)
    return unique


def per_page_limit(params: dict[str, str]) -> int:
    return int(params.get("per_page", "100"))
