# Whisper Easy

Modern Windows desktop GUI and CLI for local audio/video transcription powered by `faster-whisper` and `ffmpeg`.

## Features

- **Direct audio/video decoding via `ffmpeg`**: Accepts `.mp3`, `.wav`, `.m4a`, `.flac`, `.ogg`, `.opus`, `.aac`, `.wma`, `.mp4`, `.mkv`, `.mov`, `.avi`, `.webm`, `.m4v`, and `.ts` directly (no intermediate MP3 conversion).
- **Modern dark desktop GUI (`pywebview` / Windows WebView2 + HTML/CSS/JS)**:
  - Custom app icon in the Windows taskbar and clean modern typography (`Segoe UI Variable` + `Cascadia Mono`).
  - Bilingual interface (**English / Turkish**) with instant live switching.
  - File picker, folder batch processing, native drag-and-drop overlay, and per-file queue status badges (`⏳`, `▶`, `✓`, `↷`, `✗`, `■`).
  - **All Whisper languages** + Auto-detect, searchable dropdown popover, and ★ **pinned favorites** at the top.
  - **Model info cards** (`large-v3`, `turbo`, `medium`, `small`) showing disk size, VRAM footprint, and speed/accuracy tradeoffs.
  - **Output formats & destination**: `TXT`, `SRT`, or `TXT + SRT`, optional timestamps in TXT, custom **Save to** output folder (or same folder as input), and existing-file policy (`Overwrite`, `Skip`, or `Rename`).
  - **Colorful live activity log**: Percentage milestone updates with real segment/ETA stats, optional **Live text** toggle, animated spinner, download speed + ETA when fetching a new model, and real-time elapsed/ETA progress bar.
  - **VRAM management**: Model stays cached in VRAM across files for fast batch runs, with a one-click **Unload VRAM** button and optional **Auto-unload VRAM when done**.
- **Automatic CUDA → CPU fallback**: Uses NVIDIA GPU (`cuda` / `float16`) when available, and automatically falls back to `cpu` / `int8` if CUDA is unavailable or fails at runtime.
- **VAD retry**: Uses Silero VAD by default and automatically retries without VAD if no speech segments are detected (helpful for very quiet recordings).

## Requirements

- Windows 10/11 (PowerShell 5.1+)
- **Microsoft Edge WebView2 Runtime** (pre-installed on Windows 11 and most Windows 10 systems)
- Python 3.10–3.13
- `ffmpeg` available on `PATH`
- Optional: NVIDIA GPU with CUDA 12 drivers for fast `float16` inference

## Setup

Run the setup script from PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1`:
1. Checks that `ffmpeg` is available on `PATH`.
2. Reuses an existing virtual environment if found (`$env:WHISPER_VENV`, `.\.venv`, or `..\whisper-env`), or creates a new `.\.venv`.
3. Installs any missing packages from `requirements.txt` (plus CUDA 12 runtime packages unless `-CpuOnly` is passed) and verifies the environment.

## Usage

### GUI

Double-click `whisper-easy.cmd` (launches without a console window).

1. Drag and drop files or folders onto the window, or click **Add Files** / **Add Folder**.
2. Pick a model, language (use **★** to pin favorites), output format (`TXT` / `SRT` / `TXT + SRT`), and existing-file policy (`Overwrite` / `Skip` / `Rename`). All preferences are saved in `config.json`.
3. Click **Start**. Stopping mid-file cancels cleanly without writing partial output files.

Example `.txt` output:

```text
# sample.mp4 | lang=tr (0.98) | dur=42.5s

[    0.0-    4.2] Merhaba, bu bir test kaydıdır.
```

### CLI

```powershell
.\.venv\Scripts\python.exe -m src.cli "C:\path\to\audio.mp4" -m large-v3 -l tr -f both --existing skip
```

Options: `-m/--model`, `-l/--language`, `-f/--format {txt,srt,both}`, `--no-timestamps`, `--existing {overwrite,skip,rename}`, `-o/--output-dir`, `--cpu`.

## Limitations & Notes

- **Quiet audio or music-only tracks**: Whisper may hallucinate repetitive text when a recording contains only music, noise, or near-silence.
- **Very long recordings**: `ffmpeg` decodes the full track into 16 kHz mono `float32` PCM in RAM (~230 MB per hour of audio). Extremely long recordings (6+ hours) will use significant RAM.
- **Speed**: On an NVIDIA RTX GPU (`float16`), `large-v3` typically runs ~6–8× faster than real time (`turbo` is ~2–3× faster). CPU (`int8`) is significantly slower.
- **Disk vs. VRAM cache**: Models download once to `%USERPROFILE%\.cache\huggingface` and remain on disk. Switching models or clicking **Unload VRAM** frees GPU/RAM memory without deleting the downloaded model files.
- **Same-basename files**: If a folder contains both `clip.mp4` and `clip.mp3`, use the `Rename` existing-file policy to avoid overwriting `clip.txt`.

## License

[MIT](LICENSE)
