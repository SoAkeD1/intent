# Build prompt: Intent prototype

## Role
You are a senior Python engineer building a working prototype for a hackathon (TCS Technology Day 2026, Team Havoc). It must run on a normal Windows laptop (8–16 GB RAM, no GPU) and be demoable end to end.

## Product
**Intent** is a desktop helper that sits between a person and any AI tool. It turns a rough idea (typed or spoken, English or Hinglish) into an expert prompt for the chosen AI, and keeps company data safe while doing it.

One line: *Wispr Flow writes what you say. Intent writes what you mean, for AI, and keeps it safe.*

## Golden rule: nothing hard-coded
- No canned answers, fake scores, fixed example outputs or "if text contains X return Y" demos.
- Every result must come from real logic running on the input: validation algorithms, a trained model, a live LLM call, or a real database or search.
- If a required service is missing (no API key, Ollama not running, model not downloaded), fail loudly with a clear message. Never silently fake a result.
- Configuration (model names, hotkeys, thresholds, folders) lives in a config file or environment variables, not scattered in code.

## Features to build (every one must work for real)
1. **Voice-to-prompt:** hold a hotkey or click a mic, speak, and get the transcript. Use local Whisper (faster-whisper) or Gemini audio.
2. **Asks before guessing:** an LLM checks the request against a rubric (goal, audience, context, constraints, output format). If key details are missing, it returns 1–3 short questions. The answers are folded into the prompt.
3. **Company knowledge:** the user drops PDFs, DOCX, TXT or MD files into a `knowledge/` folder. They are chunked, embedded and stored in a local vector store. The most relevant chunks are retrieved for each request and added as context.
4. **Fits every model:** the prompt is formatted using a per-model style profile (Claude, ChatGPT, Gemini, a local model, a coding agent). Profiles are data in config, applied by logic, not separate hard-coded templates.
5. **Prompt score and coaching:** a deterministic checklist (role, task, context, constraints, output format, length, ambiguity) plus an LLM judge with a rubric gives a score out of 100 and concrete tips. Both the raw request and the final prompt are scored, so the improvement is measured.
6. **Data Leak Guard:** detect and reversibly mask personal data and secrets *before* anything goes to a cloud AI:
   - Aadhaar: 12 digits validated with the Verhoeff checksum
   - PAN: format `AAAAA9999A` with the entity-type character checked
   - Cards: Luhn check
   - UPI IDs, IFSC codes, Indian phone numbers, emails
   - API keys and secrets: known prefixes plus an entropy check
   - Names, locations and organisations: Microsoft Presidio (spaCy NER)

   Placeholders look like `<PAN_1>`. The mapping is kept locally and restored in the AI's answer.
7. **Injection firewall (3 layers):**
   1. Heuristic rules: known attack phrases, role-override patterns, encoded payloads such as base64
   2. ML classifier: `protectai/deberta-v3-base-prompt-injection-v2`
   3. Local LLM judge (Ollama), only for borderline scores

   It returns allow, warn or block, with the reason and which layer fired.
8. **Team prompt library:** save, search, reuse and version prompts in SQLite, with tags and department.
9. **Private mode / smart routing:** if a prompt still contains sensitive data, or the user enables private mode, route it to the local model (Ollama) instead of the cloud.
10. **Deliver:** optionally send the final prompt to the chosen AI, show the answer with masked values restored, and show raw-vs-Intent answers side by side.

## Surfaces
- **Engine:** one Python package (`intent_engine`) with a single `run_pipeline()` that every surface calls.
- **Desktop overlay:** a background app with a tray icon. A global hotkey (default `Ctrl+Shift+Space`) copies the selected text from any app, opens a small floating window near the cursor showing questions, prompt, score, masked items and firewall verdict, and **Replace** pastes the improved prompt back. A second hotkey or mic button handles voice.
- **Claude skill:** an MCP server exposing tools (`improve_prompt`, `mask_text`, `check_injection`, `score_prompt`, `search_knowledge`, `save_prompt`) so Claude can use the engine.
- **CLI:** for testing and the demo.

## Tech choices
Python 3.11/3.12 · Gemini API (google-genai) for cloud LLM and embeddings · Ollama for local LLM · transformers + torch (CPU) for DeBERTa · presidio-analyzer + spaCy · chromadb · SQLite · faster-whisper + sounddevice · PySide6 for the overlay · keyboard / pyperclip for hotkey and clipboard · mcp SDK for the skill.

## Quality bar
- Unit tests for every detector (valid and invalid Aadhaar, PAN, cards), the masking round-trip, the firewall on real dataset samples, and the scorer.
- An `evaluate` command that measures masking recall and firewall accuracy on public datasets (ai4privacy, deepset/prompt-injections) and prints real numbers.
- A `DEMO.md` that walks through every feature on the PPT with exact steps.
- A README covering setup in fewer than 10 commands.

## Out of scope
Polished UI, user accounts, cloud deployment.
