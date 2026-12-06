"""Tests for Q1: Read changes and create a fake review.

These tests use only the FAKE model and fake GitHub responses. No real keys needed.
"""

import json
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from odoo_change_watch import (
    _config,
    _github_changes,
    _duplicate_check,
    _input_cleaning,
    _result_format,
    _fake_model,
)


def test_config():
    """Test that config values are correct."""
    assert _config.SOURCE_REPO == "odoo/odoo"
    assert _config.BRANCH == "19.0"
    assert "addons/account" in _config.PATHS
    assert _config.CHANGES_PER_RUN == 2
    assert _config.FAKE_MODEL_ID == "FAKE/model:fake"
    print("test_config passed")


def test_fake_model():
    """Test the fake model returns proper structure."""
    fake = _fake_model.FakeModel()
    assert fake.id == "FAKE/model:free"

    # Test chat method
    messages = [{"role": "user", "content": "test"}]
    response = fake.chat(messages)
    assert "choices" in response
    assert response["choices"][0]["message"]["role"] == "assistant"
    assert "FAKE" in response["choices"][0]["message"]["content"]
    print("OK: test_fake_model passed")


def test_clean_commit_message():
    """Test commit message cleaning removes personal info."""
    dirty = """Fix bug in account move

Signed-off-by: John Doe <john@example.com>
Co-authored-by: Jane Smith <jane@example.com>
Reviewed-by: Bob <bob@company.com>

This fixes the issue."""
    clean = _input_cleaning.clean_commit_message(dirty)
    assert "Signed-off-by:" not in clean
    assert "Co-authored-by:" not in clean
    assert "john@example.com" not in clean
    assert "jane@example.com" not in clean
    assert "Fix bug in account move" in clean
    assert "This fixes the issue" in clean
    print("OK: test_clean_commit_message passed")


def test_clean_diff():
    """Test diff cleaning and truncation."""
    small_diff = "diff --git a/test.py b/test.py\n+new line\n-old line"
    clean = _input_cleaning.clean_diff(small_diff)
    assert clean == small_diff

    # Test truncation
    large_diff = "x" * 15000
    truncated = _input_cleaning.clean_diff(large_diff)
    assert "[DIFF TRUNCATED" in truncated
    assert len(truncated) <= _input_cleaning.MAX_DIFF_CHARS + 100
    print("OK: test_clean_diff passed")


def test_clean_file_list():
    """Test file list cleaning and truncation."""
    files = ["addons/account/models/__init__.py", "addons/account/views/foo.xml"]
    clean = _input_cleaning.clean_file_list(files)
    assert clean == files

    # Test truncation
    many_files = [f"addons/account/models/file{i}.py" for i in range(50)]
    clean = _input_cleaning.clean_file_list(many_files)
    assert len(clean) <= _input_cleaning.MAX_FILES + 1  # 30 cleaned + truncated marker
    assert "[TRUNCATED:" in clean[-1]
    print("OK: test_clean_file_list passed")


def test_github_changes_parsing_real_shape():
    """Test parsing with the REAL GitHub list-commits shape.

    commit.tree only has sha/url; files must come from the
    commit detail response (fetched separately).
    """
    fake_response = [
        {
            "sha": "abc123def456",
            "commit": {
                "message": "Fix tax calculation",
                "author": {"date": "2024-01-15T10:30:00Z"},
                "tree": {"sha": "t1", "url": "https://api.github.com/repos/odoo/odoo/git/trees/t1"},
            },
        },
        {
            "sha": "def456ghi789",
            "commit": {
                "message": "Merge branch '19.0' into feature",
                "author": {"date": "2024-01-14T10:30:00Z"},
                "tree": {"sha": "t2", "url": "https://api.github.com/repos/odoo/odoo/git/trees/t2"},
            },
        },
    ]
    changes = _github_changes.parse_changes(fake_response, "19.0", "odoo/odoo")
    shas = [c.sha for c in changes]
    assert "def456ghi789" not in shas  # merge skipped
    assert "abc123def456" in shas
    # files unknown from list response
    assert changes[0].files == []
    print("OK: test_github_changes_parsing_real_shape passed")


