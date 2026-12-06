"""Result file format for the odoo-change-watch agent.

This defines the JSON contract between Job 1 (ANALYSE — runs the model) and
Job 2 (PUBLISH — no model, validates the result and creates the issue).

The file is treated as **untrusted data** by Job 2. It must be limited in size,
validated (unknown fields rejected, types/lengths/values checked), and the
claimed source SHA must be verified before anything is published.
"""

import re
from typing import Any

# Maximum size of a result file (bytes) — hard safety limit
MAX_RESULT_BYTES = 256 * 1024  # 256 KB

ALLOWED_RISKS = ("low", "medium", "high")
AGENT_LABEL = "odoo-change-watch"
BOT_ISSUE_MARKER_PREFIX = "ODCCW-"  # prefix for hidden markers in issue body

MAX_SUMMARY_LEN = 1000
MAX_WHAT_TO_TEST_LEN = 1500
MAX_FLAG_REASON_LEN = 500
MAX_FILES_PER_CHANGE = 30

# Issue body must contain this disclaimer (required)
DISCLAIMER = (
    "AI-generated and may be wrong. A person must check it. "
    "This project isn't affiliated with Odoo."
)


class ResultFormatError(ValueError):
    """Raised when a result file is invalid."""


def _check_str(value: Any, max_len: int, field: str) -> str:
    if not isinstance(value, str):
        raise ResultFormatError(f"{field} must be a string")
    if len(value) > max_len:
        raise ResultFormatError(f"{field} exceeds max length of {max_len}")
    if "\x00" in value:
        raise ResultFormatError(f"{field} contains NUL")
    return value


def _check_risk(value: Any, field: str) -> str:
    if not isinstance(value, str) or value not in ALLOWED_RISKS:
        raise ResultFormatError(f"{field} must be one of {list(ALLOWED_RISKS)}")
    return value


def _check_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ResultFormatError(f"{field} must be a boolean")
    return value


def _check_str_list(value: Any, field: str, max_len: int = MAX_FILES_PER_CHANGE) -> list:
    if not isinstance(value, list):
        raise ResultFormatError(f"{field} must be a list")
    if len(value) > max_len:
        raise ResultFormatError(f"{field} exceeds max length of {max_len}")
    for item in value:
        if not isinstance(item, str):
            raise ResultFormatError(f"{field} must contain only strings")
        if len(item) > 300:
            raise ResultFormatError(f"{field} entry too long")
        if "\x00" in item:
            raise ResultFormatError(f"{field} entry contains NUL")
    return value


