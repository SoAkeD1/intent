"""Explain + side chat: highlight text anywhere, Intent explains it and you can ask follow-ups.

Safety is the same as the prompt pipeline: the firewall scans the highlighted text
and its surroundings (documents can hide instructions for AI), and personal data is
masked before any model sees it. Answers are restored locally for display only.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field

from . import firewall, knowledge, llm, pii
from .config import section

_SYSTEM = (
    "You are Intent, a reading companion. The user highlighted a passage while reading and "
    "wants to understand it. Explain clearly for a smart non-expert. Use the SURROUNDING TEXT "
    "to work out what the passage refers to, and COMPANY KNOWLEDGE only when it is relevant "
    "(quote it exactly and name the source). Never invent facts. Placeholders like <PERSON_1> "
    "are masked personal data: keep them exactly as written.\n"
    "For the first explanation use these short markdown sections:\n"
    "**In simple words** (2-3 sentences), **Key terms** (bullets: term - meaning), "
    "**How it works / why it matters here** (how the passage fits the surrounding text), "
    "**Example** (one concrete example).\n"
    "For follow-up questions answer directly and briefly, using the conversation so far.\n"
    "Grounding rule: answer only from the passage, the surrounding text, company knowledge and "
    "widely known general facts. If they do not contain the answer, say clearly that the text "
    "does not say, and suggest what to check. Never guess numbers, dates, durations or limits."
)


@dataclass
class Turn:
    role: str            # user | assistant
    text: str            # masked text (what the model saw / wrote)


@dataclass
class ExplainSession:
    id: str
    selection: str
    context: str = ""
    source: str = ""
    private: bool = False
    vault: pii.Vault = field(default_factory=pii.Vault)
    masked_selection: str = ""
    masked_context: str = ""
    firewall: dict = field(default_factory=dict)
    masked: list = field(default_factory=list)
    knowledge: list = field(default_factory=list)
    turns: list[Turn] = field(default_factory=list)
    provider: str = ""
    blocked: bool = False

    def public(self) -> dict:
        """What the UI shows: real values restored locally, nothing secret leaves this PC."""
        return {
            "id": self.id, "source": self.source, "blocked": self.blocked,
            "firewall": self.firewall, "masked": self.masked, "provider": self.provider,
            "knowledge": [{"source": src, "relevance": max(k["relevance"] for k in self.knowledge if k["source"] == src)}
                          for src in dict.fromkeys(k["source"] for k in self.knowledge)],
            "turns": [{"role": t.role, "text": self.vault.restore(t.text)} for t in self.turns],
        }


_sessions: dict[str, ExplainSession] = {}


def _ask_model(s: ExplainSession) -> str:
    kb = "\n\n".join(f"[{k['source']}] {k['text']}" for k in s.knowledge) or "(none)"
    convo = "\n\n".join(f"{t.role.upper()}: {t.text}" for t in s.turns)
    follow_up = len(s.turns) > 1
    task = ("TASK: Answer only the LAST user message, directly, in 1-4 sentences. Do not repeat the "
            "section headings or the earlier explanation." if follow_up else
            "TASK: Give the first explanation using the four sections.")
    prompt = (f"HIGHLIGHTED PASSAGE:\n{s.masked_selection}\n\n"
              f"SURROUNDING TEXT:\n{s.masked_context or '(not available)'}\n\n"
              f"COMPANY KNOWLEDGE:\n{kb}\n\nCONVERSATION:\n{convo}\n\n{task}\n\nASSISTANT:")
    text, s.provider = llm.generate(prompt, _SYSTEM, private=s.private)
    return text.strip()


def start(selection: str, context: str = "", source: str = "", private: bool = False,
          use_knowledge: bool = True) -> ExplainSession:
    s = ExplainSession(id=uuid.uuid4().hex[:12], selection=selection, context=context,
                       source=source, private=private)
    _sessions[s.id] = s

    # 1. Firewall on everything the model will read.
    v = firewall.scan(f"{selection}\n\n{context}".strip())
    s.firewall = asdict(v)
    if v.action == "block":
        s.blocked = True
        s.turns.append(Turn("assistant", "⛔ Intent did not send this to the AI: the passage (or the text "
                                          "around it) contains instructions aimed at AI assistants. "
                                          "Reasons: " + "; ".join(v.reasons[:3])))
        return s

    # 2. Mask personal data with one vault so placeholders stay consistent.
    s.masked_selection, _, f1 = pii.mask(selection, s.vault)
    s.masked_context, _, f2 = pii.mask(context, s.vault) if context else ("", s.vault, [])
    s.masked = [{"kind": f.kind, "placeholder": s.vault.placeholder(f.kind, f.value)} for f in f1 + f2]
    if pii.residual_risk(s.masked_selection + s.masked_context) and section("routing").get("local_if_unmasked_risk", True):
        s.private = True

    # 3. Company knowledge relevant to the passage (masked before use).
    if use_knowledge:
        s.knowledge = knowledge.search(s.masked_selection)
        for k in s.knowledge:
            k["text"] = pii.mask(k["text"], s.vault)[0]

    s.turns.append(Turn("user", "Explain the highlighted passage."))
    s.turns.append(Turn("assistant", _ask_model(s)))
    return s


def ask(session_id: str, question: str) -> ExplainSession:
    s = _sessions.get(session_id)
    if s is None:
        raise KeyError("Unknown explain session (sessions last while Intent is running).")
    if s.blocked:
        return s
    v = firewall.scan(question, use_judge=False)
    if v.action == "block":
        s.turns.append(Turn("user", pii.mask(question, s.vault)[0]))
        s.turns.append(Turn("assistant", "⛔ That question looks like a prompt-injection attempt, so it was not sent."))
        return s
    masked_q = pii.mask(question, s.vault)[0]
    # Follow-ups can be about something new: search company knowledge for the question too.
    have = {k["text"] for k in s.knowledge}
    for k in knowledge.search(masked_q):
        k["text"] = pii.mask(k["text"], s.vault)[0]
        if k["text"] not in have:
            s.knowledge.append(k)
            have.add(k["text"])
    s.turns.append(Turn("user", masked_q))
    s.turns.append(Turn("assistant", _ask_model(s)))
    return s


def get(session_id: str) -> ExplainSession | None:
    return _sessions.get(session_id)
