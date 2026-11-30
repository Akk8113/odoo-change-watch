"""FAKE model for testing.

This is clearly labelled as FAKE and must NEVER be used as an automatic backup
for a real model. CI and tests must not need a real key.

All responses from this model are hard-coded and clearly fake. This simulates
the interface expected by the agent loop so tests can run without a real key.
"""

from __future__ import annotations

import json
from typing import Any


class FakeModel:
    """A fake model that returns deterministic responses for testing.

    NEVER use this as an automatic fallback for a real model. This is only for
    CI/tests where a real key is unavailable. The model_id ends with ":free" so
    it won't be confused with a real model in the request builder.
    """

    def __init__(self) -> None:
        self.id = "FAKE/model:free"

    def chat(self, messages: list[dict[str, Any]], *, tools=None, **kwargs: Any) -> dict[str, Any]:
        """Return a fake chat completion response.

        The response has the same schema as a real model, so the agent loop
        code can handle it without changes.
        """
        # Mark clearly it's fake
        response = {
            "id": f"chatcmpl-fake-{self.id.replace('/', '-')}",
            "object": "chat.completion",
            "created": 9999999999,
            "model": self.id,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "FAKE: This is a test response from the fake model.",
                        "tool_calls": [],
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 20,
                "total_tokens": 20,
            },
        }

        # Add fake tool_calls if tools parameter is a non-empty list
        if tools and isinstance(tools, list) and len(tools) > 0:
            response["choices"][0]["message"]["tool_calls"] = [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "flag_for_human",
                        "arguments": json.dumps({
                            "reason": "This is a fake tool call test"
                        }),
                    },
                }
            ]

        return response

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        available_tools: list[dict[str, Any]],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Return a fake chat completion response with tool support.

        Tests must verify that the agent loop handles tool calls correctly
        and doesn't give the model write access it shouldn't have.
        """
        response = self.chat(messages, tools=available_tools if available_tools else None, **kwargs)

        # If the model wants to use a tool, ensure the response includes it
        if available_tools and response["choices"][0]["message"].get("tool_calls"):
            # Keep whatever tool calls the model requested
            pass

        return response

    def __repr__(self) -> str:
        return f"<FakeModel id={self.id}>"
