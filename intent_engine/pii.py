"""Data Leak Guard: detect personal data and secrets, mask them reversibly.

Every detector validates with the identifier's real rule (checksum, format,
entropy) or a trained NER model, so only genuine matches are masked.
"""
from __future__ import annotations

import ipaddress
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from .config import section
from .device import device

# ---------------------------------------------------------------- validators

# Verhoeff tables (dihedral group D5), the checksum used by UIDAI for Aadhaar.
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(digits: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def luhn_valid(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def shannon_entropy(s: str) -> float:
    counts = Counter(s)
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


# ---------------------------------------------------------------- detectors

@dataclass
class Finding:
    start: int
    end: int
    kind: str
    value: str
    source: str          # which detector found it
    score: float = 1.0


# 4th PAN character encodes the holder type (P=person, C=company, H=HUF, ...).
_PAN_HOLDER_TYPES = "ABCFGHLJPT"

_RX = {
    "AADHAAR": re.compile(r"(?<!\d)([2-9]\d{3})[ -]?(\d{4})[ -]?(\d{4})(?!\d)"),
    "PAN": re.compile(rf"\b[A-Z]{{3}}[{_PAN_HOLDER_TYPES}][A-Z]\d{{4}}[A-Z]\b"),
    "CARD": re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
    "EMAIL": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\b"),
    "UPI": re.compile(r"\b[A-Za-z0-9._-]{2,256}@[A-Za-z]{2,64}\b(?!\.)"),
    "IFSC": re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"),
    "PHONE": re.compile(r"(?<![\w+])(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)"),
    "SECRET_KNOWN": re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|"
        r"gh[pousr]_[A-Za-z0-9]{36,}|xox[abpr]-[A-Za-z0-9-]{10,}|"
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----)"
    ),
    "TOKEN": re.compile(r"\b[A-Za-z0-9_\-+/=]{20,}\b"),
    "IPV4": re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])"),
    "IPV6": re.compile(r"(?<![:\w])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}(?![:\w])"),
    "INTL_PHONE": re.compile(r"(?<![\w.+])(?:\+\d{1,3}[ .-]?|0)\d{2,4}(?:[ .-]\d{2,4}){1,4}(?![\w])"),
    "SSN": re.compile(r"(?<!\d)(\d{3})[- .](\d{2})[- .](\d{4})(?!\d)"),
    # Generic ID numbers are only masked when a label word precedes them.
    "LABELLED_ID": re.compile(
        r"\b(?:id|identity|passport|licen[cs]e|dl|account|acct|a/c|customer|employee|policy|member|"
        r"social security|ssn|tax|voter|card|number|no)\b[^\n\w]{0,4}(?:\w+\s){0,2}?[#:\-]?\s*"
        r"(?P<id>[A-Z0-9][A-Z0-9-]{4,19})\b", re.I),
    "LABELLED_USER": re.compile(r"\b(?:username|user ?name|user id|login|handle)\b\W{0,3}(?P<id>@?[\w.-]{3,32})", re.I),
}


def _regex_findings(text: str) -> list[Finding]:
    cfg = section("privacy")
    out: list[Finding] = []
    for m in _RX["AADHAAR"].finditer(text):
        digits = "".join(m.groups())
        if verhoeff_valid(digits):
            out.append(Finding(m.start(), m.end(), "AADHAAR", m.group(), "verhoeff"))
    for m in _RX["PAN"].finditer(text):
        out.append(Finding(m.start(), m.end(), "PAN", m.group(), "pan-format"))
    for m in _RX["CARD"].finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            out.append(Finding(m.start(), m.end(), "CARD", m.group(), "luhn"))
    for m in _RX["EMAIL"].finditer(text):
        out.append(Finding(m.start(), m.end(), "EMAIL", m.group(), "email-format"))
    for m in _RX["UPI"].finditer(text):
        out.append(Finding(m.start(), m.end(), "UPI", m.group(), "upi-format", 0.9))
    for m in _RX["IFSC"].finditer(text):
        out.append(Finding(m.start(), m.end(), "IFSC", m.group(), "ifsc-format"))
    for m in _RX["PHONE"].finditer(text):
        out.append(Finding(m.start(), m.end(), "PHONE", m.group(), "in-mobile-format", 0.9))
    for m in _RX["SECRET_KNOWN"].finditer(text):
        out.append(Finding(m.start(), m.end(), "SECRET", m.group(), "key-prefix"))
    for m in _RX["IPV4"].finditer(text):
        if all(int(g) <= 255 for g in m.groups()):
            out.append(Finding(m.start(), m.end(), "IP_ADDRESS", m.group(), "ipv4-octets"))
    for m in _RX["IPV6"].finditer(text):
        try:
            ipaddress.IPv6Address(m.group())
            out.append(Finding(m.start(), m.end(), "IP_ADDRESS", m.group(), "ipv6-parse"))
        except ValueError:
            pass
    for m in _RX["INTL_PHONE"].finditer(text):
        n = len(re.sub(r"\D", "", m.group()))
        if 9 <= n <= 15:                                  # ITU E.164 allows up to 15 digits
            out.append(Finding(m.start(), m.end(), "PHONE", m.group(), "e164-length", 0.85))
    for m in _RX["SSN"].finditer(text):
        a, g, s = m.groups()
        if a not in ("000", "666") and not a.startswith("9") and g != "00" and s != "0000":
            out.append(Finding(m.start(), m.end(), "NATIONAL_ID", m.group(), "ssn-rules", 0.85))
    for key, kind in (("LABELLED_ID", "ID_NUMBER"), ("LABELLED_USER", "USERNAME")):
        for m in _RX[key].finditer(text):
            val = m.group("id")
            if kind == "ID_NUMBER" and (sum(c.isdigit() for c in val) < 4):
                continue                                  # IDs carry digits; skip plain words
            out.append(Finding(m.start("id"), m.end("id"), kind, val, "label-context", 0.8))
    min_len, min_ent = cfg.get("secret_min_length", 20), cfg.get("secret_min_entropy", 3.5)
    for m in _RX["TOKEN"].finditer(text):
        tok = m.group()
        classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
        if len(tok) >= min_len and classes >= 3 and shannon_entropy(tok) >= min_ent:
            out.append(Finding(m.start(), m.end(), "SECRET", tok, "entropy", 0.8))
    return out


