"""Prompt score: deterministic checklist + LLM judge, blended per config.

The checklist inspects the text's structure; the judge rates quality against
the same rubric. Both return per-criterion results so tips are specific.
"""
from __future__ import annotations

import re

from . import llm
from .config import section

CRITERIA = {
    "role": "Says who the AI should act as (persona or expertise).",
    "task": "States one clear task with an action verb.",
    "context": "Gives the background the AI needs (audience, situation, facts).",
    "constraints": "Sets limits: tone, length, must/avoid rules, scope.",
    "output_format": "Specifies the shape of the answer (structure, sections, length, format).",
    "clarity": "Unambiguous wording, no vague filler.",
}

_ACTION_VERBS = r"\b(write|draft|create|summari[sz]e|explain|list|compare|analy[sz]e|translate|rewrite|generate|design|plan|review|fix|build|calculate|classify|extract|answer|outline|prepare|suggest|convert)\b"
_VAGUE = r"\b(something|stuff|things?|etc|nice|good|some|whatever|kind of|sort of|maybe|asap)\b"


def checklist(text: str) -> dict[str, dict]:
    """Return {criterion: {"met": float 0-1, "evidence": str}}."""
    t = text.lower()
    words = re.findall(r"\w+", t)
    n = max(len(words), 1)
    res: dict[str, dict] = {}

    role = re.search(r"\b(you are|act as|as an? [a-z]+ (expert|writer|analyst|engineer|assistant|specialist|manager)|<role>|#+\s*role)\b", t)
    res["role"] = {"met": 1.0 if role else 0.0, "evidence": role.group(0) if role else "no persona given"}

    verbs = re.findall(_ACTION_VERBS, t)
    res["task"] = {"met": 1.0 if verbs else 0.0, "evidence": f"action verbs: {sorted(set(verbs))}" if verbs else "no clear action verb"}

    ctx_markers = re.findall(r"\b(for|because|audience|context|background|client|customer|team|about|regarding|<context>)\b", t)
    ctx = min(1.0, (len(ctx_markers) / 3) * min(1.0, n / 40))
    res["context"] = {"met": round(ctx, 2), "evidence": f"{len(ctx_markers)} context cues in {n} words"}

    cons = re.findall(r"\b(must|should|avoid|don't|do not|only|under|within|at most|no more than|limit|tone|formal|friendly|professional|\d+\s*(words?|lines?|sentences?|bullets?))\b", t)
    res["constraints"] = {"met": min(1.0, len(cons) / 2), "evidence": f"constraint cues: {len(cons)}"}

    fmt = re.search(r"\b(format|bullet|table|json|markdown|list|sections?|heading|subject line|paragraphs?|steps?|<output_format>|output)\b", t)
    res["output_format"] = {"met": 1.0 if fmt else 0.0, "evidence": fmt.group(0) if fmt else "answer format not stated"}

    vague = re.findall(_VAGUE, t)
    res["clarity"] = {"met": max(0.0, 1 - len(vague) / 3), "evidence": f"vague words: {sorted(set(vague)) or 'none'}"}
    return res


_JUDGE_SYSTEM = (
    "You grade prompts written for AI assistants. Score each criterion from 0 to 10 "
    "and give one concrete, specific tip for the weakest criteria. Criteria:\n"
    + "\n".join(f"- {k}: {v}" for k, v in CRITERIA.items())
    + "\nReply as JSON: {\"scores\": {criterion: 0-10}, \"tips\": [\"...\"]}. "
    "Placeholders like <PERSON_1> are intentional masking; do not penalise them."
)


def score(text: str, use_judge: bool = True, private: bool = False) -> dict:
    cfg = section("scoring")
    weights = cfg["checklist"]
    total_w = sum(weights.values())
    chk = checklist(text)
    chk_score = sum(weights[k] * chk[k]["met"] for k in weights) / total_w * 100

    out = {"checklist": chk, "checklist_score": round(chk_score)}
    tips = [f"Add {CRITERIA[k].lower()}" for k in weights if chk[k]["met"] < 0.5]
    final = chk_score
    if use_judge:
        try:
            j, used = llm.generate_json(f"PROMPT TO GRADE:\n{text}", _JUDGE_SYSTEM, private=private)
            s = j.get("scores", {})
            judge_score = sum(weights[k] * float(s.get(k, 0)) / 10 for k in weights) / total_w * 100
            out["judge"] = {"scores": s, "score": round(judge_score), "provider": used}
            final = (cfg["checklist_weight"] * chk_score + cfg["judge_weight"] * judge_score) / (
                cfg["checklist_weight"] + cfg["judge_weight"])
            tips = j.get("tips") or tips
        except llm.LLMUnavailable as e:
            out["judge"] = {"error": str(e)}
    out["score"] = round(final)
    out["tips"] = tips[:4]
    return out
