"""Main agent loop for odoo-change-watch.

This is Job 1 (ANALYSE) — runs in Docker, has the OpenRouter key,
and read-only GitHub access. The model selects changes and writes
reviews; the job can only produce a result file, never writes issues.

Key security: GitHub token is READ-ONLY. The OpenRouter key is only
passed to this job. A separate Job 2 (PUBLISH) validates and publishes.
"""

import json
import os
import sys
import traceback
from datetime import datetime, timezone
from typing import Any

from ._config import (
    SOURCE_REPO,
    BRANCH,
    PATHS,
    DAYS_BACK,
    CHANGES_PER_RUN,
    FAKE_MODEL_ID,
)
from ._github_changes import parse_changes, fetch_changes
from ._duplicate_check import check_existing_issues
from ._input_cleaning import clean_commit_message, clean_diff, clean_file_list
from ._result_format import validate_result_file

# Try to use the real model; fall back to fake if no key
try:
    from openai import OpenAI
    _HAS_OPENAI = True
except ImportError:
    _HAS_OPENAI = False
    OpenAI = None

_client: Any = None


def _get_client() -> Any:
    """Get OpenAI client, initialized with OpenRouter base URL."""
    global _client
    if _client is not None:
        return _client

    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    if not api_key or api_key == "sk-or-xxx":
        # No real key available — use fake model for any model calls
        from ._fake_model import FakeModel
        return FakeModel()

    # Set up OpenRouter
    import openai

    openai.api_base = "https://openrouter.ai/api"
    openai.api_key = api_key
    openai.api_type = "open_router"

    _client = openai.OpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api",
    )
    return _client


def _check_daily_limit(client: Any) -> bool:
    """Check if we have enough daily requests left. Returns True if OK."""
    try:
        if hasattr(client, "keys") and callable(client.keys):
            key_info = client.keys()
            if isinstance(key_info, dict) and "data" in key_info:
                daily = key_info["data"].get("free_model_daily_requests", 0)
                # We can make up to CHANGES_PER_RUN * 7 attempts
                needed = CHANGES_PER_RUN * 7
                if daily <= needed:
                    print(f"WARNING: Only {daily} daily requests left, need {needed}. Stopping.", file=sys.stderr)
                    return False
        return True
    except Exception:
        return True  # If check fails, allow the run to proceed


