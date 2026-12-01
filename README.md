# Intent: say what you mean, AI gets it right, your data stays safe

Intent runs on your PC. Select rough text in any app (or speak), press a hotkey, and get an expert prompt for the AI you use. Personal data is masked before anything leaves your machine, and prompt-injection attacks are blocked.

Team Havoc · TCS Technology Day 2026

## Demo
Live screen recordings of every feature running on a laptop:
- [With voice-over (Kokoro), 6:05](media/Intent_demo_with_voice.mp4)
- [Without voice, captions removed, 5:30](media/Intent_demo_without_voice.mp4)
- [Titles, descriptions and chapter timestamps](media/VIDEO_DESCRIPTIONS.md)
- [Screenshots of each feature](media/screenshots/)

| | |
|---|---|
| ![Masking](media/screenshots/07_data_leak_guard_masking.png) | ![Firewall](media/screenshots/10_injection_firewall_blocked.png) |
| ![Explain in the browser](media/screenshots/12_explain_right_click_browser.png) | ![Explain side chat](media/screenshots/13_explain_desktop_side_chat.png) |

## Setup (Windows)
```powershell
py -3.11 -m venv C:\Users\<you>\intent-venv
C:\Users\<you>\intent-venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
C:\Users\<you>\intent-venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env        # then paste your GEMINI_API_KEY into .env
C:\Users\<you>\intent-venv\Scripts\python.exe cli.py ingest      # index the knowledge/ folder
C:\Users\<you>\intent-venv\Scripts\python.exe overlay.py         # start the desktop helper
```
Optional: install [Ollama](https://ollama.com) and run `ollama pull llama3.2:3b` to enable private mode and the third firewall layer. The first run downloads the AI models (about 1 GB).

### On a GPU laptop (e.g. RTX 5060, 8 GB)
```powershell
# 1. CUDA build of torch (RTX 50-series needs CUDA 12.8 wheels)
<venv>\Scripts\python.exe -m pip install --force-reinstall torch --index-url https://download.pytorch.org/whl/cu128
# 2. A stronger local model; Ollama uses the GPU automatically
ollama pull qwen2.5:7b
```
Then set `ollama_model: qwen2.5:7b` in `config.yaml`. `hardware.device: auto` already moves the firewall, NER and Whisper models onto the GPU when CUDA is available. Check with `python -c "import torch; print(torch.cuda.is_available())"`.

### Demo video
`python demo/live_demo.py` replays every feature live on the desktop and records it to `../Intent_live_demo.mp4` (needs ffmpeg). It plays only the user's part (typing, hotkey handler, answers); every result is computed live.

## Use it
| Hotkey | What it does |
|---|---|
| `Ctrl+Shift+Space` | Improve the text selected in any app |
| `Ctrl+Shift+V` | Speak a request (press again to stop) |
| `Ctrl+Shift+R` | Put the real values back into a selected AI answer |

| `Ctrl+Shift+E` | Explain the selected text in a side chat docked to the right edge (any app) |

Claude skill (MCP): `claude mcp add intent -- <venv>\Scripts\python.exe <path>\mcp_server.py`

### Explain with Intent (right-click in the browser)
Highlight text on any web page, Google Doc, or PDF opened in the browser → right-click → **Explain with Intent**.
A side panel explains the passage (in simple words, key terms, how it fits the surrounding text, an example) and you can keep chatting.
The highlighted text and its surrounding paragraph are scanned by the firewall and masked before any AI sees them.

Install once (Edge or Chrome):
1. Open `edge://extensions` (or `chrome://extensions`) and switch on **Developer mode**.
2. Click **Load unpacked** and choose the `intent\extension` folder.
3. Keep the Intent app running (`overlay.py`): the extension talks to it at `127.0.0.1:8765`. Only extensions can call that address, not web pages.

The browser's built-in PDF viewer doesn't let extensions read the surrounding text, so for PDFs the selection alone is explained.
Desktop apps (Word, Acrobat, Notepad) can't take extra right-click items from other apps (a Windows rule), so use `Ctrl+Shift+E` there.

## How it works (nothing is hard-coded)
| Step | Real logic |
|---|---|
| Firewall | Attack-technique rules (incl. decoded base64) → ProtectAI DeBERTa v2 classifier → LLM judge for borderline cases |
| Masking | Aadhaar (Verhoeff checksum), PAN (holder-type rule), cards (Luhn), UPI, IFSC, phones (E.164 length), IPs (parsed), SSN rules, labelled IDs, API keys (prefix + entropy), names/places/organisations (BERT NER). Reversible placeholders |
| Routing | Private mode, or anything unmaskable, goes to the local model |
| Clarify | LLM finds what is actually missing and asks at most 3 questions |
| Knowledge | Your files → chunks → local embeddings (Chroma) → top matches added as context, masked first |
| Compose | Per-model style profiles in `config.yaml` (Claude XML tags, ChatGPT/Gemini sections, local numbered) |
| Score | Deterministic checklist + LLM judge, before and after |
| Library | SQLite with full-text search and versions |
| Voice | Whisper (local) |

If no AI model is connected, steps that need one stop with a clear message. They never return made-up output.

## Measured results (`python cli.py evaluate --n 300`)
| Test | Result |
|---|---|
| Firewall on deepset/prompt-injections test set (116 prompts) | accuracy 71.6%, **precision 100%** (no false alarms), recall 45% |
| Masking on ai4privacy English validation sample (300 rows) | 60% recall on the categories Intent targets; emails 97%, cities 100%, IP addresses 96% |

**Honest notes:**
- The deepset set includes German prompts and role-play requests labelled as attacks; the classifier is English-only (per its model card).
- The "context reset" rule was added after looking at missed examples from this set, so its recall figure is slightly optimistic.
- Dates, times and street numbers are not masked on purpose, because prompts often need them.

## Tests
`python -m pytest tests` covers checksums (with generated numbers), masking round-trips, firewall rules and the scoring checklist.

## Note on this PC
Windows Smart App Control blocked spaCy (used by Presidio) and PyAV (used by faster-whisper), so Intent uses a transformer NER model and transformers' Whisper instead. Same jobs, different libraries.
