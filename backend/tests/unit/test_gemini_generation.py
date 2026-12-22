"""Gemini generation adapter against a local HTTP server, intents and output checks."""

import json

import pytest
from app.constants import SUMMARIZE_PHRASES
from app.errors import ApiError
from app.generation import (
    GeminiGeneration,
    GenerationError,
    _parse,
    build_generation_provider,
    detect_intent,
    generation_api_error,
)
from app.settings import load_settings

ANSWER = {"text": "Hi", "source_ids": ["a"]}


def reply(text=None, **candidate):
    part = {"text": json.dumps(ANSWER) if text is None else text}
    return {"candidates": [{"content": {"parts": [part]}, **candidate}]}


def client(server, retries=0):
    return GeminiGeneration(
        "key-123", "m-1", 2, retries, 256, f"http://127.0.0.1:{server.server_port}"
    )


def test_request_shape_and_text(server):
    server.replies = [(200, reply(finishReason="STOP"), 0)]
    assert json.loads(client(server).generate("sys", "ask")) == ANSWER
    path, headers, body = server.requests[0]
    assert path == "/models/m-1:generateContent"
    assert headers["x-goog-api-key"] == "key-123"
    assert body["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "ask"}]}]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["required"] == ["text", "source_ids"]
    assert config["maxOutputTokens"] == 256


def test_thought_parts_are_dropped(server):
    body = reply()
    body["candidates"][0]["content"]["parts"].insert(
        0, {"text": "thinking", "thought": True}
    )
    server.replies = [(200, body, 0)]
    assert json.loads(client(server).generate("s", "p")) == ANSWER


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (429, {}, "rate_limited"),
        (400, {}, "unavailable"),
        (503, {}, "unavailable"),
        (200, {"promptFeedback": {"blockReason": "SAFETY"}}, "blocked"),
        (200, reply(finishReason="SAFETY"), "blocked"),
        (200, reply(finishReason="MAX_TOKENS"), "invalid_output"),
        (200, {"candidates": []}, "invalid_output"),
        (200, {"candidates": [{}]}, "invalid_output"),
    ],
)
def test_provider_failures_get_safe_codes(server, status, body, code):
    server.replies = [(status, body, 0)]
    with pytest.raises(GenerationError) as error:
        client(server).generate("s", "p")
    assert error.value.code == code


def test_timeout_is_mapped(server):
    server.replies = [(200, reply(), 3)]
    with pytest.raises(GenerationError) as error:
        GeminiGeneration(
            "k", "m", 0.2, 0, 8, f"http://127.0.0.1:{server.server_port}"
        ).generate("s", "p")
    assert error.value.code == "timeout"


def test_error_mapping_to_api_status():
    assert generation_api_error(GenerationError("rate_limited")).status_code == 429
    assert generation_api_error(GenerationError("invalid_output")).status_code == 502
    assert generation_api_error(GenerationError("timeout")).status_code == 503
    assert isinstance(generation_api_error(GenerationError("blocked")), ApiError)


def test_provider_is_off_without_key_and_model():
    assert build_generation_provider(load_settings({})) is None
    settings = load_settings({"GEMINI_API_KEY": "k", "GENERATION_MODEL": "m"})
    assert build_generation_provider(settings).model == "m"


@pytest.mark.parametrize("phrase", SUMMARIZE_PHRASES)
def test_summarize_phrases(phrase):
    assert detect_intent(f"  {phrase.upper()}! ") == "summarize"


@pytest.mark.parametrize(
    "message",
    ["What is the policy for critical findings?", "summarize the risks of WEB-01", ""],
)
def test_other_messages_are_questions(message):
    assert detect_intent(message) == "question"


def test_button_overrides_the_message():
    assert detect_intent("anything", "summarize") == "summarize"
    assert detect_intent("summarize", "question") == "question"


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"text": "x"}',
        '{"text": "", "source_ids": []}',
        '{"text": "  ", "source_ids": []}',
        '{"text": 3, "source_ids": []}',
        '{"text": "x", "source_ids": "a"}',
        '{"text": "x", "source_ids": ["fabricated"]}',
        '{"text": "x", "source_ids": [1]}',
    ],
)
def test_malformed_or_fabricated_output_is_rejected(raw):
    with pytest.raises(GenerationError):
        _parse(raw, {"a"})


def test_valid_output_is_cleaned_and_deduped():
    raw = json.dumps({"text": " ok\x00 ", "source_ids": ["a", "a"]})
    assert _parse(raw, {"a"}) == ("ok", ["a"])
