from __future__ import annotations

import gc
import glob
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from src.catalog import MODELS, WHISPER_LANGUAGES

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

LANGUAGES = ("auto",) + tuple(WHISPER_LANGUAGES.keys())
OUTPUT_FORMATS = ("txt", "srt", "both")
EXISTING_POLICIES = ("overwrite", "skip", "rename")

MEDIA_EXTENSIONS = frozenset({
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma",
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts",
})

_MODEL_ALLOW_PATTERNS = [
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
]

_CUDA_DLLS_CONFIGURED = False


def _configure_cuda_dlls() -> None:
    global _CUDA_DLLS_CONFIGURED
    if _CUDA_DLLS_CONFIGURED or sys.platform != "win32":
        return
    _CUDA_DLLS_CONFIGURED = True
    nvidia_root = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    for dll_dir in glob.glob(os.path.join(nvidia_root, "*", "bin")):
        if os.path.isdir(dll_dir):
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(dll_dir)
            os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")


class TranscriptionCancelled(Exception):
    """Raised when transcription is cancelled by the user."""


@dataclass
class TranscriptionResult:
    input_path: Path
    output_paths: list[Path]
    language: str
    language_probability: float
    duration: float
    segment_count: int
    elapsed: float
    device: str
    compute_type: str
    skipped: bool = False


def collect_media_files(paths: Iterable[str | Path]) -> list[Path]:
    """Expand files and folders into a deduplicated list of supported media files."""
    seen: set[Path] = set()
    result: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            if p.suffix.lower() not in MEDIA_EXTENSIONS:
                continue
            resolved = p.resolve()
            if resolved not in seen:
                seen.add(resolved)
                result.append(resolved)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in MEDIA_EXTENSIONS:
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        result.append(resolved)
    return result


def decode_audio_ffmpeg(
    input_path: Path,
    cancel_event: threading.Event | None = None,
) -> np.ndarray:
    """Decode any audio/video file to 16 kHz mono float32 PCM via ffmpeg with cancel support."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found on PATH. Install ffmpeg and restart the app.")

    cmd = [
        ffmpeg_bin, "-v", "error",
        "-i", str(input_path),
        "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
    ]
    kwargs: dict = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = subprocess.Popen(cmd, **kwargs)
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    def _drain(stream, bucket: list[bytes]) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                bucket.append(chunk)
        finally:
            stream.close()

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()

    cancelled = False
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        t_out.join(timeout=2)
        t_err.join(timeout=2)

    if cancelled:
        raise TranscriptionCancelled("Cancelled by user.")

    if proc.returncode != 0:
        err = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg decode failed ({proc.returncode}): {err or input_path.name}")

    raw = b"".join(stdout_chunks)
    if not raw:
        raise RuntimeError(f"ffmpeg produced empty audio stream: {input_path.name}")
    return np.frombuffer(raw, dtype=np.float32)


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _resolve_output_targets(
    src: Path,
    output_format: str,
    existing_policy: str,
    output_dir: Path | None = None,
) -> tuple[list[tuple[str, Path]], bool]:
    exts = ["txt", "srt"] if output_format == "both" else [output_format]
    target_dir = output_dir if output_dir is not None else src.parent
    base_targets = [(ext, target_dir / f"{src.stem}.{ext}") for ext in exts]

    if existing_policy == "skip":
        missing = [(ext, p) for ext, p in base_targets if not p.exists()]
        if not missing:
            return base_targets, True
        return missing, False

    if existing_policy == "rename" and any(p.exists() for _, p in base_targets):
        counter = 1
        while True:
            cand = [(ext, target_dir / f"{src.stem} ({counter}).{ext}") for ext in exts]
            if not any(p.exists() for _, p in cand):
                return cand, False
            counter += 1

    return base_targets, False


def _ensure_model_downloaded(
    model_name: str,
    on_download_progress: Callable[[int, int, float, float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Return local cached directory for a model, downloading with progress callbacks if needed."""
    from faster_whisper.utils import _MODELS
    from huggingface_hub import snapshot_download

    repo_id = _MODELS.get(model_name, model_name)
    if os.path.isdir(model_name):
        return model_name

    try:
        return snapshot_download(
            repo_id,
            allow_patterns=_MODEL_ALLOW_PATTERNS,
            local_files_only=True,
        )
    except Exception:
        pass

    if cancel_event is not None and cancel_event.is_set():
        raise TranscriptionCancelled("Cancelled by user.")

    if on_log:
        on_log(f"Downloading model '{model_name}' from Hugging Face ({repo_id})...")

    from tqdm import tqdm as _BaseTqdm

    class _DownloadTracker(_BaseTqdm):
        """tqdm subclass for huggingface_hub.snapshot_download with cancel & GUI callbacks."""

        def __init__(self, *args, **kwargs) -> None:
            kwargs.setdefault("disable", False)
            super().__init__(*args, **kwargs)
            self._dl_start = time.time()
            self._last_emit = 0.0

        def display(self, msg=None, pos=None) -> None:
            # Suppress console progress rendering; progress is forwarded to callbacks.
            return None

        def update(self, n: int = 1):
            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelled("Cancelled by user.")
            res = super().update(n)
            total = int(self.total or 0)
            now = time.time()
            if on_download_progress and total > 1024 * 1024 and (now - self._last_emit >= 0.25 or self.n >= total):
                self._last_emit = now
                elapsed = max(now - self._dl_start, 0.001)
                speed = self.n / elapsed
                eta = max(0.0, (total - self.n) / speed) if speed > 0 else 0.0
                on_download_progress(int(self.n), total, speed, eta, str(self.desc or model_name))
            return res

        def close(self) -> None:
            total = int(self.total or 0)
            if on_download_progress and total > 1024 * 1024 and self.n >= total:
                elapsed = max(time.time() - self._dl_start, 0.001)
                on_download_progress(total, total, total / elapsed, 0.0, str(self.desc or model_name))
            super().close()

    return snapshot_download(
        repo_id,
        allow_patterns=_MODEL_ALLOW_PATTERNS,
        tqdm_class=_DownloadTracker,
    )


