"""The Intent pipeline. Every surface (overlay, CLI, MCP skill) calls run().

Speak/type -> firewall -> mask -> clarify -> enrich -> compose -> score -> route -> deliver
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from . import firewall, knowledge, llm, pii, scoring
from .config import section

# ---------------------------------------------------------------- clarify

_CLARIFY_SYSTEM = (
    "You help people write requests for AI assistants. Given a rough REQUEST and any "
    "ANSWERS already given, decide which details are still missing and would change the "
    "result a lot: goal, audience, context, constraints (tone, length, must/avoid), "
    "output format. Ask only about what is genuinely missing and cannot be reasonably "
    "inferred; ask at most {n} short questions, fewer is better, none if the request is "
    "already clear. Placeholders like <PERSON_1> are masked personal data: never ask "
    "for their real values. Reply as JSON: {{\"missing\": [\"...\"], \"questions\": [\"...\"]}}"
)


def clarify(masked_request: str, answers: dict | None, private: bool) -> tuple[list[str], list[str], str]:
    n = section("clarify").get("max_questions", 3)
    prompt = f"REQUEST:\n{masked_request}\n\nANSWERS:\n{json.dumps(answers or {}, ensure_ascii=False)}"
    j, used = llm.generate_json(prompt, _CLARIFY_SYSTEM.format(n=n), private=private)
    return j.get("missing", []), [q for q in j.get("questions", []) if q][:n], used


# ---------------------------------------------------------------- compose

_STRUCTURE_RULES = {
    "xml_tags": "Organise the prompt into descriptive XML tags such as <role>, <context>, <task>, <constraints>, <output_format>.",
    "markdown_sections": "Organise the prompt into short markdown sections with headings (Role, Context, Task, Constraints, Output format).",
    "plain_numbered": "Write a short plain-text prompt with numbered steps; no markup.",
}

_COMPOSE_SYSTEM = (
    "You are an expert prompt engineer. Turn the user's rough REQUEST into one excellent "
    "prompt for {target}. Use the ANSWERS to fill gaps and use COMPANY KNOWLEDGE only "
    "where relevant (quote facts exactly, never invent facts, prices or names). "
    "Keep every placeholder like <PERSON_1> or <PAN_1> exactly as written: they stand for "
    "masked personal data and will be restored later. {structure}\n"
    "Quality rules: the role must be a full sentence that starts with 'You are' and names a "
    "specific expert; the task must be one complete instruction with an action verb; every "
    "section must contain complete sentences or concrete bullet points, never single words; "
    "state length, tone and the exact output structure.\n"
    "Target-specific guidance:\n{guidance}\n"
    "Write the prompt in the language of the request (Hinglish requests become clear English "
    "prompts unless the user asked otherwise). Reply as JSON: "
    "{{\"prompt\": \"...\", \"assumptions\": [\"anything you had to assume\"]}}"
)


def compose(masked_request: str, answers: dict | None, context: list[dict], target: str,
            private: bool) -> tuple[str, list[str], str]:
    profile = section("targets")[target]
    system = _COMPOSE_SYSTEM.format(
        target=profile["label"], structure=_STRUCTURE_RULES[profile["structure"]],
        guidance="\n".join(f"- {g}" for g in profile["guidance"]))
    ctx = "\n\n".join(f"[{c['source']}] {c['text']}" for c in context) or "(none)"
    prompt = (f"REQUEST:\n{masked_request}\n\nANSWERS:\n{json.dumps(answers or {}, ensure_ascii=False)}"
              f"\n\nCOMPANY KNOWLEDGE:\n{ctx}")
    j, used = llm.generate_json(prompt, system, private=private)
    body = j.get("prompt")
    if body is None:                      # some models skip the wrapper key
        body = {k: v for k, v in j.items() if k != "assumptions"}
    return render(body, profile["structure"]).strip(), j.get("assumptions", []), used


def render(obj, structure: str) -> str:
    """Models sometimes return the prompt as sections (dict/list) instead of text.
    Convert that structure into the target's format rather than failing."""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, list):
        return "\n".join(f"{i}. {render(x, structure)}" if structure == "plain_numbered"
                         else f"- {render(x, structure)}" for i, x in enumerate(obj, 1))
    if isinstance(obj, dict):
        parts = []
        for k, v in obj.items():
            tag = str(k).strip().lower().replace(" ", "_")
            val = render(v, structure)
            if structure == "xml_tags":
                parts.append(f"<{tag}>\n{val}\n</{tag}>")
            elif structure == "markdown_sections":
                parts.append(f"## {str(k).replace('_', ' ').title()}\n{val}")
            else:
                parts.append(f"{str(k).replace('_', ' ').title()}: {val}")
        return "\n\n".join(parts)
    return str(obj)


