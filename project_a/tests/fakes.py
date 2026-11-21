"""Test doubles. FakeLLMClient stands in for GeminiClient: it returns canned JSON and records prompts.
Nothing here is real model output; tests use it to exercise the Python logic around the LLM."""
from __future__ import annotations

import json
from typing import Any

from shared.gemini_client import GeminiCallFailed, LLMOutputError, LLMResponse


class FakeLLMClient:
    def __init__(self, responses: list[Any]):
        self.responses = list(responses)  # dict -> parsed JSON; Exception -> raised; str -> invalid JSON text
        self.prompts: list[str] = []
        self.kwargs: list[dict] = []

    def generate_json(self, prompt: str, schema: Any, **kwargs) -> LLMResponse:
        self.prompts.append(prompt)
        self.kwargs.append(kwargs)
        out = self.responses.pop(0)
        if isinstance(out, Exception):
            raise out
        if isinstance(out, str):
            raise LLMOutputError("model returned invalid JSON", raw_text=out)
        return LLMResponse(text=json.dumps(out), model="fake-model", input_tokens=100, output_tokens=50,
                           latency_s=0.01, parsed=out)


API_DOWN = GeminiCallFailed("non-retryable Gemini error (status=403): API key invalid")
