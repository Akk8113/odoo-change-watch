"""Agent tools and safe execution for odoo-change-watch.

The agent (LLM) has exactly 4 tools and NO write/shell/web tools.

Tools:
- get_change: no args; returns cleaned message + changed files
- get_file_diff: args {path}; path must be in the change's changed files
- submit_review: args {risk, summary, what_to_test, evidence_paths}
- flag_for_human: args {reason}

The model can NOT choose repo, SHA, or URL. It can NOT write files or get shell.
"""

from __future__ import annotations

import json
from typing import Any

from ._input_cleaning import clean_diff, clean_file_list, clean_commit_message
from ._result_format import (
    ALLOWED_RISKS,
    MAX_FILES_PER_CHANGE,
    MAX_WHAT_TO_TEST_LEN,
    MAX_SUMMARY_LEN,
)

MAX_TOOL_ROUNDS = 5


class ToolError(ValueError):
    """Raised when a tool call is invalid or unsafe."""


def get_agent_tools() -> list[dict[str, Any]]:
    """Return the fixed list of agent tools. Static; never changes at runtime."""
    tools: list[dict[str, Any]] = []

    tools.append({
        "type": "function",
        "function": {
            "name": "get_change",
            "description": (
                "Get the cleaned change message and the list of changed "
                "files for the current change."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    })

    tools.append({
        "type": "function",
        "function": {
            "name": "get_file_diff",
            "description": "Get the git diff for a file that is part of the current change.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Must be one of the changed files for this change.",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    })

    tools.append({
        "type": "function",
        "function": {
            "name": "submit_review",
            "description": "Submit a final upgrade-risk review for this change.",
            "parameters": {
                "type": "object",
                "properties": {
                    "risk": {
                        "type": "string",
                        "enum": list(ALLOWED_RISKS),
                        "description": "Upgrade risk: low, medium or high.",
                    },
                    "summary": {
                        "type": "string",
                        "description": "Short summary of the change and risk.",
                    },
                    "what_to_test": {
                        "type": "string",
                        "description": "Specific things to test after the change.",
                    },
                    "evidence_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Files read as diffs that support this review.",
                    },
                },
                "required": ["risk", "summary", "what_to_test"],
                "additionalProperties": False,
            },
        },
    })

    tools.append({
        "type": "function",
        "function": {
            "name": "flag_for_human",
            "description": "Flag this change for a human to review instead of submitting a review.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Why this change should be flagged for human review.",
                    },
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        },
    })

    return tools


def execute_tool_call(
    name: str,
    args: dict[str, Any] | str,
    ctx: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Execute a validated agent tool call.

    ctx keys:
        files: list of changed file paths (strings)
        message: commit message (string)
        diffs: dict path -> diff (mutated by get_file_diff)
        read_files: set of paths whose diff has been read (mutated by get_file_diff)

    Returns (content, final_action) where final_action is a dict with
    "review" and/or "flag_for_human" keys for terminal tools, or None.
    """
    # Accept args as a dict or a JSON string (models may send either)
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            raise ToolError(f"tool arguments for '{name}' are not valid JSON")
    if not isinstance(args, dict):
        raise ToolError(f"tool arguments for '{name}' must be a JSON object")

    if name == "get_change":
        files = clean_file_list(ctx.get("files") or [], max_files=MAX_FILES_PER_CHANGE)
        content = json.dumps({
            "message": clean_commit_message(str(ctx.get("message") or "")),
            "files": files,
        })
        return content, None

    if name == "get_file_diff":
        path = args.get("path")
        if not isinstance(path, str) or not path:
            raise ToolError("get_file_diff requires a string 'path' argument")
        if path not in (ctx.get("files") or []):
            raise ToolError(f"path '{path}' is not in the change's changed files")
        if path in ctx.get("read_files", set()):
            raise ToolError(f"path '{path}' was already read")
        diff = clean_diff(str(ctx.get("diffs", {}).get(path, "(diff unavailable)")))
        ctx.setdefault("diffs", {})[path] = diff
        ctx.setdefault("read_files", set()).add(path)
        return diff, None

    if name == "submit_review":
        risk = args.get("risk")
        if risk not in ALLOWED_RISKS:
            raise ToolError(f"invalid risk: {risk}")
        summary = args.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ToolError("submit_review requires a non-empty summary")
        what_to_test = args.get("what_to_test")
        if not isinstance(what_to_test, str) or not what_to_test.strip():
            raise ToolError("submit_review requires a non-empty what_to_test")
        evidence_paths = args.get("evidence_paths") or []
        if not isinstance(evidence_paths, list):
            raise ToolError("evidence_paths must be a list")
        read_files = ctx.get("read_files", set())
        if not read_files:
            raise ToolError("submit_review requires at least one useful diff")
        for ep in evidence_paths:
            if ep not in read_files:
                raise ToolError(f"evidence path '{ep}' was not read via get_file_diff")
        return "submitted", {
            "review": {
                "risk": risk,
                "summary": summary[:MAX_SUMMARY_LEN],
                "what_to_test": what_to_test[:MAX_WHAT_TO_TEST_LEN],
                "evidence_paths": [p for p in evidence_paths if p in read_files][:MAX_FILES_PER_CHANGE],
            },
            "flag_for_human": None,
        }

    if name == "flag_for_human":
        reason = args.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ToolError("flag_for_human requires a non-empty reason")
        return "flagged", {
            "review": None,
            "flag_for_human": {"reason": reason[:500]},
        }

    raise ToolError(f"unknown tool: {name}")
