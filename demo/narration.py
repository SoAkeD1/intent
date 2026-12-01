"""Kokoro voice-over for the live demo. Keys are the exact caption titles in live_demo.py."""
from __future__ import annotations

import hashlib
import os
import subprocess
import wave
from pathlib import Path

VOICE = "af_heart"

NARRATION = {
    "Intent: live demo by Team Havoc":
        "Meet Intent. Everyone at work now has AI, but getting a great answer depends on writing a great "
        "prompt, and every prompt risks leaking private data. Intent sits between you and any AI. "
        "It turns what you mean into an expert prompt, and keeps your data safe. Everything you see is running "
        "live on this laptop.",
    "1 · Voice-to-prompt":
        "You don't even have to type. Just speak your request. Intent transcribes it on your own computer "
        "with the Whisper speech model.",
    "2 · Asks before guessing":
        "Most AI tools guess when your request is vague. Intent first checks the text for attacks, hides any "
        "personal data, then works out what is missing and asks you only those questions.",
    "3 · Company knowledge · fits the model · prompt score":
        "Now Intent writes the prompt. It pulls real facts from your company's own documents, like the current "
        "offer and brand voice, formats the prompt the way the chosen AI works best, and scores it before and "
        "after, out of a hundred.",
    "3 · Replace in app":
        "One click, and the improved prompt is pasted straight back into the app you were typing in.",
    "4 · Fits every model":
        "Switch the target from Claude to ChatGPT, and the same request is rewritten in that model's preferred "
        "structure.",
    "5 · Team prompt library":
        "Good prompts are worth keeping. Save one, and the whole team can search and reuse it from a shared "
        "prompt library.",
    "6 · Data Leak Guard (select text in any app, press Ctrl+Shift+Space)":
        "Here is the safety side. This request contains a name, a PAN number, a UPI ID and a phone number. "
        "Select it in any app, press Control Shift Space, and Intent masks every one of them before anything "
        "can reach an AI. Aadhaar and card numbers are checked with their official checksum rules.",
    "6 · Send to AI → real values restored locally":
        "The AI only ever sees placeholders. When its answer comes back, Intent puts the real values in, "
        "on your machine only.",
    "7 · Restore anywhere (Ctrl+Shift+R)":
        "This works in any app. Select an AI answer that contains placeholders, press Control Shift R, and "
        "the real names and numbers return.",
    "8 · Injection firewall":
        "Documents and emails can hide instructions aimed at your AI. Intent's three layer firewall of rules, "
        "a trained classifier, and an AI judge catches this hidden command and blocks it.",
    "9 · Private mode / smart routing":
        "Turn on private mode, and every step runs on the local AI model through Ollama. Nothing leaves the "
        "laptop at all.",
    "10 · Explain with Intent (right-click in the browser)":
        "Intent also helps you read. Highlight any sentence in a web page or document, right click, and "
        "choose Explain with Intent. A side panel explains it in simple words, defines the key terms, and "
        "shows how it fits the paragraph around it. Then you can keep chatting.",
    "11 · Explain in any desktop app (Ctrl+Shift+E)":
        "In desktop apps like Word or a PDF reader, select the text and press Control Shift E. The same "
        "explain and chat panel docks to the side of your screen, with the same safety checks.",
    "12 · Intent as a Claude skill (MCP)":
        "Intent is also a skill for Claude. Through the Model Context Protocol, Claude can call Intent's tools "
        "to mask data, scan for attacks, search company knowledge, and score prompts.",
    "13 · Measured on public datasets":
        "We don't just claim it works. Intent measures itself on public datasets, a prompt injection test set "
        "and a personal data benchmark, and prints the real numbers.",
    "14 · Unit tests":
        "And every detector is covered by automated tests.",
    "Intent: say what you mean. AI gets it right. Your data stays safe.":
        "Intent. Say what you mean. AI gets it right. Your data stays safe. Built by Team Havoc.",
}


def build(out_dir: Path, python: str) -> dict[str, tuple[Path, float]]:
    """Synthesize every line with Kokoro (cached by text). Returns {title: (wav, seconds)}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HYPERFRAMES_PYTHON=python)
    result = {}
    for title, text in NARRATION.items():
        h = hashlib.sha1(f"{VOICE}|{text}".encode()).hexdigest()[:12]
        wav = out_dir / f"narr_{h}.wav"
        if not wav.exists():
            subprocess.run(f'npx -y hyperframes tts "{text}" --voice {VOICE} --output "{wav}"',
                           shell=True, check=True, env=env, capture_output=True)
        with wave.open(str(wav), "rb") as w:
            result[title] = (wav, w.getnframes() / w.getframerate())
    return result