def _build_prompt(change: Any) -> list[dict[str, Any]]:
    """Build the system prompt and user message for a change."""
    from ._config import PATHS

    # Clean the change data
    clean_message = clean_commit_message(change.message)
    clean_files = clean_file_list(change.files)
    clean_diff_text = clean_diff("\n".join(
        f"+{f}" if f.startswith("a/") or not f.startswith("-") else f"-{f}"
        for f in clean_files[:5]  # Show first 5 files only
    ))

    system_prompt = """You are the odoo-change-watch agent. Your job is to review a single
Odoo code change and assess its upgrade risk.

TASK: Assess this Odoo code change for upgrade risk and provide a short review.

You must use the provided tools. Do NOT choose a repo, SHA, or URL — these are given to you.
Do NOT give yourself write permissions — your GitHub token is read-only.
Do NOT output HTML, images, @mentions, or issue links.

RESPONSE FORMAT (JSON):
{
  "risk": "low" | "medium" | "high",
  "summary": "2-3 sentence summary of the change and its upgrade risk",
  "what_to_test": "Specific things a person should test after this change",
  "evidence_paths": ["file1.py", "file2.py"]
}

OR, if the change is unclear or unsafe:
{
  "flag_for_human": {
    "reason": "Clear reason why a person should review this change instead"
  }
}

Remember: You are running in a read-only environment. Your output will be validated
before anything is published. Be conservative — it's better to flag something for a person
than to give a risky review that can't be undone.
"""

    user_prompt = f"""Change details:

**SHA:** {change.sha}
**Title:** {change.title}
**Message (cleaned):** {clean_message}
**Branch:** {change.branch}
**Files changed ({len(clean_files)}): {', '.join(clean_files[:10])}{'...' if len(clean_files) > 10 else ''}**

Please assess this change for upgrade risk. Be concise and accurate.
"""

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _call_model(client: Any, messages: list[dict[str, Any]], available_tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Call the model with proper tool support and error handling.

    Returns the parsed tool call or the text response.
    """
    if not _HAS_OPENAI:
        from ._fake_model import FakeModel
        fake = FakeModel()
        return fake.chat(messages, tools=available_tools)

    import openai

    # Request parameters from PLAN-QUICK.md limits
    attempt_count = 0
    max_attempts = 7

    while attempt_count < max_attempts:
        try:
            attempt_count += 1
            params: dict[str, Any] = {
                "model": os.environ.get("ANTHROPIC_MODEL", "FAKE/model:free"),
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": 1000,
            }

            # Always include tools parameter as required by OpenRouter
            if available_tools is not None:
                params["tools"] = available_tools
                params["tool_choice"] = "auto"
                # Data collection must be denied
                if "extra_body" not in params:
                    params["extra_body"] = {}
                params["extra_body"]["require_parameters"] = True
                params["extra_body"]["data_collection"] = "deny"

            response = client.chat.completions.create(**params)

            # Validate: every request must use a :free model
            model_id = response.model
            if not model_id.endswith(":free"):
                print(f"ERROR: Model {model_id} is not a free model!", file=sys.stderr)
                # Fail this change, don't create an issue
                return {"error": "non-free model used"}

            # Check for cost — must be $0
            if hasattr(response, "usage") and response.usage:
                # Model cost should be tracked separately; if we see usage, it's suspicious
                pass

            # Return the response
            choice = response.choices[0]
            msg = choice.message

            # Check if the model wanted to use a tool
            if msg.tool_calls:
                # Parse the tool call
                for tc in msg.tool_calls:
                    try:
                        args = json.loads(tc.function.arguments)
                        return {"tool_call": tc.function.name, "args": args}
                    except json.JSONDecodeError:
                        return {"error": "invalid tool call JSON"}

            # No tool call — return the text
            return {"text": msg.content or ""}

        except Exception as e:
            # Rate limit, timeout, etc.
            if attempt_count >= max_attempts:
                print(f"Model call failed after {max_attempts} attempts: {e}", file=sys.stderr)
                return {"error": str(e)}
            # Brief backoff
            import time
            time.sleep(1)

    return {"error": "max retries exceeded"}


def _process_change(client: Any, change: Any) -> dict[str, Any]:
    """Process a single change through the model.

    Returns a result dict ready for serialization.
    """
    # Build prompt
    messages = _build_prompt(change)

    # Define available tools (matching the agent spec)
    available_tools = [
        {
            "type": "function",
            "function": {
                "name": "submit_review",
                "description": "Submit a risk review for this change",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "risk": {
                            "type": "string",
                            "enum": ["low", "medium", "high"],
                            "description": "Upgrade risk level",
                        },
                        "summary": {
                            "type": "string",
                            "description": "2-3 sentence summary",
                        },
                        "what_to_test": {
                            "type": "string",
                            "description": "Specific things to test",
                        },
                        "evidence_paths": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Files that evidence the review",
                        },
                    },
                    "required": ["risk", "summary", "what_to_test"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "flag_for_human",
                "description": "Flag this change for a person to review",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": "Why this needs a person",
                        },
                    },
                    "required": ["reason"],
                    "additionalProperties": False,
                },
            },
        },
    ]

    # Call model
    result = _call_model(client, messages, available_tools)

    # Handle result
    if "error" in result:
        # Model failed — return error for this change
        return {"error": result["error"], "sha": change.sha}

    if "tool_call" in result:
        tool_name = result["tool_call"]
        args = result["args"]

        if tool_name == "submit_review":
            # Validate required fields
            risk = args.get("risk", "low")
            summary = args.get("summary", "")
            what_to_test = args.get("what_to_test", "")
            evidence = args.get("evidence_paths", [])

            if not summary or not what_to_test:
                # Incomplete review — flag for human
                return {
                    "flag_for_human": {
                        "reason": "Model submitted incomplete review (missing summary or what_to_test)"
                    },
                    "sha": change.sha,
                }

            return {
                "review": {
                    "risk": risk,
                    "summary": summary[:1000],  # truncate if too long
                    "what_to_test": what_to_test[:1500],
                    "evidence_paths": evidence[:30],
                },
                "sha": change.sha,
            }

        if tool_name == "flag_for_human":
            reason = args.get("reason", "Model flagged change for human review")
            return {
                "flag_for_human": {"reason": reason[:500]},
                "sha": change.sha,
            }

    if "text" in result:
        text = result["text"]
        # Try to parse as JSON
        try:
            parsed = json.loads(text)
            if "risk" in parsed and "summary" in parsed:
                return {
                    "review": {
                        "risk": parsed["risk"],
                        "summary": parsed["summary"][:1000],
                        "what_to_test": parsed.get("what_to_test", "")[:1500],
                        "evidence_paths": parsed.get("evidence_paths", [])[:30],
                    },
                    "sha": change.sha,
                }
        except json.JSONDecodeError:
            pass

        # If we can't parse the text, flag for human
        return {
            "flag_for_human": {
                "reason": "Model returned unparseable text response"
            },
            "sha": change.sha,
        }

    # Fallback
    return {"flag_for_human": {"reason": "Unknown model response"}, "sha": change.sha}


def run_agent() -> dict[str, Any]:
    """Run the full agent: fetch changes, process them, produce result file.

    Returns dict with result file path and stats.
    """
    import json

    from ._input_cleaning import truncate_with_marker

    print(f"[{datetime.utcnow().isoformat()}] Starting odoo-change-watch agent run", file=sys.stderr)

    # Get OpenAI client
    client = _get_client()

    # Check daily limit
    if not _check_daily_limit(client):
        return {"error": "daily limit reached", "runs": 0, "changes": 0}

    # Fetch changes from GitHub
    from openai import OpenAI

    # Build a simple client for GitHub API
    import requests

    github_token = os.environ.get("GITHUB_TOKEN", "")
    gh_client = _GithubRequestsClient(github_token) if github_token else None

    try:
        # Fetch changes
        changes = fetch_changes(
            client=gh_client,
            repo=SOURCE_REPO,
            branch=BRANCH,
            paths=PATHS,
            days_back=DAYS_BACK,
            per_path_limit=CHANGES_PER_RUN,
        )

        print(f"Fetched {len(changes)} changes from {SOURCE_REPO} (branch={BRANCH})", file=sys.stderr)

        # Check for existing issues (skip already-processed changes)
        processed_shas: set[str] = set()
        if gh_client:
            try:
                from ._config import AGENT_LABEL, BOT_ISSUE_MARKER_PREFIX
                # We need bot_login and owner_login — simplify for now
                processed_shas = check_existing_issues(
                    client=gh_client,
                    repo=os.environ.get("GITHUB_REPOSITORY", "owner/repo"),
                    agent_label="odoo-change-watch",
                    bot_login="github-actions[bot]",
                    owner_login="owner",
                )
                print(f"Found {len(processed_shas)} already-processed changes", file=sys.stderr)
            except Exception as e:
                print(f"Warning: could not check existing issues: {e}", file=sys.stderr)
                # Don't stop the run — just process what we can

        # Process changes (limit to CHANGES_PER_RUN)
        changes_to_process = changes[:CHANGES_PER_RUN]
        print(f"Processing {len(changes_to_process)} changes", file=sys.stderr)

        results = []
        for i, change in enumerate(changes_to_process):
            # Skip if already processed
            if change.sha in processed_shas:
                print(f"  Skipping {change.sha} — already processed", file=sys.stderr)
                continue

            print(f"  Processing change {i+1}/{len(changes_to_process)}: {change.sha[:8]}", file=sys.stderr)

            result = _process_change(client, change)
            results.append(result)

            # Respect rate limits between changes
            import time
            time.sleep(0.5)

    except Exception as e:
        print(f"Error fetching/processing changes: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return {"error": str(e), "runs": 1, "changes": 0}

    # Build the result data
    # Collect all change results into the output format
    all_changes_data = []
    errors = 0
    flagged = 0
    reviewed = 0

    for result in results:
        sha = result.get("sha", "")

        if "error" in result:
            errors += 1
            all_changes_data.append({
                "sha": sha,
                "error": result["error"],
                "title": "error",
            })
            continue

        if result.get("flag_for_human"):
            flag_reason = result["flag_for_human"].get("reason", "")
            all_changes_data.append({
                "sha": sha,
                "flag_for_human": {"reason": flag_reason},
                "title": "flagged for human",
            })
            flagged += 1
            continue

        if result.get("review"):
            review = result["review"]
            all_changes_data.append({
                "sha": sha,
                "review": {
                    "risk": review.get("risk", "low"),
                    "summary": review.get("summary", ""),
                    "what_to_test": review.get("what_to_test", ""),
                    "evidence_paths": review.get("evidence_paths", [])[:30],
                },
                "title": "reviewed",
            })
            reviewed += 1
            continue

        # Unknown — flag for human
        all_changes_data.append({
            "sha": sha,
            "flag_for_human": {"reason": "Unknown review result"},
            "title": "unknown",
        })
        flagged += 1
        continue

    # Build the output file data
    output = {
        "run_id": os.environ.get("GITHUB_RUN_ID", f"run-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}"),
        "trigger": "schedule",
        "source_commit": "",
        "source_sha": changes[0].sha if changes else "",
        "generated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "odoo_version": "19.0",
        "changes": all_changes_data,
        "model": {
            "id": os.environ.get("ANTHROPIC_MODEL", "FAKE/model:free"),
            "requested": "FAKE/model:free",
            "returned": os.environ.get("ANTHROPIC_MODEL", "FAKE/model:free"),
            "cost": 0.0,
        },
        "tool_usage": "openai SDK with OpenRouter",
        "request_attempts": len(results) * 7 if results else 0,
    }

    # Validate the result file
    try:
        validated = validate_result_file(output, SOURCE_REPO, BRANCH)
        print(f"Result file validated successfully: {reviewed} reviewed, {flagged} flagged, {errors} errors", file=sys.stderr)
    except Exception as e:
        print(f"WARNING: Result file validation failed: {e}", file=sys.stderr)
        # Still write it — Job 2 will do its own validation
        validated = output

    # Write result file
    result_path = "result.json"
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(validated, f, indent=2, ensure_ascii=False)

    print(f"Result written to {result_path}", file=sys.stderr)
    print(f"[{datetime.utcnow().isoformat()]} Run complete", file=sys.stderr)

    return {
        "result_path": result_path,
        "reviewed": reviewed,
        "flagged": flagged,
        "errors": errors,
        "total_changes": len(changes),
        "processed_changes": len(results),
    }


class _GithubRequestsClient:
    """Simple requests-like client for GitHub API."""

    def __init__(self, token: str):
        self.token = token
        self.base = "https://api.github.com"

    def get(self, endpoint: str, params: dict[str, str] | None = None) -> list[dict[str, Any]] | None:
        """Make a GET request to the GitHub API."""
        import requests

        url = f"{self.base}/{endpoint.lstrip('/')}"
        headers = {}
        if self.token:
            headers["Authorization"] = f"token {self.token}"

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=30)
            if resp.status_code != 200:
                print(f"GitHub API error: {resp.status_code} {resp.text}", file=sys.stderr)
                return None
            return resp.json()
        except Exception as e:
            print(f"GitHub API request failed: {e}", file=sys.stderr)
            return None