# ---------------------------------------------------------------- result

@dataclass
class Result:
    stage: str                                   # blocked | needs_answers | done
    original: str = ""
    masked_request: str = ""
    masked: list[dict] = field(default_factory=list)
    firewall: dict = field(default_factory=dict)
    questions: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    knowledge: list[dict] = field(default_factory=list)
    prompt: str = ""                             # masked prompt: safe to send anywhere
    assumptions: list[str] = field(default_factory=list)
    score_before: dict = field(default_factory=dict)
    score_after: dict = field(default_factory=dict)
    route: str = ""                              # cloud | local
    route_reason: str = ""
    providers: dict = field(default_factory=dict)
    answer: str = ""                             # AI answer with real values restored
    raw_answer: str = ""                         # answer to the unimproved request (comparison)
    vault: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def run(text: str, *, target: str = "chatgpt", answers: dict | None = None,
        use_knowledge: bool = True, private: bool | None = None, deliver: bool = False,
        compare: bool = False, allow_warned: bool = True, vault: pii.Vault | None = None) -> Result:
    route_cfg = section("routing")
    private = route_cfg.get("private_mode", False) if private is None else private
    r = Result(stage="done", original=text)

    # 1. Firewall on the raw text (pasted emails/docs may carry hidden instructions).
    v = firewall.scan(text)
    r.firewall = asdict(v)
    if v.action == "block" or (v.action == "warn" and not allow_warned):
        r.stage = "blocked"
        return r

    # 2. Mask personal data and secrets before any cloud call.
    masked, vault, findings = pii.mask(text, vault)
    r.masked_request = masked
    r.masked = [{"kind": f.kind, "placeholder": vault.placeholder(f.kind, f.value), "detector": f.source}
                for f in findings]
    r.vault = vault.to_dict()

    # 3. Route: stay local if asked, or if anything sensitive survived masking.
    residual = pii.residual_risk(masked)
    if private:
        r.route, r.route_reason = "local", "private mode is on"
    elif residual and route_cfg.get("local_if_unmasked_risk", True):
        r.route, r.route_reason = "local", f"{len(residual)} sensitive item(s) could not be masked"
        private = True
    elif llm.choose(private=False) == "ollama":
        r.route, r.route_reason = "local", "no cloud model configured (add GEMINI_API_KEY for cloud)"
    else:
        r.route, r.route_reason = "cloud", "all sensitive data masked"

    # 4. Score the raw request.
    r.score_before = scoring.score(masked, private=private)

    # 5. Ask before guessing.
    r.missing, r.questions, used = clarify(masked, answers, private)
    r.providers["clarify"] = used
    if r.questions and not answers:
        r.stage = "needs_answers"
        return r
    if answers:  # answers can contain personal data too
        answers = {k: pii.mask(str(val), vault)[0] for k, val in answers.items()}

    # 6. Company knowledge (masked with the same vault before it leaves the machine).
    if use_knowledge:
        hits = knowledge.search(masked + " " + " ".join(map(str, (answers or {}).values())))
        for h in hits:
            h["text"] = pii.mask(h["text"], vault)[0]
        r.knowledge = hits

    # 7. Compose for the target model, then score the result.
    r.prompt, r.assumptions, used = compose(masked, answers, r.knowledge, target, private)
    r.providers["compose"] = used
    r.score_after = scoring.score(r.prompt, private=private)
    r.vault = vault.to_dict()

    # 8. Deliver: send to the AI, restore real values in its answer.
    if deliver:
        ans, used = llm.generate(r.prompt, private=private)
        r.answer, r.providers["deliver"] = vault.restore(ans), used
        if compare:
            raw, _ = llm.generate(masked, private=private)
            r.raw_answer = vault.restore(raw)
    return r