def test_duplicate_check_marker():
    """Test extracting SHA from issue marker."""
    body = """Some text

<!-- odoo-change-watch SHA:abcdef1234567890 -->

More text"""
    sha = _duplicate_check._issue_marker_sha(body, "odoo-change-watch")
    assert sha == "abcdef1234567890"

    # Test without marker
    sha2 = _duplicate_check._issue_marker_sha("No marker here", "odoo-change-watch")
    assert sha2 is None

    # Test with wrong label
    sha3 = _duplicate_check._issue_marker_sha(body, "wrong-label")
    assert sha3 is None
    print("OK: test_duplicate_check_marker passed")


def test_result_format_validation():
    """Test result file validation."""
    # Valid result
    valid = {
        "run_id": "run-123",
        "trigger": "schedule",
        "source_commit": "abc",
        "source_sha": "abc123def456",
        "generated_at": "2024-01-15T10:30:00Z",
        "odoo_version": "19.0",
        "changes": [
            {
                "sha": "abc123def456",
                "title": "Fix tax",
                "message": "Fixed tax calculation",
                "files": ["addons/account/models/tax.py"],
                "review": {
                    "risk": "low",
                    "summary": "Fixed a bug in tax rounding",
                    "what_to_test": "Test tax on invoices",
                    "evidence_paths": ["addons/account/models/tax.py"],
                },
                "flag_for_human": None,
            }
        ],
        "model": {
            "id": "nvidia/nemotron-3.5-lightning:free",
            "requested": "nvidia/nemotron-3.5-lightning:free",
            "returned": "nvidia/nemotron-3.5-lightning:free",
            "cost": 0.0,
        },
        "tool_usage": "openai SDK",
        "request_attempts": 7,
    }

    validated = _result_format.validate_result_file(valid, "odoo/odoo", "19.0")
    assert validated["changes"][0]["review"]["risk"] == "low"
    print("OK: test_result_format_validation passed")


def test_result_format_rejects_bad_model():
    """Test validation rejects non-free model."""
    invalid = {
        "run_id": "run-123",
        "trigger": "schedule",
        "source_commit": "abc",
        "source_sha": "abc123def456",
        "generated_at": "2024-01-15T10:30:00Z",
        "odoo_version": "19.0",
        "changes": [],
        "model": {
            "id": "gpt-4",  # NOT :free
            "requested": "gpt-4",
            "returned": "gpt-4",
            "cost": 0.01,
        },
        "tool_usage": "openai SDK",
        "request_attempts": 7,
    }

    try:
        _result_format.validate_result_file(invalid, "odoo/odoo", "19.0")
        assert False, "Should have raised ResultFormatError"
    except _result_format.ResultFormatError as e:
        assert ":free" in str(e)
    print("OK: test_result_format_rejects_bad_model passed")


def test_result_format_rejects_unknown_fields():
    """Test validation rejects unknown top-level fields."""
    invalid = {
        "run_id": "run-123",
        "trigger": "schedule",
        "source_commit": "abc",
        "source_sha": "abc123def456",
        "generated_at": "2024-01-15T10:30:00Z",
        "odoo_version": "19.0",
        "changes": [],
        "model": {
            "id": "FAKE/model:free",
            "requested": "FAKE/model:free",
            "returned": "FAKE/model:free",
            "cost": 0.0,
        },
        "tool_usage": "openai SDK",
        "request_attempts": 7,
        "unknown_field": "should fail",
    }

    try:
        _result_format.validate_result_file(invalid, "odoo/odoo", "19.0")
        assert False, "Should have raised ResultFormatError"
    except _result_format.ResultFormatError as e:
        assert "Unknown top-level fields" in str(e)
    print("OK: test_result_format_rejects_unknown_fields passed")


def test_fake_model_response_structure():
    """Test fake model returns structure compatible with agent loop."""
    fake = _fake_model.FakeModel()
    tools = [
        {
            "type": "function",
            "function": {
                "name": "flag_for_human",
                "description": "Flag this change for a person to review",
                "parameters": {
                    "type": "object",
                    "properties": {"reason": {"type": "string"}},
                    "required": ["reason"],
                    "additionalProperties": False,
                },
            },
        }
    ]
    response = fake.chat_with_tools([{"role": "user", "content": "test"}], tools)
    assert "choices" in response
    assert len(response["choices"]) > 0
    assert "message" in response["choices"][0]
    # Should have a tool call (get_change on first call)
    msg = response["choices"][0]["message"]
    assert "tool_calls" in msg
    assert len(msg["tool_calls"]) > 0
    assert msg["tool_calls"][0]["function"]["name"] == "get_change"
    print("OK: test_fake_model_response_structure passed")


