# Whisper Easy

[![CI](https://github.com/ismimberkay/whisper-easy/actions/workflows/ci.yml/badge.svg)](https://github.com/ismimberkay/whisper-easy/actions/workflows/ci.yml)
[![Python 3.10-3.13](https://img.shields.io/badge/Python-3.10--3.13-3776AB?style=flat-square&logo=python&logoColor=white)](#installation)
[![Local-Only](https://img.shields.io/badge/Inference-Local--Only-16A34A?style=flat-square)](#privacy--offline-behavior)
[![Windows 10/11](https://img.shields.io/badge/OS-Windows%2010%2F11-0078D6?style=flat-square)](#installation)
[![Version: v1.0.0](https://img.shields.io/badge/Version-v1.0.0-2563EB?style=flat-square)](https://github.com/ismimberkay/whisper-easy/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-475569?style=flat-square)](#license)

<p align="center">
  <a href="https://berkaymanci.cloud/"><img src="https://img.shields.io/badge/WEB-berkaymanci.cloud-0F172A?style=for-the-badge&labelColor=1E293B" alt="berkaymanci.cloud" /></a>
  <a href="mailto:contact@berkaymanci.cloud"><img src="https://img.shields.io/badge/MAIL-contact%40berkaymanci.cloud-2563EB?style=for-the-badge&labelColor=1E293B" alt="contact@berkaymanci.cloud" /></a>
</p>

**A Windows desktop tool that transcribes local audio and video files directly through ffmpeg and faster-whisper—producing timestamped TXT and SRT transcripts offline without intermediate format conversion.**

Built with **Python**, **faster-whisper**, **CTranslate2**, **ffmpeg**, and **pywebview** on **Microsoft Edge WebView2**. It runs on Windows 10/11 using NVIDIA CUDA (`float16`) when available and falls back automatically to CPU (`int8`) if CUDA is missing or fails at runtime. All audio decoding and speech recognition work completely offline on your machine once models are cached; network requests happen only when downloading uncached model weights from Hugging Face or when you trigger an optional manual update check against GitHub Releases.

> **Quick Start:** Run `powershell -ExecutionPolicy Bypass -File .\setup.ps1` once, then double-click `whisper-easy.cmd` to open the desktop app.

---

## Quick Navigation

**For Users:** [Installation](#installation) · [Usage](#usage) · [Features](#features) · [Known Limitations](#known-limitations)
**For Developers:** [Privacy & Offline Behavior](#privacy--offline-behavior) · [Architecture & Project Structure](#architecture--project-structure) · [License](#license)

---

## Why This Tool?

* **No intermediate conversion:** Decodes 15 audio and video formats directly via `ffmpeg` into a 16 kHz mono `float32` PCM stream in memory instead of writing temporary MP3 or WAV files to disk.
* **Resilient local inference:** Detects CUDA 12 DLLs automatically, falls back to CPU `int8` on initialization or runtime errors, and retries without Silero VAD when quiet recordings return zero segments.
* **Batch-ready desktop workflow:** Keeps the active Whisper model cached in VRAM across queued files, supports drag-and-drop folders, live elapsed/ETA tracking, instant `ffmpeg` cancellation, and one-click VRAM unloading.

---

## Installation

**Requirements:** Windows 10/11 (PowerShell 5.1+), Microsoft Edge WebView2 Runtime, Python 3.10–3.13, `ffmpeg` on `PATH`, and an NVIDIA GPU with CUDA 12 drivers for `float16` acceleration (optional; CPU `int8` works without a GPU).

1. Clone the repository and open PowerShell in the project folder:

```bash
git clone https://github.com/ismimberkay/whisper-easy.git
cd whisper-easy
```

2. Run the setup script:

```bash
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

To skip NVIDIA CUDA 12 runtime packages (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`) on a CPU-only machine:

```bash
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -CpuOnly
```

`setup.ps1` checks for `ffmpeg`, reuses an existing virtual environment if found (`$env:WHISPER_VENV`, `.\.venv`, or `..\whisper-env`) or creates `.\.venv`, installs `requirements.txt`, and verifies `faster-whisper`, `pywebview`, and CUDA device detection.

---

## Usage

### Desktop GUI

Double-click `whisper-easy.cmd` (resolves `WHISPER_VENV`, then `.\.venv`, then `..\whisper-env` and launches `pythonw.exe -m src.gui`).

1. Drag and drop audio/video files or folders onto the window, or click **Add Files** / **Add Folder**.
2. Review or adjust settings (persisted automatically in `config.json`):
   * **Model:** `large-v3` (default), `turbo`, `medium`, or `small`.
   * **Language:** `Auto-detect` (default) or any of 100 Whisper languages, searchable with pinned favorites (`tr`, `en`, `de` by default).
   * **Output:** `TXT` (default), `SRT`, or `TXT + SRT`, with timestamps enabled by default for TXT.
   * **If exists:** `Overwrite` (default), `Skip`, or `Rename` (`filename (1).txt`).
   * **Save to:** Same folder as input file (default) or a custom output folder.
   * **UI Language:** `EN` (default) or `TR` via the top-right toggle.
3. Click **Start**. Click **Stop** to cancel cleanly without writing partial output files. Click **Unload VRAM** (or enable **Auto-unload VRAM when done**) to free GPU/RAM memory while keeping model files on disk.

Example `.txt` output:

```text
# sample.mp4 | lang=en (0.98) | dur=4.8s

[    0.0-    4.0] Hello world. This is a quick whisper transcription test.
```

### CLI

Run batch or single-file transcription from the terminal:

```bash
# Windows PowerShell
.\.venv\Scripts\python.exe -m src.cli "C:\path\to\media.mp4" -m large-v3 -l auto -f both --existing skip -o "C:\path\to\out"

# macOS / Linux (CLI only)
.venv/bin/python -m src.cli "/path/to/media.mp4" -m large-v3 -l auto -f both --existing skip -o "/path/to/out"
```

Supported flags: `-m/--model {large-v3,turbo,medium,small}`, `-l/--language LANG`, `-f/--format {txt,srt,both}`, `--no-timestamps`, `--existing {overwrite,skip,rename}`, `-o/--output-dir DIR`, `--cpu`.

---

## Features

| Area | Capability |
| --- | --- |
| **Media Decoding** | Decodes `.mp3`, `.wav`, `.m4a`, `.flac`, `.ogg`, `.opus`, `.aac`, `.wma`, `.mp4`, `.mkv`, `.mov`, `.avi`, `.webm`, `.m4v`, and `.ts` directly via `ffmpeg` to 16 kHz mono `float32` PCM (`-vn -ac 1 -ar 16000 -f f32le`). |
| **Models** | `large-v3` (~3.1 GB, ~4–5 GB VRAM), `turbo` (~1.6 GB, ~2–3 GB VRAM), `medium` (~1.5 GB, ~2 GB VRAM), `small` (~500 MB, ~1 GB VRAM); cached in VRAM across batch items. |
| **Inference & Fallback** | `beam_size=5`, `condition_on_previous_text=False`, Silero VAD with automatic no-VAD retry when 0 segments are returned; automatic `cuda/float16` to `cpu/int8` fallback on init or runtime failure. |
| **Languages** | Auto-detect plus 100 Whisper ISO language codes, searchable dropdown popover, and persistent favorite pinning. |
| **Outputs & Policies** | UTF-8 `.txt` (with or without `[start-end]` timestamps) and `.srt` subtitles; `overwrite`, `skip` (writes only missing formats in `both` mode), and `rename` collision policies; custom output directory. |
| **Progress & Cancellation** | Separate transcription timer for ETA, percentage milestone log updates (10/25/45/65/85%), optional `Live text` segment stream, 500-line DOM log cap, 120 ms progress throttling, download speed/ETA via `tqdm`, and active `ffmpeg` process termination on cancel. |
| **Desktop Shell** | Custom multi-size `.ico` taskbar icon (`AppUserModelID`), bilingual `EN`/`TR` UI, native Windows file/folder dialogs, drag-and-drop overlay, and `MessageBoxW` startup error reporting under `pythonw.exe`. |

---

## Privacy & Offline Behavior

| Source | Data Provided | Cache TTL |
| --- | --- | --- |
| **Hugging Face Hub** (`huggingface_hub`) | Model weights (`config.json`, `preprocessor_config.json`, `model.bin`, `tokenizer.json`, `vocabulary.*`) on first use of each model | Persistent on disk in `%USERPROFILE%\.cache\huggingface` until manually deleted |
| **GitHub Releases API** (`api.github.com/repos/ismimberkay/whisper-easy/releases/latest`) | Latest release tag and notes only on manual update check (`8 s` timeout, `512 KB` response cap; release URLs allowlisted to `https://github.com/ismimberkay/whisper-easy/releases/*`) | None (fetched on demand only) |
| **Local Filesystem** | Input audio/video files, generated `.txt`/`.srt` outputs, and user preferences in `config.json` | Local only; never uploaded |

* **What stays local:** All media files, decoded PCM audio, transcripts, and `config.json` remain on your machine. No telemetry, analytics, or external transcription APIs are used.
* **What leaves the machine:** HTTPS requests to Hugging Face Hub only when a selected model is not yet cached locally, plus an optional on-demand request to GitHub Releases when you manually check for updates.
* **Offline behavior:** Works completely offline once a model is downloaded—`snapshot_download(..., local_files_only=True)` loads it directly from disk with no internet connection required.

---

## Architecture & Project Structure

<details>
<summary><strong>Directory Tree</strong></summary>

```text
whisper-easy/
├── assets/
│   └── whisper-easy.ico     # Multi-size Windows app/taskbar icon (16-256 px)
├── src/
│   ├── __init__.py
│   ├── catalog.py           # 4 Whisper model cards + 100 ISO language definitions
│   ├── cli.py               # Command-line entry point with progress and Ctrl+C handling
│   ├── engine.py            # ffmpeg Popen decoder, faster-whisper wrapper, VRAM cache, SRT/TXT writer
│   ├── gui.py               # pywebview JS-Python bridge, native dialogs, drag-and-drop, crash guard
│   ├── i18n.py              # EN/TR UI strings and milestone message pools
│   └── ui/
│       ├── index.html       # WebView2 desktop layout
│       ├── styles.css       # Dark theme, custom popovers, switches, progress animations
│       └── app.js           # Frontend state, ETA ticker, milestone logger, event handling
├── .gitignore
├── LICENSE                  # MIT License
├── README.md
├── requirements.txt         # faster-whisper, numpy, pywebview>=6.0.0
├── setup.ps1                # PowerShell 5.1+ setup and verification script (UTF-8 BOM)
└── whisper-easy.cmd         # Double-click Windows launcher
```

</details>

---

## Known Limitations

* **Quiet audio and music-only tracks:** Whisper can hallucinate repetitive text on recordings containing only background music, noise, or near-silence.
* **Memory usage on very long recordings:** `ffmpeg` decodes the full audio stream into 16 kHz mono `float32` PCM in RAM (~230 MB per hour of audio). Multi-hour recordings (6+ hours) require proportional free RAM.
* **First-run downloads:** Uncached models download 500 MB (`small`) to 3.1 GB (`large-v3`) before the first transcription starts.
* **Platform scope:** The GUI launcher (`whisper-easy.cmd`), `setup.ps1`, and WebView2 taskbar integration target Windows 10/11; the CLI (`src/cli.py`) is cross-platform where `ffmpeg` and `faster-whisper` are available.
* **Same-basename inputs:** If a folder contains both `clip.mp4` and `clip.mp3`, use the `Rename` policy to prevent `clip.txt` from being overwritten.

---

## License

MIT — see [LICENSE](LICENSE).
