<div align="right">
  English | <a href="README.zh-tw.md">繁體中文</a>
</div>

# MeetingBro

**Open-source local-first AI meeting assistant for live transcription, translation, and meeting summaries.**

MeetingBro listens to your meetings, transcribes speech in real time, translates between languages, and generates live summaries — all without requiring any platform plugin or integration.

It works with Zoom, Teams, Google Meet, BBB, and any other platform, because it captures audio directly from your computer rather than connecting to a meeting API.

Platform support: Windows, macOS, and Linux.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![CI](https://github.com/armpro24-blip/MeetingBro/actions/workflows/ci.yml/badge.svg)](https://github.com/armpro24-blip/MeetingBro/actions/workflows/ci.yml)

---

<video src="https://github.com/user-attachments/assets/54111a42-2e80-416f-9ee5-1402a68e3cd7" autoplay loop muted playsinline width="100%"></video>

---

## What can MeetingBro do?

| Feature | Details |
|---|---|
| **Live transcription** | Real-time speech-to-text using Qwen3-ASR, running locally on your machine |
| **Live subtitles** | Optional translated subtitles for Chinese, English, and German |
| **Live translation** | Automatic translation between Chinese, English, and German |
| **Visual summaries** | MeetingBro recognizes meetings and lessons from the transcript. It shows progress and an estimated time while it builds a report. The app and offline HTML share the same timeline, comparison tables, charts and diagrams when the recording supports them. |
| **Rolling summary** | AI-generated summary of the last 3–5 minutes, refreshes automatically |
| **Meeting Board** | Cumulative overview: topics, decisions, action items, open questions |
| **Exportable notes** | Export full transcript, summary, and notes to Markdown files |
| **Meeting history** | Revisit, re-export, or delete past meetings from the in-app history browser (🕘) |
| **Fast live captions** | Optional streaming preview shows captions in ~1.5 s instead of waiting for the full segment — no extra model needed |
| **System audio capture** | Capture any meeting platform's audio (Windows native; macOS/Linux with loopback setup) |
| **Microphone capture** | Works on Windows, macOS, and Linux (in-person meetings) |
| **Local or cloud LLM** | Use OpenAI, Groq, Ollama, LM Studio, or any OpenAI-compatible API for summaries |

> **No API key is required to use transcription.** Without a configured summary model, only transcripts are shown and exported.

---

## Who is this for?

- Students attending online lectures who want automatic notes
- Professionals who attend meetings in a second language
- Researchers who need multilingual transcripts
- Privacy-conscious users who want local-first AI tools
- Developers who want to build on or extend a local meeting assistant

---

## Before you start

**Please read this before installing.**

- You will need to type a few commands in a terminal (command prompt). The instructions are step-by-step.
- **Windows is the easiest platform** right now. On Windows, MeetingBro can capture system audio (everything your speakers play), so it works with any meeting platform automatically.
- On **macOS and Linux**, microphone capture works. For online meetings, system audio capture is supported with the right setup: macOS uses a virtual loopback device plus a Multi-Output Device, and Linux uses PulseAudio/PipeWire loopback.
- **Install a Qwen3-ASR model before recording.** Choose 0.6B for lower resource use or 1.7B for higher accuracy. Both preview and final transcription share that model.
- **MeetingBro has three runtime modes**: `Summary only` for weaker devices, `Balanced` for most laptops/desktops, and `Performance` for stronger machines that can trade more compute for more aggressive realtime behavior.
- **Speech language is separate from runtime mode.** Set `Speech = Auto` for mixed-language meetings; set a specific speech language when the meeting stays in one language and you want tighter recognition.
- **Live captions reuse the selected Qwen model.** There is no separate preview engine or Whisper fallback.
- **The Qwen3 preview model is optional advanced setup** (about 700 MB) and is *not* required for fast captions (streaming covers that). Most users should start without it; it's an alternative preview backend for those who specifically want it.
- **An LLM API key is optional.** Without one, transcription still works perfectly. You only need a key for AI-generated summaries and translation. Some providers such as Groq or OpenRouter may offer a free tier — check their current pricing pages.

---

## Quick Start

The fastest way to get running is with the provided install / start scripts. See [Step-by-step installation](#step-by-step-installation) below for the manual equivalent.

**Windows (PowerShell):**
```powershell
.\scripts\install.ps1
.\scripts\start.ps1
```

**macOS / Linux:**
```bash
chmod +x scripts/install.sh scripts/start.sh
./scripts/install.sh
./scripts/start.sh
```

These scripts will:
- Check that Python 3.12+ and Node.js 20+ are installed.
- Create a Python virtual environment in `app/backend/.venv`.
- Install backend dependencies (`pip install -e .`).
- Copy `.env.example` to `app/backend/.env` if one does not exist.
- Install frontend dependencies (`npm install`).
- Start the managed backend (default port 8765).
- Start the frontend dev server (`npm run dev`).

Press `Ctrl+C` in the terminal to stop both services together.

### Qwen3-ASR on Apple Silicon

Install the local MLX model after installing the backend:

```bash
./scripts/install_qwen3_mlx.sh 0.6B
./scripts/install_qwen3_mlx.sh 1.7B
```

These install the compatible `moona3k/mlx-qwen3-asr-0.6b-4bit` (about 538 MB)
and `moona3k/mlx-qwen3-asr-1.7b-4bit` (about 1.2 GB) checkpoints into separate
local directories. In **Settings → Models → Qwen3-ASR**, select **0.6B** or
**1.7B** and save. Both live preview and final transcription use the selected
model. Apple Silicon uses MLX; other platforms use the local `qwen-asr` backend.
Model loading never silently falls back to another engine.

For a custom local model directory, set `MEETINGBRO_QWEN3_MLX_MODEL` on Apple
Silicon or `MEETINGBRO_QWEN3_MODEL` elsewhere. This explicit path overrides the
size-based default directory. Install complete files before starting the app.

> **Port note:** The desktop app defaults to port **8765** and uses the port in its user settings.

### Configure inside the app (no terminal, no .env editing)

The desktop app is designed so a non-technical user can set everything up from the UI:

- **Automatic backend** — the Electron app starts (and stops) the Python backend for you. While it warms up — including local speech-model loading — you see a "Starting / Preparing the speech model" screen instead of a blank window. If the backend can't start, the screen shows the error with **Retry** and **View log**. (Attaching to a manually started backend requires the same `MEETINGBRO_BACKEND_TOKEN` in both processes.)
- **In-app Settings (⚙ in the header)** — set your **LLM API key / base URL / model** (with a **Test connection** button), the **Qwen3-ASR model size (0.6B / 1.7B)**. Settings are saved per-user and applied by restarting the backend automatically (only when no session is recording). No `.env` editing required.
- **Audio device picker and level meter** — choose the microphone or system-output device and check its live input level before recording. The main recording page also shows the input level.
- **Clear feedback** — if summary generation fails (e.g. a rejected API key), no substitute report is published and the UI links to Settings.

> The in-app backend launcher uses `app/backend/.venv`, which **must be a Python 3.12+ environment** (run `scripts/install.ps1` / `install.sh` with Python 3.12 to create it). If your `.venv` was created with an older Python, recreate it or use the authenticated manual startup below.

### Linux setup

```bash
# Audio dependencies
sudo apt install portaudio19-dev libportaudio2

# Optional: install the Qwen3 ASR preview backend
pip install sherpa-onnx
pip install huggingface_hub
python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25', local_dir='models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25')"

# Electron sandbox permissions may be required on some Linux systems
sudo chown root:root app/frontend/node_modules/electron/dist/chrome-sandbox
sudo chmod 4755 app/frontend/node_modules/electron/dist/chrome-sandbox

npm run dev
```

### macOS setup

```bash
brew install portaudio
brew install --cask blackhole-2ch

# Optional: install the Qwen3 ASR preview backend
pip install sherpa-onnx
pip install huggingface_hub
python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25', local_dir='models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25')"

python3 -m pip install sounddevice
```

Then open **Audio MIDI Setup** and create a `Multi-Output Device`:

1. Click `+` → `Multi-Output Device`
2. Enable `BlackHole 2ch`
3. Enable your speakers or headphones
4. In `System Settings > Sound > Output`, select the new `Multi-Output Device`
5. In MeetingBro, choose `System Audio` / `loopback`

If you want to verify that macOS sees the virtual input, run:

```bash
python3 scripts/list_audio_devices.py
```

You should see a device like `BlackHole 2ch` with `max_in > 0`.

If you no longer need system audio after a meeting, switch the macOS output back to your normal speakers or headphones.


### Choose the right mode first

MeetingBro is easier to use if you pick a runtime mode based on your machine instead of turning random switches on and off.

| Mode | Best for | What it does |
|---|---|---|
| **Summary only** | Lower-end or older machines | Hides live transcript, minimizes realtime work, keeps transcript processing focused on generating summaries and final notes |
| **Balanced** | Most users | Best default tradeoff between responsiveness, transcript quality, subtitles, and summaries |
| **Performance** | Stronger CPUs/GPUs, mostly English meetings | Uses a more aggressive, quality-biased realtime configuration and expects more available compute |

Recommended starting point:

- If your machine struggles or the transcript falls behind, start with **Summary only**.
- If your machine is average and you want the normal MeetingBro experience, use **Balanced**.
- If your machine is strong and you want the most aggressive live behavior, try **Performance**.

Language choice is separate:

- Set **Speech = Auto** for multilingual meetings.
- Set **Speech = English / Chinese / German** for mostly single-language meetings.

---

## Step-by-step installation

### Requirements

| Tool | Version | How to get it |
|---|---|---|
| **Python** | 3.12 or later | [python.org](https://www.python.org/downloads/) or via Conda |
| **Conda** | any recent | [docs.conda.io](https://docs.conda.io/en/latest/miniconda.html) (Miniconda recommended) |
| **Node.js** | 18 or later | [nodejs.org](https://nodejs.org/) |
| **Git** | any | [git-scm.com](https://git-scm.com/) |

### Local model recommendations and minimum configuration

MeetingBro can run entirely on your machine: **Qwen3-ASR** for speech recognition and **Ollama** (or another local OpenAI-compatible server) for summaries. The values below are practical starting points, not hard guarantees. Long meetings, larger models, and running ASR and the summary model at the same time require more memory.

| | Minimum | Recommended | Comfortable |
|---|---|---|---|
| **System RAM** | 8 GB | 16 GB | 32 GB |
| **CPU** | 4 modern cores | 8 cores, or Apple Silicon M1 or newer | Apple Silicon M2 Pro/M3/M4, or 8+ core CPU |
| **GPU** | Not required | Apple Silicon GPU / Metal | Apple Silicon GPU, or NVIDIA GPU with 8 GB+ VRAM |
| **Free disk** | 10 GB | 20 GB | 30 GB+ |
| **Speech model** | Qwen3-ASR 0.6B | Qwen3-ASR 0.6B or 1.7B | Qwen3-ASR 1.7B |
| **Local summary model** | 3B–4B quantized (e.g. `qwen2.5:3b`) | 7B–8B Q4 (e.g. `qwen2.5:7b`, `llama3.1:8b`) | 8B–14B Q4 |
| **Runtime mode** | `Summary only` or `Balanced` | `Balanced` | `Performance` |

**Approximate model sizes:** Qwen3-ASR 0.6B ≈ 538 MB, Qwen3-ASR 1.7B ≈ 1.2 GB, Cantonese GGUF 1.7B Q4_K_M ≈ 1.46 GB. Local LLM downloads vary (a 3B Q4 model is typically 2 GB, and a 7B/8B Q4 model is typically 4–5 GB).

**Practical guidance:**

- **8 GB RAM:** use Qwen3-ASR 0.6B and a 3B local LLM. Prefer `Summary only`, and avoid running ASR and a large summary model at the same time.
- **16 GB RAM:** the recommended baseline for most users. 0.6B or 1.7B ASR plus a 7B/8B Q4 local LLM works with `Balanced`.
- **32 GB RAM:** comfortable for 1.7B ASR plus an 8B/14B local LLM and longer meetings.
- **CPU-only:** works, but is slower. Prefer 0.6B ASR and a small 3B LLM; expect higher latency.
- **Apple Silicon:** recommended. MLX accelerates Qwen3-ASR, and Metal can also accelerate Ollama.
- **Windows/Linux + NVIDIA:** optional CUDA acceleration may improve local GGUF/Ollama performance.
- Local ASR and local summaries share CPU, GPU and RAM. Under memory pressure, MeetingBro may defer work; use a smaller model or a cloud summary provider if needed.
- These minimums do not guarantee a specific latency for every meeting. Actual performance depends on audio length, model quantization, OS and available GPU.

Optional local summary configuration in `app/backend/.env`:

```env
MEETINGBRO_LLM_API_KEY=ollama
MEETINGBRO_LLM_BASE_URL=http://127.0.0.1:11434/v1
MEETINGBRO_LLM_MODEL=qwen2.5:3b
```

Then run `ollama pull qwen2.5:3b` (or `qwen2.5:7b`). In **Settings → Models**, choose Ollama, refresh the local model list, select the model, and use **Test connection**. See [docs/llm-providers.md](docs/llm-providers.md) for more local and cloud options. The optional Cantonese GGUF model is documented in [README.zh-tw.md](README.zh-tw.md#香港粵語-gguf-模型).

To use **LM Studio**, start its local server from the **Developer** tab. In MeetingBro, choose **Settings → Models → LM Studio**, refresh the model list, select a model, test the connection, and save. [LM Studio setup](docs/llm-providers.md#lm-studio-local)

### Step 1 — Clone the repository

```bash
git clone https://github.com/armpro24-blip/MeetingBro.git
cd MeetingBro
```

### Step 2 — Create a Python environment

```bash
conda create -n MeetingBro python=3.12 -y
conda activate MeetingBro
```

You will need to run `conda activate MeetingBro` every time you open a new terminal to work on MeetingBro.

### Step 3 — Install the backend

```bash
cd app/backend
# Apple Silicon
pip install -e ".[mlx]"
# Windows / Linux / Intel Mac
pip install -e ".[qwen]"
```

**Windows only** — install the WASAPI loopback helper library:

```bash
pip install "soundcard>=0.4"
```

This lets MeetingBro capture audio from Zoom, Teams, and other apps without any plugin.

Go back to the project root:

```bash
cd ../..
```

### Step 4 — Configure

Copy the configuration template:

```bash
# macOS / Linux
cp .env.example .env

# Windows (PowerShell)
Copy-Item .env.example .env

# Windows (Command Prompt)
copy .env.example .env
```

Open `.env` in any text editor. The defaults work without changes, but if you want AI summaries, add your LLM key (see [LLM setup](#llm-setup-for-ai-summaries) below).

### Step 5 — Install the selected speech model

On Apple Silicon, run the installer above from the project root. On other platforms:

```bash
hf download Qwen/Qwen3-ASR-0.6B --local-dir models/Qwen3-ASR-0.6B
hf download Qwen/Qwen3-ASR-1.7B --local-dir models/Qwen3-ASR-1.7B
```

Select the installed size in Settings or set `MEETINGBRO_QWEN3_MODEL_SIZE=0.6B`
(or `1.7B`) for terminal startup. Only these two sizes are accepted.

### Step 6 — Install the frontend

```bash
cd app/frontend
npm install
cd ../..
```

---

## LLM setup for AI summaries

MeetingBro uses an **optional** cloud or local LLM for:

- AI meeting summaries (Rolling Summary and Meeting Board)
- Translation between Chinese, English, and German

**Without a summary model:** transcription still works; no summaries or report HTML are published. Local Ollama can provide summaries without a cloud API key.

**With a key:** the easiest way is the in-app **Settings (⚙)** panel — paste your key, pick a provider preset, and click **Test connection**. Or set these three lines in your `.env` file:

```env
MEETINGBRO_LLM_API_KEY=your_api_key_here
MEETINGBRO_LLM_BASE_URL=https://api.openai.com/v1
MEETINGBRO_LLM_MODEL=gpt-4o-mini
```

Supported providers include **OpenAI, Groq, Mistral AI, OpenRouter, Together AI**, and the local providers **Ollama** and **LM Studio**.

→ **See [docs/llm-providers.md](docs/llm-providers.md) for full setup instructions for each provider.**

> **Privacy note:** Only the text transcript is sent to the LLM provider you configure. Audio capture and Qwen3 transcription run entirely on your machine. If you use a local LLM such as Ollama, no data leaves your device at all.

---

## Running MeetingBro

Run `npm run dev` in `app/frontend` to open Electron and start its managed backend. The desktop app creates a new access token each time it launches a backend.

For a manual backend, generate a session token in your shell and export it before you start Python:

```bash
export MEETINGBRO_BACKEND_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
cd app/backend
meetingbro-backend
```

To attach Electron, set the same token in the shell that runs `npm run dev`. For direct HTTP calls, pass `Authorization: Bearer <token>`. For a standalone development browser at the default port, run `npm run dev:vite` and open `http://localhost:5173/#backend-token=<token>` in a private tab. The app removes the token from the address bar and keeps it for that tab. Browser exports stay under `MEETINGBRO_EXPORT_ROOT`; use the desktop folder picker to export to a different directory.

---

## First successful run checklist

> **Just want to see it work?** Click **▶ Try sample** (next to Start). It replays
> a bundled demo clip through the full transcribe → summarize pipeline — no
> microphone, meeting, or loopback setup required. Best way to confirm your
> install before configuring real audio capture.

Before starting a session, verify:

- [ ] Backend is running (see terminal output above)
- [ ] Electron window has opened
- [ ] Audio device is selected in the UI
- [ ] For online meetings: select "System Audio" (macOS needs `BlackHole` + `Multi-Output Device`; Linux needs a loopback monitor)
- [ ] For in-person meetings: select your microphone

Click **Start Session** and speak a few words. You should see text appear in the transcript panel within a few seconds.

Before your first real meeting, choose a mode that matches your device:

- **Summary only** if you care more about final notes than live transcript.
- **Balanced** if you want the standard experience.
- **Performance** if your machine is strong and you want the heaviest realtime setup.

If the Qwen3 model hasn't been used before, the first transcription may take 10–30 seconds while the model loads. Subsequent transcriptions are faster.

---

## How it works

MeetingBro captures audio from your computer and processes it through a local pipeline:

```
Audio source (mic or system audio)
    ↓ Voice Activity Detection (VAD)
    ↓ Qwen3-ASR 0.6B or 1.7B (shared preview + final transcription)
    ↓ Speaker diarization (optional)
    ↓ Translation (optional, via LLM)
    ↓ Summarization (optional, via LLM)
    ↓ Live UI (transcript + summaries)
    ↓ Export (standalone interactive HTML + Markdown/JSON)
```

Qwen3-ASR is the only speech engine. After recording, the configured summary
provider generates a validated structured report, rendered as one interactive
HTML summary. Use **Settings → Models → OpenRouter**, enter an API key and
model ID, then **Test connection** and **Save & apply**. Cloud providers receive
the text transcript; speech recognition remains local. No cloud call is made
when the provider is unconfigured.

The summary supports topic navigation, comparison/concept buttons that reveal
explanations, ordered flows, checkable actions, and expandable transcript sources.
These controls also work in the exported standalone HTML. Checkbox state lasts
for the current view; it is not a task synchronization service. Existing records
can use **Generate summary** at the top left of the summary page to generate a new report.
Periodic summaries are off by default: turn on **Automatically generate summaries**
to check every 5 minutes until the first successful summary, then every 10 minutes
when the transcript changes. **Stopping a recording always queues one final summary**
after its transcript is saved, independently of the periodic switch. These model
requests may incur provider charges. Failed requests disable periodic generation.
Without a successful model result, exports contain only `transcript.md` and
`metadata.json` (plus user-authored notes, if any); legacy extracts are hidden.
After successful generation, exports also include `summary.md` and `meeting-report.html`.
Right-click a history item to delete it; a confirmation warns that deletion
cannot be undone. Exported files remain independent copies.

Two audio capture modes:

- **Online mode** (Windows/macOS/Linux): captures system audio (macOS needs a virtual loopback device such as BlackHole plus a Multi-Output Device)
- **Offline mode** (all platforms): captures microphone — works for in-person meetings

See [docs/architecture.md](docs/architecture.md) for a full technical overview.

---

## Troubleshooting

Common issues and solutions are in **[docs/troubleshooting.md](docs/troubleshooting.md)**.

Quick checks:

1. Run `python scripts/dep_check.py` to verify all dependencies are installed.
2. Run `python scripts/list_audio_devices.py` to see available audio devices.
3. Make sure the backend is running before starting the frontend.

---

## Platform support

| Platform | Microphone | System audio | Notes |
|---|---|---|---|
| Windows 10/11 | ✅ | ✅ | Full support |
| macOS | ✅ | ⚠️ | System audio needs `BlackHole` (or similar) plus a `Multi-Output Device` |
| Linux | ✅ | ⚠️ | System audio via PulseAudio/PipeWire loopback (manual setup) |

See [docs/platform-support.md](docs/platform-support.md) for detailed instructions per platform.

---

## Frequently asked questions

See **[docs/faq.md](docs/faq.md)** for answers to common questions.

---

## Contributing

See **[CONTRIBUTING.md](CONTRIBUTING.md)** for how to set up a development environment, run tests, and submit pull requests.

---

## Documentation index

| Document | Contents |
|---|---|
| [README.md](README.md) | This file — overview and quick start |
| [docs/llm-providers.md](docs/llm-providers.md) | How to configure an LLM API key |
| [docs/platform-support.md](docs/platform-support.md) | OS-specific audio setup |
| [docs/architecture.md](docs/architecture.md) | Technical architecture and component overview |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems and solutions |
| [docs/faq.md](docs/faq.md) | Frequently asked questions |
| [docs/roadmap.md](docs/roadmap.md) | Development roadmap |
| [docs/optimization-2026-06.md](docs/optimization-2026-06.md) | 2026-06 accuracy + latency optimization report (what shipped, what didn't, and why) |
| [docs/benchmarks/baseline-2026-06.md](docs/benchmarks/baseline-2026-06.md) | Reproducible WER/CER + latency baseline |
| [docs/benchmarks/frontier-latency-accuracy-notes.md](docs/benchmarks/frontier-latency-accuracy-notes.md) | Latency × accuracy frontier findings (why the formal-lane median is structural) |
| [docs/benchmarks/streaming-whisper-2026-06.md](docs/benchmarks/streaming-whisper-2026-06.md) | Streaming-Whisper caption lane benchmark (latency + WER vs the formal lane) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup and contribution guide |
| [docs/product-principles.md](docs/product-principles.md) | Product and engineering principles |

---

## Suggested GitHub topics

Add these topics to the repository on GitHub for discoverability:

`meeting-assistant` `speech-to-text` `live-transcription` `transcription` `ai-summary` `live-translation` `qwen3-asr` `local-ai` `offline-first` `privacy` `electron` `fastapi` `python` `multilingual` `open-source`

---

## License

MIT — see [LICENSE](LICENSE).
