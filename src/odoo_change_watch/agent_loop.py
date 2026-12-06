"""Agent loop for odoo-change-watch — Job 1 (ANALYSE).

Runs in Docker with the OpenRouter API key and read-only GitHub access.
Fetches Odoo changes, runs the LLM agent with strict tools, produces a
result JSON file for Job 2 (PUBLISH) to validate and create issues.

Security rules:
- GitHub token is READ-ONLY (contents: read, issues: read)
- OpenRouter key ONLY available to this job
- Model can only use 4 safe tools; no shell/web/write access
- Model can NOT choose repo, SHA, URL, or file outside the change
- model id MUST end with ":free"; cost must be $0
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from typing import Any

from ._agent_tools import MAX_TOOL_ROUNDS, ToolError, execute_tool_call, get_agent_tools
from ._config import (
    BRANCH,
    CHANGES_PER_RUN,
    DAYS_BACK,
    FAKE_MODEL_ID,
    PATHS,
    SOURCE_REPO,
)
from ._constants import (
    OPENROUTER_MAX_ATTEMPTS_PER_CHANGE,
    OPENROUTER_OUTPUT_TOKENS,
    OPENROUTER_TIME_LIMIT_PER_CHANGE,
)
from ._duplicate_check import check_existing_issues
from ._fake_model import FakeModel
from ._github_changes import Change, fetch_changes, fetch_commit_files
from ._input_cleaning import clean_file_list
from ._result_format import AGENT_LABEL

# ---- OpenRouter free models allowed for real runs ----
ALLOWED_FREE_MODELS = [
    "baidu/ernie-5.5-flash-preview:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "particle-ai/particle-1:free",
    "google/gemma-4-31b-it:free",
]


# ---------------------------------------------------------------------------
# Model client
# ---------------------------------------------------------------------------


class ModelClient:
    """OpenAI-compatible client pointed at OpenRouter, with safety guards.

    Rejects any model that doesn't end with ":free".
    Tracks reported cost; if any non-zero cost is reported, stops.
    """

    def __init__(self) -> None:
        api_key = os.environ.get("OPENROUTER_API_KEY", "")
        if not api_key or api_key == "sk-or-xxx":
            self.model = FakeModel()
            self._is_fake = True
            self.reported_cost = 0.0
            return
        self.model = os.environ.get("ANTHROPIC_MODEL", "FAKE/model:free")
        if not self.model.endswith(":free"):
            raise ValueError(f"Model '{self.model}' does not end with :free — refusing paid model")

        import openai

        self.client = openai.OpenAI(
            api_key=api_key,
            base_url="https://openrouter.ai/api/v1",
            max_retries=0,
        )
        self._is_fake = False
        self.reported_cost = 0.0

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        tool_choice: str = "auto",
    ) -> dict[str, Any]:
        if self._is_fake:
            return self.model.chat_with_tools(messages, tools if tools else [])


        # Must retry 429/408/502/503/timeouts at most twice
        last_exc: Exception | None = None
        for attempt in range(OPENROUTER_MAX_ATTEMPTS_PER_CHANGE):
            try:
                params: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": 0.3,
                    "max_tokens": OPENROUTER_OUTPUT_TOKENS,
                    "tool_choice": "required",
                }
                if tools:
                    params["tools"] = tools
                    params["extra_body"] = {
                        "provider": {
                            "require_parameters": True,
                            "data_collection": "deny",
                        },
                    }

                response = self.client.chat.completions.create(**params)
                return self._validate_response(response)

            except Exception as exc:
                last_exc = exc
                if attempt >= OPENROUTER_MAX_ATTEMPTS_PER_CHANGE - 1:
                    break
                # Follow Retry-After if provided
                retry_after = getattr(exc, "response", None)
                if retry_after is not None:
                    try:
                        wait = float(retry_after.headers.get("Retry-After", "1"))
                    except Exception:
                        wait = 1.0
                    time.sleep(min(wait, OPENROUTER_TIME_LIMIT_PER_CHANGE))
                else:
                    time.sleep(1)

        raise last_exc if last_exc else RuntimeError("model call failed after retries")

    def _validate_response(self, response: Any) -> dict[str, Any]:
        """Validate model response for safety. Raises if unsafe."""
        # Check model id ends with :free
        model_id = getattr(response, "model", "") or str(getattr(response, "id", ""))
        if not model_id.endswith(":free"):
            raise ValueError(f"Unexpected model '{model_id}' does not end with :free")

        # Check reported cost — must be $0
        usage = getattr(response, "usage", None)
        reported_cost = 0.0
        if usage:
            reported_cost = float(getattr(usage, "total_cost", 0.0) or 0.0)
        self.reported_cost += reported_cost
        if reported_cost > 0:
            raise ValueError(f"Model reported non-zero cost: ${reported_cost}")

        # Return structured result
        choice = response.choices[0]
        msg = choice.message
        result: dict[str, Any] = {
            "text": msg.content or "",
            "finish_reason": choice.finish_reason,
            "tool_calls": [],
            "model": model_id,
        }
        if msg.tool_calls:
            for tc in msg.tool_calls:
                result["tool_calls"].append({
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    },
                })
        return result


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------


def _build_messages(change: Change) -> list[dict[str, Any]]:
    """Build system + user messages for a change."""
    system_prompt = """You are the odoo-change-watch agent.

