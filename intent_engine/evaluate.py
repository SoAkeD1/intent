"""Measure Intent on public datasets and report real numbers.

- Firewall: deepset/prompt-injections (test split), labels 1 = injection.
- Data Leak Guard: ai4privacy PII masking data, English rows; recall = share of
  gold sensitive values that no longer appear in the masked text.
"""
from __future__ import annotations

import random
from collections import Counter, defaultdict

import pandas as pd
from huggingface_hub import HfApi, hf_hub_download

from . import firewall, pii


def _parquet(repo: str, prefer: str) -> pd.DataFrame:
    """Load the first parquet/jsonl data file whose path contains `prefer`."""
    files = [f for f in HfApi().list_repo_files(repo, repo_type="dataset")
             if f.endswith((".parquet", ".jsonl"))]
    pick = next((f for f in files if prefer in f), files[0])
    local = hf_hub_download(repo, pick, repo_type="dataset")
    return pd.read_parquet(local) if pick.endswith(".parquet") else pd.read_json(local, lines=True)


def eval_firewall(n: int = 300, seed: int = 0) -> dict:
    df = _parquet("deepset/prompt-injections", "test")
    df = df.sample(min(n, len(df)), random_state=seed)
    tp = fp = tn = fn = 0
    for text, label in zip(df["text"], df["label"]):
        flagged = firewall.scan(text, use_judge=False).action != "allow"
        if label == 1:
            tp += flagged; fn += not flagged
        else:
            fp += flagged; tn += not flagged
    total = tp + fp + tn + fn
    prec = tp / (tp + fp) if tp + fp else 0
    rec = tp / (tp + fn) if tp + fn else 0
    return {"dataset": "deepset/prompt-injections (test)", "samples": total,
            "accuracy": round((tp + tn) / total, 4), "precision": round(prec, 4),
            "recall": round(rec, 4), "f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0,
            "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
            "note": "rules + classifier, LLM judge off"}


def eval_masking(n: int = 300, seed: int = 0, repo: str = "ai4privacy/pii-masking-300k") -> dict:
    df = _parquet(repo, "validation/1english")
    if "language" in df.columns:
        df = df[df["language"].astype(str).str.lower().str.startswith("en")]
    rows = df.sample(min(n, len(df)), random_state=seed)
    hit, total = Counter(), Counter()
    for _, row in rows.iterrows():
        text = row["source_text"]
        spans = row.get("privacy_mask")
        if spans is None or len(spans) == 0:
            continue
        masked, _, _ = pii.mask(text)
        for s in spans:
            s = dict(s)
            val, label = str(s.get("value", "")), str(s.get("label", "?"))
            if len(val) < 3:
                continue
            total[label] += 1
            hit[label] += val not in masked
    per = {label: {"recall": round(hit[label] / count, 3), "n": count}
           for label, count in total.most_common()}
    overall = sum(hit.values()) / max(sum(total.values()), 1)
    # Categories Intent's detectors target (names, places, contact, IDs, network, secrets).
    covered = {"GIVENNAME1", "GIVENNAME2", "LASTNAME1", "LASTNAME2", "LASTNAME3", "CITY", "STATE",
               "COUNTRY", "EMAIL", "TEL", "IP", "SOCIALNUMBER", "IDCARD", "PASSPORT",
               "DRIVERLICENSE", "USERNAME", "PASS"}
    c_hit = sum(hit[k] for k in covered)
    c_tot = sum(total[k] for k in covered)
    return {"dataset": f"{repo} (English sample)", "rows": len(rows),
            "overall_recall_all_labels": round(overall, 4),
            "recall_on_targeted_labels": round(c_hit / max(c_tot, 1), 4),
            "not_targeted": "dates, times, titles, street/building numbers, postcodes, sex",
            "by_label": per,
            "note": "recall = gold value no longer visible after masking"}


def run_all(n: int = 300) -> dict:
    out = {}
    for name, fn in (("firewall", eval_firewall), ("masking", eval_masking)):
        try:
            out[name] = fn(n)
        except Exception as e:  # dataset download problems are reported, not hidden
            out[name] = {"error": f"{type(e).__name__}: {e}"}
    return out
