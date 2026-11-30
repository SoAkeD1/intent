"""LLM access: Gemini (cloud) or Ollama (local). No canned fallbacks.

If neither provider is available, calls raise LLMUnavailable with a clear
message instead of inventing an answer.
"""
from __future__ import annotations

import json
import os
import re

import requests

from .config import section


class LLMUnavailable(RuntimeError):
    pass


def _cfg() -> dict:
    return section("llm")


def ollama_available() -> bool:
    try:
        r = requests.get(f"{_cfg()['ollama_url']}/api/tags", timeout=2)
        return r.ok
    except requests.RequestException:
        return False


def gemini_available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def choose(private: bool = False) -> str:
    """Pick a provider. private=True never leaves the machine."""
    if private:
        if ollama_available():
            return "ollama"
        raise LLMUnavailable(
            "Private mode needs the local model, but Ollama is not running. "
            f"Install Ollama and run: ollama pull {_cfg()['ollama_model']}")
    pref = _cfg().get("provider", "auto")
    if pref in ("gemini", "auto") and gemini_available():
        return "gemini"
    if pref in ("ollama", "auto") and ollama_available():
        return "ollama"
    raise LLMUnavailable(
        "No AI model available. Put GEMINI_API_KEY in intent/.env "
        "(free key: aistudio.google.com) or start Ollama.")


_gemini_client = None


def _gemini(prompt: str, system: str | None, want_json: bool) -> str:
    global _gemini_client
    from google import genai
    from google.genai import types

    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    cfg = types.GenerateContentConfig(
        system_instruction=system,
        temperature=_cfg().get("temperature", 0.3),
        response_mime_type="application/json" if want_json else "text/plain",
    )
    resp = _gemini_client.models.generate_content(
        model=_cfg()["gemini_model"], contents=prompt, config=cfg)
    return resp.text or ""


def _ollama(prompt: str, system: str | None, want_json: bool) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}]
    # num_predict caps the answer length: small local models occasionally loop forever in
    # JSON mode, which would otherwise hang the request until the timeout.
    body = {"model": _cfg()["ollama_model"], "messages": msgs, "stream": False,
            "options": {"temperature": _cfg().get("temperature", 0.3),
                        "num_predict": _cfg().get("max_output_tokens", 900)}}
    if want_json:
        body["format"] = "json"
    last_err = None
    for _ in range(2):                      # one retry if the model stalls or returns broken JSON
        try:
            r = requests.post(f"{_cfg()['ollama_url']}/api/chat", json=body,
                              timeout=_cfg().get("timeout_seconds", 90))
            r.raise_for_status()
            text = r.json()["message"]["content"]
            if want_json:
                parse_json(text)            # validate; raises if truncated or not JSON
            return text
        except (requests.Timeout, ValueError) as e:
            last_err = e
            body["options"]["temperature"] = 0.1
    raise last_err


def generate(prompt: str, system: str | None = None, *, want_json: bool = False,
             private: bool = False, provider: str | None = None) -> tuple[str, str]:
    """Returns (text, provider_used)."""
    provider = provider or choose(private)
    text = (_gemini if provider == "gemini" else _ollama)(prompt, system, want_json)
    return text, provider


def generate_json(prompt: str, system: str | None = None, **kw) -> tuple[dict, str]:
    text, used = generate(prompt, system, want_json=True, **kw)
    return parse_json(text), used


def parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"Model did not return JSON: {text[:200]}")
    return json.loads(text[start:end + 1])