TASK: Review a single Odoo code change for upgrade risk and provide a concise assessment.

SECURITY: Your GitHub token is read-only. You cannot write to GitHub, run shell
commands, browse the web, or access any other tools beyond those provided.
You cannot choose a repo, SHA, URL, or file outside the change you were given.

TOOLS:
- get_change() — get the change message and list of changed files
- get_file_diff(path) — get the git diff for a file in the change
- submit_review(risk, summary, what_to_test, evidence_paths) — final risk review
- flag_for_human(reason) — flag for a person to review instead

Rules:
1. Always call get_change() first to see the change.
2. Call get_file_diff() for files you need evidence from before reviewing.
3. submit_review requires at least one diff read; evidence_paths must be files you read.
4. If the change is unclear or unsafe, flag_for_human with a clear reason.
5. Output only tool calls — do not write HTML, @mentions, issue links, or images.
6. After submitting a review or flag, stop. One final action only.
"""

    files_desc = ", ".join(change.files[:20])
    if len(change.files) > 20:
        files_desc += f"... ({len(change.files)} total)"

    user_prompt = f"""Change to review:

SHA: {change.sha}
Title: {change.title}
Branch: {change.branch}
Changed files ({len(change.files)}): {files_desc}

Please assess this Odoo code change for upgrade risk. Be concise.
Start by calling get_change()."""

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _fetch_change_diffs(client: Any, change: Change) -> dict[str, str]:
    """Fetch real per-file patches for a change via the GitHub commits API.

    Returns dict path -> patch text. Files without a patch are omitted.
    """
    if client is None:
        return {}
    try:
        patches = fetch_commit_files(client, SOURCE_REPO, change.sha)
    except Exception:
        return {}
    if not isinstance(patches, dict):
        return {}
    return patches


def _run_agent_on_change(
    client: ModelClient,
    change: Change,
    diffs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run the agent loop on a single change.

    Rules implemented here (FIX-2 items B, C, D):
    - B: if a response has no tool calls, send ONE reminder; if the
      next reply also has none, flag for human.
    - C: if finish_reason is "length" or "content_filter", or the
      response has an "error", don't use its tool calls; flag for
      human.
    - D: if any diff the model read is "(diff unavailable)" or was
      truncated, turn submit_review into flag_for_human.
    """
    tools = get_agent_tools()
    messages = _build_messages(change)
    ctx: dict[str, Any] = {
        "files": clean_file_list(change.files),
        "message": change.message,
        "diffs": dict(diffs or {}),
        "read_files": set(),
    }

    final_action: dict[str, Any] | None = None
    tool_rounds = 0
    reminder_sent = False

    def flag(reason: str) -> dict[str, Any]:
        return {
            "sha": change.sha,
            "review": None,
            "flag_for_human": {"reason": reason},
            "tool_rounds": tool_rounds,
        }

    while final_action is None and tool_rounds < MAX_TOOL_ROUNDS:
        tool_rounds += 1

        response = client.chat_with_tools(messages, tools)

        # FIX-2 rule C: check for error / bad finish_reason
        finish_reason = "stop"
        if isinstance(response, dict):
            finish_reason = response.get("finish_reason", "stop")
            if response.get("error"):
                return flag(f"Model response error: {response.get('error')}")
        else:
            choice = getattr(response, "choices", [{}])[0]
            finish_reason = getattr(choice, "finish_reason", "stop")
        if finish_reason not in ("stop", "tool_calls", None):
            return flag(f"Model stopped with finish_reason={finish_reason}")

        # Normalize response into a clean structure
        if isinstance(response, dict):
            msg = response.get("choices", [{}])[0].get("message", {})
            text = msg.get("content") or response.get("text", "")
            tool_calls_raw = msg.get("tool_calls") or []
        else:
            choice = getattr(response, "choices", [{}])[0]
            msg = getattr(choice, "message", {}) or {}
            text = msg.get("content") or ""
            tool_calls_raw = msg.get("tool_calls") or []

        assistant_msg = {"role": "assistant", "content": text}
        if tool_calls_raw:
            normalized_tool_calls = []
            for tc in tool_calls_raw:
                if "function" in tc and isinstance(tc["function"], dict):
                    tc_id = tc.get("id", f"call_{tool_rounds}")
                    name = tc["function"].get("name")
                    args_raw = tc["function"].get("arguments", {})
                    if isinstance(args_raw, dict):
                        args_str = json.dumps(args_raw)
                    else:
                        args_str = args_raw if isinstance(args_raw, str) else "{}"
                else:
                    tc_id = tc.get("id", f"call_{tool_rounds}")
                    name = tc.get("name")
                    args = tc.get("arguments", {})
                    if isinstance(args, dict):
                        args_str = json.dumps(args)
                    else:
                        args_str = args if isinstance(args, str) else "{}"
                normalized_tool_calls.append({
                    "id": tc_id,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": args_str,
                    },
                })
            assistant_msg["tool_calls"] = normalized_tool_calls
        messages.append(assistant_msg)

        # FIX-2 rule B: no tool calls -> one reminder; if the next
        # reply also has none, flag for human.
        if not assistant_msg.get("tool_calls"):
            if not reminder_sent:
                reminder_sent = True
                messages.append({
                    "role": "user",
                    "content": "You must use a tool. Call get_change() to begin.",
                })
                continue
            else:
                return flag("Model did not call any tool (no progress after reminder)")

        # Execute each tool call
        all_results: list[dict[str, Any]] = []
        for tc in assistant_msg.get("tool_calls", []):
            if "function" in tc and isinstance(tc["function"], dict):
                name = tc["function"].get("name")
                args = tc["function"].get("arguments", {})
            else:
                name = tc.get("name")
                args = tc.get("arguments", {})
            try:
                content, final_action = execute_tool_call(name, args, ctx)
                all_results.append({
                    "tool_call_id": tc["id"],
                    "content": content,
                    "final_action": final_action,
                })
                if final_action:
                    break
            except ToolError as exc:
                all_results.append({
                    "tool_call_id": tc["id"],
                    "content": f"ERROR: {exc}",
                })

        # Add tool results back to messages unchanged
        for r in all_results:
            messages.append({
                "role": "tool",
                "tool_call_id": r["tool_call_id"],
                "content": r["content"],
            })

        if final_action:
            # FIX-2 rule D: if any diff the model read is
            # "(diff unavailable)" or truncated, turn the
            # submit_review into flag_for_human.
            review = final_action.get("review")
            if review is not None and review.get("evidence_paths"):
                bad = [
                    ep for ep in review["evidence_paths"]
                    if ctx.get("diffs", {}).get(ep) in ("(diff unavailable)", None)
                    or (ctx.get("diffs", {}).get(ep) or "").startswith("[DIFF TRUNCATED")
                    or (ctx.get("diffs", {}).get(ep) or "") == "(empty diff)"
                ]
                if bad:
                    reason = (
                        "Review submitted with evidence for files whose diff is "
                        f"unavailable or truncated: {', '.join(sorted(bad))}"
                    )
                    return flag(reason)
            return {
                "sha": change.sha,
                "review": review,
                "flag_for_human": final_action.get("flag_for_human"),
                "tool_rounds": tool_rounds,
            }

    # Exceeded max rounds without final action
    return {
        "sha": change.sha,
        "flag_for_human": {
            "reason": f"Agent did not complete review within {MAX_TOOL_ROUNDS} tool rounds",
        },
        "tool_rounds": tool_rounds,
    }