def validate_result_file(data: Any, expected_repo: str, expected_branch: str) -> dict:
    """Validate a Job 1 result file. Raises ResultFormatError if invalid.

    expected_repo: full name of the repo the change came from, e.g. "odoo/odoo"
    expected_branch: branch the change was found on, e.g. "19.0"
    """
    if not isinstance(data, dict):
        raise ResultFormatError("Result must be a JSON object")

    allowed_top = {
        "run_id", "trigger", "source_commit", "source_sha", "generated_at",
        "odoo_version", "changes", "model", "tool_usage", "request_attempts",
    }
    unknown = set(data.keys()) - allowed_top
    if unknown:
        raise ResultFormatError(f"Unknown top-level fields: {sorted(unknown)}")

    for f in ("run_id", "trigger", "source_commit", "source_sha", "generated_at"):
        if not isinstance(data.get(f), str) or not data[f]:
            raise ResultFormatError(f"{f} is required and must be a non-empty string")

    if data["trigger"] not in ("schedule", "workflow_dispatch"):
        raise ResultFormatError("trigger must be 'schedule' or 'workflow_dispatch'")

    if not isinstance(data.get("odoo_version"), str) or not data["odoo_version"]:
        raise ResultFormatError("odoo_version is required")

    changes = data.get("changes")
    if not isinstance(changes, list):
        raise ResultFormatError("changes must be a list")

    validated_changes = []
    for change in changes:
        if not isinstance(change, dict):
            raise ResultFormatError("Each change must be an object")
        allowed_change = {"sha", "title", "message", "files", "review", "flag_for_human", "error"}
        unknown_c = set(change.keys()) - allowed_change
        if unknown_c:
            raise ResultFormatError(f"Unknown change fields: {sorted(unknown_c)}")

        sha = change.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            raise ResultFormatError(f"Invalid SHA in change: {sha}")

        title = _check_str(change.get("title", ""), 300, "title")
        message = _check_str(change.get("message", ""), 2000, "message")

        files = _check_str_list(change.get("files", []), "files")

        # review or flag_for_human must be present
        if "review" not in change and "flag_for_human" not in change and not change.get("error"):
            raise ResultFormatError("Change must have either 'review' or 'flag_for_human'")

        review = None
        if "review" in change and change["review"] is not None:
            r = change["review"]
            if not isinstance(r, dict):
                raise ResultFormatError("review must be an object")
            allowed_r = {"risk", "summary", "what_to_test", "evidence_paths"}
            if set(r.keys()) - allowed_r:
                raise ResultFormatError(f"Unknown review fields: {sorted(set(r.keys()) - allowed_r)}")
            risk = _check_risk(r.get("risk"), "risk")
            summary = _check_str(r.get("summary", ""), MAX_SUMMARY_LEN, "summary")
            what_to_test = _check_str(r.get("what_to_test", ""), MAX_WHAT_TO_TEST_LEN, "what_to_test")
            evidence = _check_str_list(r.get("evidence_paths", []), "evidence_paths")
            review = {
                "risk": risk,
                "summary": summary,
                "what_to_test": what_to_test,
                "evidence_paths": evidence,
            }

        flag = None
        if "flag_for_human" in change and change["flag_for_human"] is not None:
            f = change["flag_for_human"]
            if not isinstance(f, dict):
                raise ResultFormatError("flag_for_human must be an object")
            allowed_f = {"reason"}
            if set(f.keys()) - allowed_f:
                raise ResultFormatError(f"Unknown flag fields: {sorted(set(f.keys()) - allowed_f)}")
            reason = _check_str(f.get("reason", ""), MAX_FLAG_REASON_LEN, "reason")
            flag = {"reason": reason}

        validated_changes.append({
            "sha": sha,
            "title": title,
            "message": message,
            "files": files,
            "review": review,
            "flag_for_human": flag,
            "error": change.get("error"),
        })

    data["changes"] = validated_changes

    # model info must be present and well-formed
    model = data.get("model")
    if not isinstance(model, dict):
        raise ResultFormatError("model info is required")
    allowed_m = {"id", "requested", "returned", "cost"}
    if set(model.keys()) - allowed_m:
        raise ResultFormatError(f"Unknown model fields: {sorted(set(model.keys()) - allowed_m)}")
    if not isinstance(model.get("id"), str) or not model["id"].endswith(":free"):
        raise ResultFormatError("model.id must end with :free (e.g. 'xyz:free')")
    if not isinstance(model.get("requested"), str) or not isinstance(model.get("returned"), str):
        raise ResultFormatError("model.requested and model.returned must be strings")
    if not isinstance(model.get("cost"), (int, float)) or model["cost"] < 0:
        raise ResultFormatError("model.cost must be a non-negative number")

    return data


def validate_model_info(model: Any) -> dict:
    """Validate the model info block of a result file."""
    if not isinstance(model, dict):
        raise ResultFormatError("model info is required")
    allowed_m = {"id", "requested", "returned", "cost"}
    if set(model.keys()) - allowed_m:
        raise ResultFormatError(f"Unknown model fields: {sorted(set(model.keys()) - allowed_m)}")
    if not isinstance(model.get("id"), str) or not model["id"].endswith(":free"):
        raise ResultFormatError("model.id must end with :free")
    if not isinstance(model.get("requested"), str) or not isinstance(model.get("returned"), str):
        raise ResultFormatError("model.requested and model.returned must be strings")
    if not isinstance(model.get("cost"), (int, float)) or model["cost"] < 0:
        raise ResultFormatError("model.cost must be a non-negative number")
    return model
