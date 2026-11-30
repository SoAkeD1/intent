"""Intent as a Claude skill: an MCP server exposing the engine as tools.

Register with Claude Code:
  claude mcp add intent -- C:/Users/shrim/intent-venv/Scripts/python.exe <path>/mcp_server.py
"""
from __future__ import annotations

import uuid
from dataclasses import asdict

import transformers
from mcp.server.mcpserver import MCPServer

transformers.logging.set_verbosity_error()
import logging  # noqa: E402

for noisy in ("httpx", "huggingface_hub", "mcp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

from intent_engine import firewall, knowledge, library, pii, pipeline, scoring  # noqa: E402

mcp = MCPServer("intent")
_vaults: dict[str, pii.Vault] = {}   # masking sessions live only in this process


@mcp.tool()
def improve_prompt(request: str, target: str = "claude", answers: dict | None = None,
                   use_knowledge: bool = True, private: bool = False) -> dict:
    """Turn a rough request into an expert prompt for `target` (claude, chatgpt, gemini,
    local, coding_agent). If the result has stage 'needs_answers', ask the user the
    questions and call again with `answers` ({question: answer}). Personal data is masked
    in the returned prompt; use `restore_text` with the returned vault_id to restore it."""
    vault = pii.Vault()
    r = pipeline.run(request, target=target, answers=answers, use_knowledge=use_knowledge,
                     private=private or None, vault=vault)
    vid = uuid.uuid4().hex[:12]
    _vaults[vid] = vault
    out = r.to_dict()
    out.pop("vault")
    out["vault_id"] = vid
    return out


@mcp.tool()
def mask_text(text: str) -> dict:
    """Mask personal data and secrets (Aadhaar, PAN, cards, UPI, phone, email, keys, names).
    Returns masked text, what was found, and a vault_id for restore_text."""
    masked, vault, f = pii.mask(text)
    vid = uuid.uuid4().hex[:12]
    _vaults[vid] = vault
    return {"masked": masked, "vault_id": vid,
            "found": [{"kind": x.kind, "detector": x.source} for x in f]}


@mcp.tool()
def restore_text(text: str, vault_id: str) -> str:
    """Put the real values back into text that contains Intent placeholders."""
    if vault_id not in _vaults:
        raise ValueError("Unknown vault_id (masking sessions last only while the server runs).")
    return _vaults[vault_id].restore(text)


@mcp.tool()
def check_injection(text: str) -> dict:
    """Scan text (e.g. a pasted email or web page) for prompt-injection attacks."""
    return asdict(firewall.scan(text))


@mcp.tool()
def score_prompt(prompt: str) -> dict:
    """Score a prompt out of 100 with a checklist and an AI judge, plus tips."""
    return scoring.score(prompt)


@mcp.tool()
def search_knowledge(query: str) -> list[dict]:
    """Search the company knowledge folder."""
    return knowledge.search(query)


@mcp.tool()
def save_prompt(title: str, body: str, department: str = "", tags: str = "") -> int:
    """Save a prompt to the team library. Returns its id."""
    return library.save(title, body, department=department, tags=tags)


@mcp.tool()
def find_prompts(query: str = "", department: str = "") -> list[dict]:
    """Search the team prompt library."""
    return library.search(query, department=department)


if __name__ == "__main__":
    mcp.run()
