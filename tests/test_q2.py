"""Q2 tests: Agent loop with fake model and real-model guards.

Tests use only the FAKE model. No real OpenRouter calls in CI.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from odoo_change_watch import (
    _fake_model,
    _agent_tools,
    agent_loop,
)
from odoo_change_watch._agent_tools import execute_tool_call, ToolError
from odoo_change_watch._github_changes import Change


def test_agent_tools_execute_get_change():
    """get_change returns cleaned message + file list."""
    ctx = {
        "files": ["addons/account/models/tax.py", "addons/account/views/views.xml"],
        "message": "Fix tax\n\nSigned-off-by: Dev <dev@test.com>",
        "diffs": {},
        "read_files": set(),
    }
    content, final = execute_tool_call("get_change", {}, ctx)
    data = json.loads(content)
    assert "Signed-off-by" not in data["message"]
    assert "dev@test.com" not in data["message"]
    assert len(data["files"]) == 2
    assert final is None
    print("PASS: test_agent_tools_execute_get_change")


def test_agent_tools_execute_get_file_diff():
    """get_file_diff rejects unknown paths and reads known paths."""
    ctx = {
        "files": ["addons/account/models/tax.py"],
        "message": "Fix tax",
        "diffs": {},
        "read_files": set(),
    }
    # Reject unknown path
    try:
        execute_tool_call("get_file_diff", {"path": "secret_file.py"}, ctx)
        assert False, "Should have raised ToolError"
    except ToolError:
        pass
    # Accept known path
    content, final = execute_tool_call("get_file_diff", {"path": "addons/account/models/tax.py"}, ctx)
    assert "diff" in content or "unavailable" in content
    assert "addons/account/models/tax.py" in ctx["read_files"]
    assert final is None
    print("PASS: test_agent_tools_execute_get_file_diff")


def test_agent_tools_submit_review_requires_diff():
    """submit_review requires at least one diff read."""
    ctx = {
        "files": ["addons/account/models/tax.py"],
        "message": "Fix tax",
        "diffs": {},
        "read_files": set(),  # nothing read yet
    }
    try:
        execute_tool_call("submit_review", {
            "risk": "low",
            "summary": "test",
            "what_to_test": "test",
            "evidence_paths": ["addons/account/models/tax.py"],
        }, ctx)
        assert False, "Should have raised ToolError (no diff read)"
    except ToolError as e:
        assert "diff" in str(e).lower()
    print("PASS: test_agent_tools_submit_review_requires_diff")


def test_agent_tools_submit_review_evidence_must_be_read():
    """submit_review rejects evidence paths not read via get_file_diff."""
    ctx = {
        "files": ["addons/account/models/tax.py"],
        "message": "Fix tax",
        "diffs": {},
        "read_files": set(),
    }
    # Read one file
    execute_tool_call("get_file_diff", {"path": "addons/account/models/tax.py"}, ctx)
    # Try to use evidence for a different file not read
    try:
        execute_tool_call("submit_review", {
            "risk": "low",
            "summary": "test",
            "what_to_test": "test",
            "evidence_paths": ["addons/account/other.py"],  # NOT read
        }, ctx)
        assert False, "Should have raised ToolError"
    except ToolError:
        pass
    print("PASS: test_agent_tools_submit_review_evidence_must_be_read")


def test_agent_tools_flag_for_human():
    """flag_for_human accepts valid reason."""
    ctx = {
        "files": ["addons/account/models/tax.py"],
        "message": "Fix tax",
        "diffs": {},
        "read_files": set(),
    }
    content, final = execute_tool_call("flag_for_human", {"reason": "Unclear change"}, ctx)
    assert final["flag_for_human"]["reason"] == "Unclear change"
    assert final["review"] is None
    print("PASS: test_agent_tools_flag_for_human")


def test_model_client_rejects_paid_model():
    """ModelClient refuses any model not ending with :free."""
    import os
    # Temporarily set a paid model env var
    os.environ["ANTHROPIC_MODEL"] = "gpt-4"
    os.environ["OPENROUTER_API_KEY"] = "sk-or-test123"
    try:
        client = agent_loop.ModelClient()
        assert False, "Should have raised ValueError for paid model"
    except ValueError as e:
        assert ":free" in str(e)
    finally:
        os.environ["ANTHROPIC_MODEL"] = ""
        os.environ["OPENROUTER_API_KEY"] = ""
    print("PASS: test_model_client_rejects_paid_model")


def test_fake_model_id_ends_with_free():
    """Fake model id ends with :free."""
    fake = _fake_model.FakeModel()
    assert fake.id.endswith(":free")
    print("PASS: test_fake_model_id_ends_with_free")


def test_agent_loop_runs_with_fake_model():
    """Full agent loop executes end-to-end with fake model (no API key)."""
    client = agent_loop.ModelClient()  # no OPENROUTER_API_KEY -> fake
    assert client._is_fake

    change = Change(
        sha="abc123def456",
        title="Fix tax rounding",
        message="Fix tax calculation rounding",
        branch="19.0",
        files=["addons/account/models/tax.py"],
        date="2024-01-15T10:30:00Z",
        repo="odoo/odoo",
    )

    result = agent_loop._run_agent_on_change(client, change)
    assert "sha" in result
    assert result.get("review") or result.get("flag_for_human")
    assert result.get("tool_rounds", 0) > 0
    print("PASS: test_agent_loop_runs_with_fake_model")


def run_all_tests():
    """Run all Q2 tests."""
    print("Running Q2 tests...\n")

    test_agent_tools_execute_get_change()
    test_agent_tools_execute_get_file_diff()
    test_agent_tools_submit_review_requires_diff()
    test_agent_tools_submit_review_evidence_must_be_read()
    test_agent_tools_flag_for_human()
    test_model_client_rejects_paid_model()
    test_fake_model_id_ends_with_free()
    test_agent_loop_runs_with_fake_model()

    print("\nALL Q2 TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()


def test_agent_loop_handles_real_format_tool_calls():
    """Real model responses use openai SDK tool_call shape; loop must execute them."""
    change = Change(
        sha="abc123def456",
        title="Fix tax rounding",
        message="Fix tax calculation rounding",
        branch="19.0",
        files=["addons/account/models/tax.py"],
        date="2024-01-15T10:30:00Z",
        repo="odoo/odoo",
    )

    def tc(id, name, args):
        return {"id": id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}

    responses = [
        {"id": "c1", "model": "m:free", "choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [tc("call_1", "get_change", {})]}, "finish_reason": "tool_calls"}]},
        {"id": "c2", "model": "m:free", "choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [tc("call_2", "get_file_diff", {"path": "addons/account/models/tax.py"})]}, "finish_reason": "tool_calls"}]},
        {"id": "c3", "model": "m:free", "choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [tc("call_3", "submit_review", {"risk": "low", "summary": "s", "what_to_test": "t", "evidence_paths": ["addons/account/models/tax.py"]})]}, "finish_reason": "tool_calls"}]},
    ]

    class RealFormatClient:
        def chat_with_tools(self, messages, tools, **kwargs):
            return responses.pop(0)

    result = agent_loop._run_agent_on_change(RealFormatClient(), change)
    assert "sha" in result
    assert result.get("review") or result.get("flag_for_human")
    print("PASS: test_agent_loop_handles_real_format_tool_calls")




class SDKResponse:
    def __init__(self, model="baidu/ernie-5.5-flash-preview:free", tool_calls=None,
                 finish_reason="stop", content=""):
        self.model = model
        self.choices = [type("C", (), {})()]
        self.choices[0].message = type("M", (), {})()
        self.choices[0].message.tool_calls = tool_calls or []
        self.choices[0].message.content = content
        self.choices[0].finish_reason = finish_reason
        self.usage = type("U", (), {})()
        self.usage.total_cost = 0.0
        self.id = "chatcmpl-test"


class SDKToolCall:
    def __init__(self, id, name, arguments):
        self.id = id
        self.function = type("F", (), {})()
        self.function.name = name
        self.function.arguments = arguments


def test_A_real_model_tool_calls_not_ignored():
    """A: real ModelClient must return tool calls in the shape the loop reads."""
    import os
    os.environ["OPENROUTER_API_KEY"] = "sk-or-test123"
    os.environ["ANTHROPIC_MODEL"] = "baidu/ernie-5.5-flash-preview:free"
    try:
        client = agent_loop.ModelClient()
        # replace client with fake
        class FakeCompletions:
            def create(self, **kwargs):
                return SDKResponse(tool_calls=[SDKToolCall("call_1", "get_change", "{}")])
        class FakeClientObj:
            def __init__(self):
                self.chat = type("H", (), {})()
                self.chat.completions = FakeCompletions()
        client.client = FakeClientObj()
        resp = client.chat_with_tools([{"role": "user", "content": "x"}])
        # resp must have tool_calls in the shape the loop reads
        tc = resp["tool_calls"][0]
        assert tc["id"] == "call_1"
        assert tc["function"]["name"] == "get_change"
        assert tc["function"]["arguments"] == "{}"
    finally:
        os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ.pop("ANTHROPIC_MODEL", None)
    print("PASS: test_A_real_model_tool_calls_not_ignored")


def _resp_with_tool_calls(tool_calls, finish_reason="tool_calls"):
    return {
        "id": "c", "model": "m:free",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": tool_calls}, "finish_reason": finish_reason}],
        "usage": {"total_cost": 0.0},
    }


def _tc(id, name, args):
    return {"id": id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def test_B_no_tool_calls_sends_one_reminder_then_flags():
    """B: two consecutive no-tool-call replies -> flag_for_human."""
    change = Change(sha="abc123def456", title="T", message="m", branch="19.0",
                     files=["addons/account/models/tax.py"],
                     date="2024-01-15T10:30:00Z", repo="odoo/odoo")

    class NoToolClient:
        def __init__(self):
            self.n = 0
        def chat_with_tools(self, messages, tools, **kwargs):
            self.n += 1
            return _resp_with_tool_calls([])  # no tool calls

    result = agent_loop._run_agent_on_change(NoToolClient(), change)
    assert result.get("flag_for_human") is not None, result
    print("PASS: test_B_no_tool_calls_sends_one_reminder_then_flags")


def test_C_finish_reason_length_flags():
    """C: finish_reason=length -> flag_for_human, tool calls not run."""
    change = Change(sha="abc123def456", title="T", message="m", branch="19.0",
                     files=["addons/account/models/tax.py"],
                     date="2024-01-15T10:30:00Z", repo="odoo/odoo")

    bad = _resp_with_tool_calls([_tc("call_1", "get_change", {})], finish_reason="length")

    class CClient:
        def __init__(self):
            self.calls = 0

        def chat_with_tools(self, messages, tools, **kwargs):
            self.calls += 1
            return bad

    cclient = CClient()
    result = agent_loop._run_agent_on_change(cclient, change)
    assert result.get("flag_for_human") is not None
    assert "finish_reason=length" in result["flag_for_human"]["reason"]
    assert cclient.calls == 1
    print("PASS: test_C_finish_reason_length_flags")


def test_D_diff_unavailable_becomes_flag():
    """D: submit_review citing a file whose diff is '(diff unavailable)' -> flag_for_human."""
    change = Change(sha="abc123def456", title="T", message="m", branch="19.0",
                     files=["addons/account/models/tax.py"],
                     date="2024-01-15T10:30:00Z", repo="odoo/odoo")

    responses = [
        _resp_with_tool_calls([_tc("call_1", "get_file_diff", {"path": "addons/account/models/tax.py"})]),
        _resp_with_tool_calls([_tc("call_2", "submit_review", {"risk": "low", "summary": "s", "what_to_test": "t", "evidence_paths": ["addons/account/models/tax.py"]})]),
    ]

    class DiffClient:
        def chat_with_tools(self, messages, tools, **kwargs):
            return responses.pop(0)

    # diffs: file exists but diff is unavailable string
    diffs = {"addons/account/models/tax.py": "(diff unavailable)"}
    result = agent_loop._run_agent_on_change(DiffClient(), change, diffs=diffs)
    assert result.get("flag_for_human") is not None, result
    print("PASS: test_D_diff_unavailable_becomes_flag")


def test_A2_real_client_full_loop_gives_review():
    """Tool calls from the REAL ModelClient must reach the loop and give a review."""
    import os
    os.environ["OPENROUTER_API_KEY"] = "sk-or-test-not-real"
    os.environ["ANTHROPIC_MODEL"] = "baidu/ernie-5.5-flash-preview:free"
    try:
        client = agent_loop.ModelClient()
        path = "addons/account/models/tax.py"
        replies = [
            SDKResponse(tool_calls=[SDKToolCall("c1", "get_change", "{}")], finish_reason="tool_calls"),
            SDKResponse(tool_calls=[SDKToolCall("c2", "get_file_diff", json.dumps({"path": path}))], finish_reason="tool_calls"),
            SDKResponse(tool_calls=[SDKToolCall("c3", "submit_review", json.dumps({"risk": "low", "summary": "s", "what_to_test": "t", "evidence_paths": [path]}))], finish_reason="tool_calls"),
        ]

        class FakeCompletions:
            def create(self, **kwargs):
                return replies.pop(0)

        fake = type("FakeClientObj", (), {})()
        fake.chat = type("H", (), {})()
        fake.chat.completions = FakeCompletions()
        client.client = fake
        change = Change(sha="a" * 40, title="Fix tax rounding",
                        message="Fix tax rounding", branch="19.0", files=[path],
                        date="2026-12-01T10:00:00Z", repo="odoo/odoo")
        result = agent_loop._run_agent_on_change(
            client, change, {path: "@@ -1 +1 @@\n-a\n+b"})
        assert result["review"] is not None, result
        assert result["review"]["risk"] == "low"
        assert replies == []
    finally:
        os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ.pop("ANTHROPIC_MODEL", None)