def run_all_tests():
    """Run all Q1 tests."""
    print("Running Q1 tests...\n")

    test_config()
    test_fake_model()
    test_clean_commit_message()
    test_clean_diff()
    test_clean_file_list()
    test_github_changes_parsing()
    test_duplicate_check_marker()
    test_result_format_validation()
    test_result_format_rejects_bad_model()
    test_result_format_rejects_unknown_fields()
    test_fake_model_response_structure()

    print("\nAll Q1 tests passed!")


if __name__ == "__main__":
    run_all_tests()

class FakeGHClient:
    """Fake GitHub client serving list responses and commit details."""

    def __init__(self, list_data, detail_data):
        self.list_data = list_data
        self.detail_data = detail_data
        self.detail_calls = []

    def get(self, url, params=None):
        if params and "path" in params:
            # First page returns data, subsequent pages return empty
            return self.list_data if params.get("page") in (None, "1") else []
        if "/commits/" in url:
            self.detail_calls.append(url)
            return self.detail_data
        return None


def test_fetch_changes_real_shape_with_details():
    """List response (real shape) + commit detail (files/patches) -> Change with files."""
    list_data = [
        {
            "sha": "aaa111aaa111",
            "commit": {
                "message": "Change one",
                "author": {"date": "2026-12-01T10:00:00Z"},
                "tree": {"sha": "t", "url": "u"},
            },
        },
        {
            "sha": "bbb222bbb222",
            "commit": {
                "message": "Change two",
                "author": {"date": "2026-12-02T10:00:00Z"},
                "tree": {"sha": "t", "url": "u"},
            },
        },
    ]
    detail_data = {
        "sha": "aaa111aaa111",
        "files": [
            {"filename": "addons/account/models/tax.py", "patch": "@@ -1 +1 @@\n-a\n+b"},
            {"filename": "addons/account/tests/test_tax.py"},
        ],
    }
    client = FakeGHClient(list_data, detail_data)
    changes = _github_changes.fetch_changes(
        client=client,
        repo="odoo/odoo",
        branch="19.0",
        paths=["addons/account"],
        days_back=14,
        per_path_limit=2,
    )
    # Only 2 changes allowed (CHANGES_PER_RUN), detail called for each
    assert len(changes) == 2
    assert changes[0].files == ["addons/account/models/tax.py", "addons/account/tests/test_tax.py"]
    print("OK: test_fetch_changes_real_shape_with_details passed")


def test_fetch_changes_skips_translation_only_in_detail():
    """A commit whose detail files are all .po/.pot is skipped."""
    list_data = [
        {
            "sha": "ccc333ccc333",
            "commit": {
                "message": "Update French translations",
                "author": {"date": "2026-12-01T10:00:00Z"},
                "tree": {"sha": "t", "url": "u"},
            },
        },
    ]
    detail_data = {
        "sha": "ccc333ccc333",
        "files": [{"filename": "addons/account/locale/fr.po", "patch": "x"}],
    }
    client = FakeGHClient(list_data, detail_data)
    changes = _github_changes.fetch_changes(
        client=client,
        repo="odoo/odoo",
        branch="19.0",
        paths=["addons/account"],
        days_back=14,
        per_path_limit=2,
    )
    assert len(changes) == 0
    print("OK: test_fetch_changes_skips_translation_only_in_detail passed")


def test_fetch_changes_failed_detail_raises():
    """A failed GitHub request during detail fetch raises."""
    list_data = [
        {
            "sha": "ddd444ddd444",
            "commit": {
                "message": "Change d",
                "author": {"date": "2026-12-01T10:00:00Z"},
                "tree": {"sha": "t", "url": "u"},
            },
        },
    ]

    class FailingClient:
        def get(self, url, params=None):
            if params and "path" in params:
                return list_data
            raise RuntimeError("network down")

    try:
        _github_changes.fetch_changes(
            client=FailingClient(),
            repo="odoo/odoo",
            branch="19.0",
            paths=["addons/account"],
            days_back=14,
            per_path_limit=2,
        )
        raise AssertionError("expected RuntimeError")
    except RuntimeError:
        pass
    print("OK: test_fetch_changes_failed_detail_raises passed")