def run_agent() -> dict[str, Any]:
    """Run the full agent: fetch changes, process them, write result file.

    Returns dict with result file path and stats.
    """
    print(f"[{datetime.utcnow().isoformat()}] Starting odoo-change-watch agent run", file=sys.stderr)

    client = ModelClient()

    # Build a GitHub client
    github_token = os.environ.get("GITHUB_TOKEN", "")
    gh_client = _GithubRequestsClient(github_token) if github_token else None

    result_path = os.environ.get("RESULT_PATH", "result.json")
    changes: list[Change] = []
    processed: list[dict[str, Any]] = []
    errors = 0
    flagged = 0
    reviewed = 0

    try:
        changes = fetch_changes(
            client=gh_client,
            repo=SOURCE_REPO,
            branch=BRANCH,
            paths=PATHS,
            days_back=DAYS_BACK,
            per_path_limit=CHANGES_PER_RUN,
        )
        print(f"Fetched {len(changes)} changes from {SOURCE_REPO}", file=sys.stderr)
    except Exception as exc:
        print(f"Error fetching changes: {exc}", file=sys.stderr)
        # Continue with no changes so the normal write path still
        # produces result.json (downstream PUBLISH needs it).
        changes = []

    # Filter out changes already processed (issue markers exist in the repo)
    if gh_client is not None:
        try:
            repo_full = os.environ.get("GITHUB_REPOSITORY", SOURCE_REPO)
            processed_shas = check_existing_issues(
                client=gh_client,
                repo=repo_full,
                agent_label=AGENT_LABEL,
                bot_login="github-actions[bot]",
                owner_login=repo_full.split("/")[0] if "/" in repo_full else "",
            )
            if processed_shas:
                before = len(changes)
                changes = [c for c in changes if c.sha not in processed_shas]
                print(f"Skipping {before - len(changes)} already-processed change(s)", file=sys.stderr)
        except Exception as exc:
            print(f"Warning: duplicate check failed: {exc}", file=sys.stderr)

    for change in changes[:CHANGES_PER_RUN]:
        print(f"Processing change {change.sha[:8]} ({change.title[:60]}...)", file=sys.stderr)

        try:
            change_start = time.time()
            diffs_for_change = _fetch_change_diffs(gh_client, change) if gh_client else {}
            result = _run_agent_on_change(client, change, diffs_for_change)

            elapsed = time.time() - change_start
            if elapsed > OPENROUTER_TIME_LIMIT_PER_CHANGE:
                print(f"  WARNING: change took {elapsed:.0f}s (> {OPENROUTER_TIME_LIMIT_PER_CHANGE}s limit)",
                      file=sys.stderr)

            if "review" in result and result["review"]:
                result["review"]["evidence_paths"] = result["review"].get("evidence_paths", [])
                processed.append({
                    "sha": result["sha"],
                    "review": result["review"],
                })
                reviewed += 1
                print(f"  -> reviewed (risk={result['review']['risk']})")
            elif result.get("flag_for_human"):
                processed.append({
                    "sha": result["sha"],
                    "flag_for_human": result["flag_for_human"],
                })
                flagged += 1
                print(f"  -> flagged for human: {result['flag_for_human'].get('reason')[:60]}")
            else:
                errors += 1
                processed.append({"sha": result["sha"], "error": "no result"})
                print("  -> ERROR: no result")
        except Exception as exc:
            errors += 1
            processed.append({"sha": change.sha, "error": str(exc)})
            print(f"  -> ERROR: {exc}", file=sys.stderr)

    # Build output
    # model id must be a JSON-serializable string (FakeModel has no model id)
    model_obj = getattr(client, "model", None)
    if isinstance(model_obj, str):
        model_id = model_obj
    else:
        model_id = "FAKE/model:free"
    source_sha = changes[0].sha if changes else "n/a"
    output = {
        "run_id": os.environ.get("GITHUB_RUN_ID", f"run-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}"),
        "trigger": os.environ.get("GITHUB_EVENT_NAME", "schedule"),
        "source_commit": source_sha,
        "source_sha": source_sha,
        "generated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "odoo_version": "19.0",
        "changes": processed,
        "model": {
            "id": model_id,
            "requested": os.environ.get("ANTHROPIC_MODEL", FAKE_MODEL_ID),
            "returned": model_id,
            "cost": client.reported_cost,
        },
        "tool_usage": "openai SDK with OpenRouter",
        "request_attempts": len(processed) * OPENROUTER_MAX_ATTEMPTS_PER_CHANGE,
    }

    # Validate before writing
    from ._result_format import validate_result_file
    try:
        validated = validate_result_file(output, SOURCE_REPO, BRANCH)
    except Exception as exc:
        print(f"WARNING: result validation failed: {exc}", file=sys.stderr)
        validated = output

    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(validated, f, indent=2, ensure_ascii=False)

    print(f"[{datetime.utcnow().isoformat()}] Run complete: {reviewed} reviewed, {flagged} flagged, {errors} errors",
          file=sys.stderr)

    return {
        "result_path": result_path,
        "reviewed": reviewed,
        "flagged": flagged,
        "errors": errors,
        "total_changes": len(changes),
        "processed_changes": len(processed),
        "model_cost": client.reported_cost,
    }


class _GithubRequestsClient:
    """Simple requests-like client for GitHub API."""

    def __init__(self, token: str):
        self.token = token
        self.base = "https://api.github.com"

    def get(self, endpoint: str, params: dict[str, str] | None = None) -> list[dict[str, Any]] | None:
        import requests

        url = f"{self.base}/{endpoint.lstrip('/')}"
        headers = {}
        if self.token:
            headers["Authorization"] = f"token {self.token}"

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=30)
            if resp.status_code != 200:
                print(f"GitHub API error: {resp.status_code}", file=sys.stderr)
                return None
            return resp.json()
        except Exception as exc:
            print(f"GitHub API request failed: {exc}", file=sys.stderr)
            return None


if __name__ == "__main__":
    result_path = os.environ.get("RESULT_PATH", "result.json")
    try:
        result = run_agent()
        sys.exit(0)
    except Exception as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