_ner = None


def _ner_findings(text: str) -> list[Finding]:
    """Names, places and organisations from a trained BERT NER model."""
    global _ner
    cfg = section("privacy")
    if _ner is None:
        from transformers import pipeline
        _ner = pipeline("token-classification", model=cfg["ner_model"],
                        aggregation_strategy="simple", device=device())
    labels, min_score = cfg["ner_labels"], cfg["ner_min_score"]
    spans: list[list] = []
    for r in _ner(text):
        kind = labels.get(r["entity_group"])
        if not kind:
            continue
        s, e = r["start"], r["end"]
        # Sub-word tokens: grow the span to whole words.
        while s > 0 and text[s - 1].isalnum():
            s -= 1
        while e < len(text) and text[e].isalnum():
            e += 1
        # Merge with the previous span of the same kind if only spaces separate them.
        if spans and spans[-1][2] == kind and text[spans[-1][1]:s].strip() == "":
            spans[-1][1] = max(spans[-1][1], e)
            spans[-1][3] = max(spans[-1][3], float(r["score"]))
        else:
            spans.append([s, e, kind, float(r["score"])])
    out = []
    for s, e, kind, sc in spans:
        val = text[s:e]
        if sc >= min_score and len(val.strip()) > 1 and not re.fullmatch(r"<[A-Z_]+_\d+>", val):
            out.append(Finding(s, e, kind, val, "bert-ner", sc))
    return out


def detect(text: str, use_ner: bool = True) -> list[Finding]:
    """All findings, overlaps resolved (longer, higher-confidence span wins)."""
    found = _regex_findings(text)
    if use_ner:
        found += _ner_findings(text)
    allow = {t.lower() for t in section("privacy").get("allow_terms", [])}
    found = [f for f in found if f.value.strip().lower() not in allow]
    found.sort(key=lambda f: (f.start, -(f.end - f.start), -f.score))
    chosen: list[Finding] = []
    for f in found:
        if chosen and f.start < chosen[-1].end:
            prev = chosen[-1]
            if (f.end - f.start, f.score) > (prev.end - prev.start, prev.score):
                chosen[-1] = f
            continue
        chosen.append(f)
    return chosen


# ---------------------------------------------------------------- masking

@dataclass
class Vault:
    """Placeholder <-> original value map, kept only on this machine."""
    forward: dict[str, str] = field(default_factory=dict)   # original -> placeholder
    reverse: dict[str, str] = field(default_factory=dict)   # placeholder -> original
    counters: Counter = field(default_factory=Counter)

    def placeholder(self, kind: str, value: str) -> str:
        key = f"{kind}:{value}"
        if key not in self.forward:
            self.counters[kind] += 1
            ph = f"<{kind}_{self.counters[kind]}>"
            self.forward[key] = ph
            self.reverse[ph] = value
        return self.forward[key]

    def restore(self, text: str) -> str:
        """Replace placeholders with real values. AI models sometimes rewrite
        <PAN_1> as [PAN_1], {PAN_1}, (PAN_1) or **PAN_1**, so match those too."""
        if not self.reverse:
            return text
        names = {ph.strip("<>"): val for ph, val in self.reverse.items()}
        alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
        rx = re.compile(rf"(?:<|\[|\{{|\(|\*\*)\s*({alt})\s*(?:>|\]|\}}|\)|\*\*)")
        text = rx.sub(lambda m: names[m.group(1)], text)
        # Bare tokens (models sometimes drop the brackets entirely).
        bare = re.compile(rf"\b({alt})\b")
        return bare.sub(lambda m: names[m.group(1)], text)

    def to_dict(self) -> dict:
        return {"reverse": dict(self.reverse)}

    @classmethod
    def from_dict(cls, d: dict) -> "Vault":
        v = cls()
        for ph, val in d.get("reverse", {}).items():
            kind = ph.strip("<>").rsplit("_", 1)[0]
            v.reverse[ph] = val
            v.forward[f"{kind}:{val}"] = ph
            v.counters[kind] += 1
        return v


def mask(text: str, vault: Vault | None = None, use_ner: bool = True) -> tuple[str, Vault, list[Finding]]:
    vault = vault or Vault()
    findings = detect(text, use_ner=use_ner)
    out, last = [], 0
    for f in findings:
        out.append(text[last:f.start])
        out.append(vault.placeholder(f.kind, f.value))
        last = f.end
    out.append(text[last:])
    return "".join(out), vault, findings


def residual_risk(text: str) -> list[Finding]:
    """Sensitive items still present (e.g. after the LLM rewrote the text)."""
    return [f for f in detect(text, use_ner=False) if not re.fullmatch(r"<[A-Z_]+_\d+>", f.value)]
