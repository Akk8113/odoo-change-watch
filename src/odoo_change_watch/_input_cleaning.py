"""Clean untrusted input from Odoo commit messages, file names, and diffs.

All text from the Odoo repo is treated as untrusted. This module removes
personal details where possible and marks truncated content clearly.
"""

from __future__ import annotations

import re
from typing import Any


# Maximum diff size to send to the model
MAX_DIFF_CHARS = 12_000

# Maximum number of files per change
MAX_FILES = 30


def clean_commit_message(message: str) -> str:
    """Remove names, emails, and sign-off lines from a commit message."""
    if not message:
        return ""
    lines = message.splitlines()
    cleaned: list[str] = []
    for line in lines:
        l = line.lower().strip()
        if l.startswith("signed-off-by:"):
            continue
        if l.startswith("co-authored-by:"):
            continue
        if l.startswith("acked-by:"):
            continue
        if l.startswith("reviewed-by:"):
            continue
        if l.startswith("tested-by:"):
            continue
        if re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", l):
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def clean_file_name(name: str) -> str:
    """Clean a file name from the Odoo repo.

    Removes any @mentions or issue/PR references that could trigger
    notifications. File names themselves shouldn't have these but be safe.
    """
    if not name:
        return ""
    # Remove @mentions
    name = re.sub(r"@[a-zA-Z0-9_-]+", "", name)
    # Remove issue/PR references like #123
    name = re.sub(r"#\d+", "", name)
    # Remove any potential HTML/script
    name = re.sub(r"[<>]", "", name)
    return name.strip()


def clean_diff(diff: str, max_chars: int = MAX_DIFF_CHARS) -> str:
    """Clean a git diff, marking truncation clearly.

    Args:
        diff: Raw diff text from GitHub
        max_chars: Hard limit on output size

    Returns:
        Cleaned diff with clear truncation markers if needed.
    """
    if not diff:
        return "(empty diff)"

    # Replace any @mentions
    diff = re.sub(r"@[a-zA-Z0-9_-]+", "@[redacted]", diff)
    # Remove issue/PR links
    diff = re.sub(r"https?://github\.com/[^/]+/[^/]+/(?:issues|pull)/\d+", "[link removed]", diff)

    if len(diff) <= max_chars:
        return diff

    truncated = diff[:max_chars]
    return (
        truncated
        + "\n\n[DIFF TRUNCATED: original size "
        + str(len(diff))
        + " chars, showing first "
        + str(max_chars)
        + " chars]"
    )


def clean_file_list(files: list[str], max_files: int = MAX_FILES) -> list[str]:
    """Clean and limit the list of changed files."""
    if not files:
        return []
    cleaned = [clean_file_name(f) for f in files if f and isinstance(f, str)]
    if len(cleaned) > max_files:
        return cleaned[:max_files] + [f"[TRUNCATED: {len(cleaned)} total files]"]
    return cleaned


def truncate_with_marker(text: str, max_chars: int, marker: str = "[TRUNCATED]") -> str:
    """Truncate text to max_chars, appending marker if truncated."""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - len(marker) - 1] + " " + marker