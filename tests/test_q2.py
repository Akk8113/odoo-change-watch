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