class TranscriptionEngine:
    """Stateful faster-whisper wrapper with model caching, VRAM unload, and CUDA -> CPU/int8 fallback."""

    def __init__(self) -> None:
        self._model = None
        self._model_name: str | None = None
        self._device: str = ""
        self._compute_type: str = ""

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    @property
    def loaded_model_name(self) -> str | None:
        return self._model_name

    @property
    def device(self) -> str:
        return self._device

    @property
    def compute_type(self) -> str:
        return self._compute_type

    def unload_model(self) -> bool:
        """Release the loaded model from VRAM/RAM without deleting disk cache."""
        if self._model is None:
            return False
        self._model = None
        self._model_name = None
        self._device = ""
        self._compute_type = ""
        gc.collect()
        return True

    def _load_model(
        self,
        model_name: str,
        force_cpu: bool = False,
        on_stage: Callable[[str], None] | None = None,
        on_download_progress: Callable[[int, int, float, float, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if (
            self._model is not None
            and self._model_name == model_name
            and (not force_cpu or self._device == "cpu")
        ):
            return

        _configure_cuda_dlls()
        import ctranslate2
        from faster_whisper import WhisperModel

        if self._model is not None:
            self.unload_model()

        log = on_log or (lambda _msg: None)
        stage = on_stage or (lambda _s: None)

        stage("downloading")
        local_model_dir = _ensure_model_downloaded(
            model_name,
            on_download_progress=on_download_progress,
            on_log=log,
            cancel_event=cancel_event,
        )

        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled("Cancelled by user.")

        stage("loading")
        if not force_cpu:
            cuda_count = 0
            try:
                cuda_count = ctranslate2.get_cuda_device_count()
            except Exception:
                cuda_count = 0

            if cuda_count > 0:
                try:
                    log(f"Loading model: {model_name} (CUDA / float16)...")
                    self._model = WhisperModel(local_model_dir, device="cuda", compute_type="float16")
                    self._model_name = model_name
                    self._device = "cuda"
                    self._compute_type = "float16"
                    return
                except Exception as exc:
                    log(f"CUDA init failed ({exc}); falling back to CPU/int8...")
            else:
                log("No CUDA device found; falling back to CPU/int8...")

        log(f"Loading model: {model_name} (CPU / int8)...")
        self._model = WhisperModel(local_model_dir, device="cpu", compute_type="int8")
        self._model_name = model_name
        self._device = "cpu"
        self._compute_type = "int8"

    def _run_transcribe(
        self,
        audio: np.ndarray,
        language: str | None,
        vad_filter: bool,
        on_progress: Callable[[float, float], None] | None,
        on_segment: Callable[[float, float, str], None] | None,
        cancel_event: threading.Event | None,
    ):
        segs_iter, info = self._model.transcribe(
            audio,
            language=language,
            vad_filter=vad_filter,
            beam_size=5,
            condition_on_previous_text=False,
        )
        duration = float(info.duration or 0.0)
        segs = []
        for seg in segs_iter:
            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelled("Cancelled by user.")
            segs.append(seg)
            text = seg.text.strip()
            if on_segment is not None and text:
                on_segment(float(seg.start), float(seg.end), text)
            if on_progress is not None and duration > 0:
                on_progress(min(float(seg.end), duration), duration)
        return segs, info

    def _transcribe_with_fallback(
        self,
        audio: np.ndarray,
        model_name: str,
        lang_arg: str | None,
        vad_filter: bool,
        on_stage: Callable[[str], None],
        on_progress: Callable[[float, float], None] | None,
        on_segment: Callable[[float, float, str], None] | None,
        on_log: Callable[[str], None],
        cancel_event: threading.Event | None,
    ):
        try:
            return self._run_transcribe(audio, lang_arg, vad_filter, on_progress, on_segment, cancel_event)
        except TranscriptionCancelled:
            raise
        except Exception as exc:
            if self._device == "cuda":
                on_log(f"CUDA runtime error ({exc}); retrying on CPU/int8...")
                self._load_model(model_name, force_cpu=True, on_stage=on_stage, on_log=on_log, cancel_event=cancel_event)
                on_stage("transcribing")
                return self._run_transcribe(audio, lang_arg, vad_filter, on_progress, on_segment, cancel_event)
            raise

    def transcribe_file(
        self,
        input_path: str | Path,
        model_name: str = "large-v3",
        language: str = "auto",
        output_format: str = "txt",
        include_timestamps: bool = True,
        existing_policy: str = "overwrite",
        output_dir: str | Path | None = None,
        force_cpu: bool = False,
        on_stage: Callable[[str], None] | None = None,
        on_download_progress: Callable[[int, int, float, float, str], None] | None = None,
        on_progress: Callable[[float, float], None] | None = None,
        on_segment: Callable[[float, float, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> TranscriptionResult:
        src = Path(input_path)
        if not src.is_file():
            raise FileNotFoundError(f"File not found: {src}")

        out_dir_path = Path(output_dir) if output_dir else None
        targets, should_skip = _resolve_output_targets(src, output_format, existing_policy, out_dir_path)
        if should_skip:
            return TranscriptionResult(
                input_path=src,
                output_paths=[p for _, p in targets],
                language="",
                language_probability=0.0,
                duration=0.0,
                segment_count=0,
                elapsed=0.0,
                device=self._device,
                compute_type=self._compute_type,
                skipped=True,
            )

        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg not found on PATH. Install ffmpeg and restart the app.")

        log = on_log or (lambda _msg: None)
        stage = on_stage or (lambda _s: None)
        t0 = time.time()

        self._load_model(
            model_name,
            force_cpu=force_cpu,
            on_stage=stage,
            on_download_progress=on_download_progress,
            on_log=log,
            cancel_event=cancel_event,
        )

        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled("Cancelled by user.")

        stage("decoding")
        log(f"Decoding audio (ffmpeg): {src.name}")
        audio = decode_audio_ffmpeg(src, cancel_event=cancel_event)

        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled("Cancelled by user.")

        stage("transcribing")
        lang_arg = None if not language or language == "auto" else language

        segs, info = self._transcribe_with_fallback(
            audio, model_name, lang_arg, True, stage, on_progress, on_segment, log, cancel_event
        )
        if not segs:
            log("VAD found no speech; retrying without VAD...")
            segs, info = self._transcribe_with_fallback(
                audio, model_name, lang_arg, False, stage, on_progress, on_segment, log, cancel_event
            )

        if on_progress is not None and info.duration:
            on_progress(float(info.duration), float(info.duration))

        written_paths: list[Path] = []
        clean_segs = [s for s in segs if s.text.strip()]

        if out_dir_path is not None:
            out_dir_path.mkdir(parents=True, exist_ok=True)

        for ext, out_path in targets:
            if ext == "txt":
                lines = [
                    f"# {src.name} | lang={info.language} ({info.language_probability:.2f}) | dur={info.duration:.1f}s",
                    "",
                ]
                for s in clean_segs:
                    text = s.text.strip()
                    if include_timestamps:
                        lines.append(f"[{s.start:7.1f}-{s.end:7.1f}] {text}")
                    else:
                        lines.append(text)
                out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            elif ext == "srt":
                srt_blocks = []
                for idx, s in enumerate(clean_segs, start=1):
                    srt_blocks.append(
                        f"{idx}\n{_format_srt_ts(s.start)} --> {_format_srt_ts(s.end)}\n{s.text.strip()}"
                    )
                out_path.write_text("\n\n".join(srt_blocks) + ("\n" if srt_blocks else ""), encoding="utf-8")
            written_paths.append(out_path)

        elapsed = time.time() - t0
        return TranscriptionResult(
            input_path=src,
            output_paths=written_paths,
            language=info.language,
            language_probability=float(info.language_probability),
            duration=float(info.duration),
            segment_count=len(clean_segs),
            elapsed=elapsed,
            device=self._device,
            compute_type=self._compute_type,
        )
