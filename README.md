# JarvisAI - Modular Local-First Python Voice Assistant

[![JarvisAI CI](https://github.com/ayushpatelap94-collab/JarvisAI/actions/workflows/ci.yml/badge.svg)](https://github.com/ayushpatelap94-collab/JarvisAI/actions/workflows/ci.yml)

JarvisAI is a Windows-based Python AI assistant built around a lightweight, modular architecture. It combines fast cloud LLM responses with local CPU-friendly components for voice detection, wake-word activation, semantic document search (RAG), companion memory, desktop automation, and live browser control.

## Architecture Overview

```mermaid
flowchart LR
    A[Smart Ears: Silero VAD + openWakeWord] --> B[STT: Google / Whisper + Echo Filter]
    B --> C[Deterministic Engine: Apps, Radios, Files, RAG, Web Agent, Phone]
    C -->|Unmatched + OS/Tool Intent| D[Guarded Tool Router]
    C -->|Plain Chat| E[Hybrid Brain: Groq LPU -> Ollama qwen3:8b]
    D --> E
    E --> F[Security Guard + Verification]
    F --> G[Offline pyttsx3 TTS + Dual-Mode HUD]
```

## Performance & Verification Benchmarks

| Component | Measured Metric | Notes |
| :--- | :--- | :--- |
| **Tool Router Gate** | `~0.0065 ms / query` | Deterministic OS/tool intent check; skips extra LLM calls on plain chat |
| **Security Redaction** | `~0.14 ms / call` | Pre-cloud regex scrubbing for API keys, JWTs, Bearer tokens, and secrets |
| **Groq LPU Chat (`openai/gpt-oss-20b`)** | `~964 ms avg` (`914?1047 ms`) | 3-run live API round-trip with offline Ollama (`qwen3:8b`) fallback |
| **Router Intent Eval (EN + Hinglish)** | `100.0%` (`50/50` in `2.6 ms`) | Automated CI gate (`scripts/eval_router.py`) with 0 false positives |
| **Offline Unit Tests** | `106 passing` (`~4.4 s`) | 40 root + 66 core tests automated via GitHub Actions CI |

## Interface Preview (Dual-Mode HUD)

JarvisAI ships with a compact floating **Capsule HUD** (`src/hud.py`) that expands on click into the full **Cyan Dashboard HUD** (`src/hud_dashboard.py`) with live telemetry and direct Wi-Fi/Bluetooth controls.

### Compact Floating Capsule HUD
![Jarvis Capsule HUD](assets/hud_capsule.png)

### Full Expandable Cyan Dashboard HUD
![Jarvis Full Dashboard HUD](assets/hud_dashboard.png)

## Key Features

- **Smart Ears (Voice + Wake Word)** (`src/smart_ears.py`, `src/listen.py`)
  - Local **Silero VAD** (ONNX CPU) noise filtering to reduce false triggers from background sound.
  - Hands-free **"Hey Jarvis"** wake word via **openWakeWord** (ONNX CPU) with a 20-second active follow-up window.
  - Online Google STT with offline Whisper fallback and customizable STT correction rules.
  - Offline `pyttsx3` text-to-speech by default (`src/speak.py`).
- **Local Semantic Memory / PDF RAG** (`src/local_rag.py`)
  - Indexes local `.pdf`, `.txt`, `.md`, `.py`, `.csv`, and `.json` files placed in `data/knowledge/`.
  - Uses **FastEmbed** (ONNX CPU) + **ChromaDB** (`data/rag_db/`) to inject relevant note excerpts into answers and respond to direct search commands.
- **Playwright Web Agent** (`src/web_agent.py`)
  - Controls an installed Chrome/Edge browser inside a dedicated worker thread.
  - Supports opening sites, clicking buttons/links (including ordinals like *"first link"*), typing into search fields, scrolling, navigation, listing links, and summarizing the active webpage.
- **Companion Memory & Proactive Check-Ins** (`src/companion_memory.py`, `src/action_memory.py`)
  - Captures dated tasks/events, greets with due/overdue reminders at startup, and tracks recent assistant actions.
- **Desktop, Window & System Automation** (`src/commands.py`, `src/window_control.py`, `src/system_control.py`, `src/browser.py`)
  - Opens/closes/switches apps and tabs, manages screenshots, clipboard, files, routines, and live web search (`src/live_knowledge.py`).
- **Privacy-First Packaging**
  - API keys (`.env`), private owner profile (`config/owner_private.json`), trained face model (`face_data/face_model.yml`), runtime screenshots, chat history, and local RAG data (`data/`) are excluded via `.gitignore`.

## Quick Setup (Windows / Python 3.13)

1. **Clone the repository:**
```powershell
git clone https://github.com/ayushpatelap94-collab/JarvisAI.git
cd JarvisAI
```

2. **Create a virtual environment & install dependencies:**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

3. **Configure environment variables:**
```powershell
Copy-Item .env.example .env
```
Open `.env` and add your API key(s) (for example, your Groq API key).

4. **Run JarvisAI:**
```powershell
python -m src.main
```

## Example Voice Commands

| Category | Example Commands |
|---|---|
| **Wake Word** | `"Hey Jarvis"`, `"Hey Jarvis open Notepad"` |
| **Local PDF / Notes RAG** | `"open knowledge folder"`, `"index knowledge"`, `"knowledge status"`, `"search my notes for <topic>"` |
| **Web Agent (Playwright)** | `"web open wikipedia"`, `"web type artificial intelligence"`, `"summarize this page"`, `"web click first link"`, `"web links"`, `"close web agent"` |
| **Desktop & Browser** | `"open notepad"`, `"switch to chrome"`, `"maximize chrome"`, `"close current tab"`, `"take screenshot"` |

### Optional Environment Flags
- `JARVIS_WAKE_WORD=0` - disable wake-word standby and use continuous listening.
- `JARVIS_WAKE_THRESHOLD=0.32` - adjust wake-word sensitivity (lower = easier to trigger).
- `JARVIS_WEB_HEADLESS=1` - run Playwright Web Agent headlessly.
- `JARVIS_TTS_ENGINE=edge` - switch TTS from default offline `pyttsx3` to `edge-tts`.

## Running Tests

```powershell
python -m unittest discover -s tests
```

## Third-Party Attribution

Open-source components and their installed versions/licenses are listed in [`THIRD_PARTY_LICENSES.txt`](THIRD_PARTY_LICENSES.txt).

## Author

**Ayush Patel**

## Notice

© 2026 Ayush Patel. All rights reserved. Published for academic demonstration and portfolio review.
