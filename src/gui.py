from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import webview
from webview.dom import DOMEventHandler

from src.catalog import (
    DEFAULT_FAVORITE_LANGUAGES,
    MODEL_INFO,
    MODELS,
    SORTED_LANGUAGE_CODES,
    WHISPER_LANGUAGES,
)
from src.engine import (
    EXISTING_POLICIES,
    MEDIA_EXTENSIONS,
    OUTPUT_FORMATS,
    TranscriptionCancelled,
    TranscriptionEngine,
    collect_media_files,
)
from src.i18n import MILESTONES, STRINGS
from src.updater import (
    APP_VERSION,
    check_for_updates as fetch_update_status,
    sanitize_release_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DIR = Path(__file__).resolve().parent / "ui"
ICON_PATH = REPO_ROOT / "assets" / "whisper-easy.ico"
CONFIG_PATH = REPO_ROOT / "config.json"


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WhisperEasy.Desktop.App")
    except Exception:
        pass


def _load_config() -> dict:
    defaults = {
        "ui_lang": "en",
        "model": "large-v3",
        "language": "auto",
        "favorite_languages": list(DEFAULT_FAVORITE_LANGUAGES),
        "output_format": "txt",
        "include_timestamps": True,
        "existing_policy": "overwrite",
        "auto_unload": False,
        "output_dir": "",
        "live_preview": False,
        "last_dir": "",
    }
    if not CONFIG_PATH.is_file():
        return defaults
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k in defaults:
                if k in data:
                    defaults[k] = data[k]
    except Exception:
        pass

    if defaults["ui_lang"] not in ("en", "tr"):
        defaults["ui_lang"] = "en"
    if defaults["model"] not in MODELS:
        defaults["model"] = "large-v3"
    if defaults["language"] != "auto" and defaults["language"] not in WHISPER_LANGUAGES:
        defaults["language"] = "auto"
    if not isinstance(defaults["favorite_languages"], list):
        defaults["favorite_languages"] = list(DEFAULT_FAVORITE_LANGUAGES)
    else:
        defaults["favorite_languages"] = [
            c for c in defaults["favorite_languages"] if c in WHISPER_LANGUAGES
        ]
    if defaults["output_format"] not in OUTPUT_FORMATS:
        defaults["output_format"] = "txt"
    if defaults["existing_policy"] not in EXISTING_POLICIES:
        defaults["existing_policy"] = "overwrite"
    defaults["include_timestamps"] = bool(defaults["include_timestamps"])
    defaults["auto_unload"] = bool(defaults["auto_unload"])
    defaults["live_preview"] = bool(defaults["live_preview"])
    if not isinstance(defaults["output_dir"], str):
        defaults["output_dir"] = ""
    return defaults


def _save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception:
        pass


if sys.platform == "win32":
    class _FLASHWINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("hwnd", wintypes.HWND),
            ("dwFlags", wintypes.DWORD),
            ("uCount", wintypes.UINT),
            ("dwTimeout", wintypes.DWORD),
        ]


class WhisperBridge:
    """JS <-> Python API exposed to the WebView2 UI."""

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._cfg = _load_config()
        self._engine = TranscriptionEngine()
        self._files: list[Path] = []
        self._statuses: list[str] = []
        self._cancel_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._is_running = False
        self._closing = False
        self._last_output_dir: Path | None = None
        self._lock = threading.Lock()

    def _attach_window(self, window: webview.Window) -> None:
        self._window = window

    def _flash_taskbar(self) -> None:
        if sys.platform != "win32" or self._window is None:
            return
        try:
            user32 = ctypes.windll.user32
            hwnd = 0
            native = getattr(self._window, "native", None)
            if native is not None and getattr(native, "Handle", None) is not None:
                try:
                    hwnd = int(native.Handle.ToInt64())
                except Exception:
                    hwnd = 0
            if not hwnd:
                user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
                user32.FindWindowW.restype = wintypes.HWND
                hwnd = int(user32.FindWindowW(None, self._window.title) or 0)
            if not hwnd:
                return

            info = _FLASHWINFO(
                cbSize=ctypes.sizeof(_FLASHWINFO),
                hwnd=wintypes.HWND(hwnd),
                dwFlags=0x00000002 | 0x0000000C,
                uCount=0,
                dwTimeout=0,
            )
            user32.FlashWindowEx.argtypes = (ctypes.POINTER(_FLASHWINFO),)
            user32.FlashWindowEx.restype = wintypes.BOOL
            user32.FlashWindowEx(ctypes.byref(info))
        except Exception:
            pass

    def _emit(self, event_type: str, **data) -> None:
        if self._window is None or self._closing:
            return
        payload = json.dumps({"type": event_type, **data}, ensure_ascii=False)
        try:
            self._window.evaluate_js(f"window.__onBackendEvent && window.__onBackendEvent({payload});")
        except Exception:
            pass

    def _serialize_queue(self) -> list[dict]:
        return [
            {
                "index": i,
                "name": p.name,
                "folder": str(p.parent),
                "path": str(p),
                "status": self._statuses[i],
            }
            for i, p in enumerate(self._files)
        ]

    def _vram_state(self) -> dict:
        return {
            "loaded": self._engine.is_loaded,
            "model": self._engine.loaded_model_name or "",
            "device": self._engine.device.upper() if self._engine.device else "",
            "compute": self._engine.compute_type or "",
        }

    # ── JS-callable methods ──

    def get_init_state(self) -> dict:
        return {
            "version": APP_VERSION,
            "config": self._cfg,
            "models": list(MODELS),
            "model_info": MODEL_INFO,
            "language_codes": list(SORTED_LANGUAGE_CODES),
            "languages": WHISPER_LANGUAGES,
            "strings": STRINGS,
            "milestones": MILESTONES,
            "vram": self._vram_state(),
            "queue": self._serialize_queue(),
            "running": self._is_running,
            "has_output": self._effective_open_dir() is not None,
        }

    def check_for_updates(self) -> dict:
        return fetch_update_status(APP_VERSION)

    def open_release_url(self, url: str) -> bool:
        safe_url = sanitize_release_url(url)
        if not safe_url:
            return False
        return bool(webbrowser.open(safe_url))

    def _effective_open_dir(self) -> Path | None:
        custom = self._cfg.get("output_dir") or ""
        if custom and os.path.isdir(custom):
            return Path(custom)
        if self._last_output_dir and self._last_output_dir.exists():
            return self._last_output_dir
        return None

    def update_config(self, patch: dict) -> dict:
        with self._lock:
            if isinstance(patch, dict):
                for key in (
                    "ui_lang",
                    "model",
                    "language",
                    "favorite_languages",
                    "output_format",
                    "include_timestamps",
                    "existing_policy",
                    "auto_unload",
                    "output_dir",
                    "live_preview",
                ):
                    if key in patch:
                        self._cfg[key] = patch[key]
                _save_config(self._cfg)
            return dict(self._cfg)

    def add_paths(self, raw_paths: list[str]) -> dict:
        with self._lock:
            if self._is_running:
                return {"added": 0, "busy": True, "queue": self._serialize_queue()}
            found = collect_media_files(raw_paths)
            existing = set(self._files)
            added = 0
            for p in found:
                if p not in existing:
                    self._files.append(p)
                    self._statuses.append("pending")
                    existing.add(p)
                    added += 1
            if added:
                self._cfg["last_dir"] = str(found[0].parent)
                _save_config(self._cfg)
            return {"added": added, "busy": False, "queue": self._serialize_queue()}

    def pick_files(self) -> dict:
        if self._is_running or self._window is None:
            return {"added": 0, "busy": self._is_running, "queue": self._serialize_queue()}
        exts = ";".join(f"*{e}" for e in sorted(MEDIA_EXTENSIONS))
        initial = self._cfg.get("last_dir") or str(Path.home())
        if not os.path.isdir(initial):
            initial = str(Path.home())
        selected = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=initial,
            allow_multiple=True,
            file_types=(f"Audio and Video ({exts})", "All files (*.*)"),
        )
        if not selected:
            return {"added": 0, "busy": False, "queue": self._serialize_queue()}
        return self.add_paths(list(selected))

    def pick_folder(self) -> dict:
        if self._is_running or self._window is None:
            return {"added": 0, "busy": self._is_running, "queue": self._serialize_queue()}
        initial = self._cfg.get("last_dir") or str(Path.home())
        if not os.path.isdir(initial):
            initial = str(Path.home())
        selected = self._window.create_file_dialog(
            webview.FileDialog.FOLDER,
            directory=initial,
        )
        if not selected:
            return {"added": 0, "busy": False, "queue": self._serialize_queue()}
        return self.add_paths(list(selected))

    def remove_file(self, index: int) -> dict:
        with self._lock:
            if self._is_running:
                return {"queue": self._serialize_queue()}
            if 0 <= index < len(self._files):
                del self._files[index]
                del self._statuses[index]
            return {"queue": self._serialize_queue()}

    def clear_queue(self) -> dict:
        with self._lock:
            if self._is_running:
                return {"queue": self._serialize_queue()}
            self._files.clear()
            self._statuses.clear()
            return {"queue": self._serialize_queue()}

    def unload_vram(self) -> dict:
        with self._lock:
            if self._is_running:
                return {"unloaded": False, "vram": self._vram_state()}
            unloaded = self._engine.unload_model()
            return {"unloaded": unloaded, "vram": self._vram_state()}

    def pick_output_dir(self) -> dict:
        with self._lock:
            if self._is_running or self._window is None:
                return {"output_dir": self._cfg.get("output_dir", "")}
            initial = self._cfg.get("output_dir") or self._cfg.get("last_dir") or str(Path.home())
        if not os.path.isdir(initial):
            initial = str(Path.home())
        selected = self._window.create_file_dialog(
            webview.FileDialog.FOLDER,
            directory=initial,
        )
        with self._lock:
            if selected and not self._is_running:
                folder = str(selected[0])
                self._cfg["output_dir"] = folder
                _save_config(self._cfg)
            return {"output_dir": self._cfg.get("output_dir", ""), "has_output": self._effective_open_dir() is not None}

    def clear_output_dir(self) -> dict:
        with self._lock:
            if self._is_running:
                return {"output_dir": self._cfg.get("output_dir", "")}
            self._cfg["output_dir"] = ""
            _save_config(self._cfg)
            return {"output_dir": "", "has_output": self._effective_open_dir() is not None}

    def open_output_folder(self) -> bool:
        target = self._effective_open_dir()
        if not target:
            return False
        if sys.platform == "win32":
            os.startfile(str(target))
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True

    def start_batch(self) -> dict:
        with self._lock:
            if self._is_running:
                return {"started": False, "reason": "running"}
            if not self._files:
                return {"started": False, "reason": "empty"}
            self._is_running = True
            self._cancel_event.clear()
            for i in range(len(self._statuses)):
                self._statuses[i] = "pending"

        queue_copy = list(self._files)
        opts = {
            "model_name": self._cfg["model"],
            "language": self._cfg["language"],
            "output_format": self._cfg["output_format"],
            "include_timestamps": self._cfg["include_timestamps"],
            "existing_policy": self._cfg["existing_policy"],
            "auto_unload": self._cfg["auto_unload"],
            "output_dir": self._cfg.get("output_dir", ""),
            "live_preview": self._cfg.get("live_preview", False),
        }
        self._emit("queue_updated", queue=self._serialize_queue())
        t = threading.Thread(target=self._worker, args=(queue_copy, opts), daemon=True)
        with self._lock:
            self._worker_thread = t
        t.start()
        return {"started": True}

    def stop_batch(self) -> bool:
        if not self._is_running:
            return False
        self._cancel_event.set()
        return True

    def _worker(self, files: list[Path], opts: dict) -> None:
        done_c = 0
        skip_c = 0
        fail_c = 0
        cancelled = False

        for idx, path in enumerate(files):
            if self._cancel_event.is_set():
                cancelled = True
                break

            self._statuses[idx] = "running"
            self._emit(
                "file_start",
                index=idx,
                total=len(files),
                name=path.name,
                queue=self._serialize_queue(),
            )

            def on_stage(stage: str) -> None:
                self._emit("stage", stage=stage, vram=self._vram_state())

            def on_download_progress(done_b: int, total_b: int, speed: float, eta: float, desc: str) -> None:
                self._emit(
                    "download",
                    done=done_b,
                    total=total_b,
                    speed=speed,
                    eta=eta,
                    desc=desc,
                )

            seg_counter = [0]
            last_prog_emit = [0.0]

            def on_progress(pos: float, dur: float) -> None:
                now = time.monotonic()
                if now - last_prog_emit[0] >= 0.12 or (dur > 0 and pos >= dur):
                    last_prog_emit[0] = now
                    self._emit("progress", pos=pos, dur=dur, segs=seg_counter[0])

            def on_segment(start: float, end: float, text: str) -> None:
                seg_counter[0] += 1
                if opts["live_preview"]:
                    self._emit("segment", start=start, end=end, text=text)

            def on_log(msg: str) -> None:
                low = msg.lower()
                tag = "warn" if ("fallback" in low or "vad" in low or "failed" in low) else "info"
                if "downloading" in low:
                    tag = "download"
                self._emit("log", text=msg, tag=tag)

            try:
                res = self._engine.transcribe_file(
                    path,
                    model_name=opts["model_name"],
                    language=opts["language"],
                    output_format=opts["output_format"],
                    include_timestamps=opts["include_timestamps"],
                    existing_policy=opts["existing_policy"],
                    output_dir=opts["output_dir"] or None,
                    on_stage=on_stage,
                    on_download_progress=on_download_progress,
                    on_progress=on_progress,
                    on_segment=on_segment,
                    on_log=on_log,
                    cancel_event=self._cancel_event,
                )
                if res.skipped:
                    skip_c += 1
                    self._statuses[idx] = "skipped"
                    self._emit(
                        "file_skipped",
                        index=idx,
                        name=path.name,
                        queue=self._serialize_queue(),
                    )
                else:
                    done_c += 1
                    self._statuses[idx] = "done"
                    self._last_output_dir = res.output_paths[0].parent
                    self._emit(
                        "file_done",
                        index=idx,
                        out_names=", ".join(p.name for p in res.output_paths),
                        device=res.device,
                        compute=res.compute_type,
                        lang=res.language,
                        prob=res.language_probability,
                        segs=res.segment_count,
                        sec=res.elapsed,
                        vram=self._vram_state(),
                        queue=self._serialize_queue(),
                    )
            except TranscriptionCancelled:
                cancelled = True
                self._statuses[idx] = "cancelled"
                self._emit(
                    "file_cancelled",
                    index=idx,
                    name=path.name,
                    queue=self._serialize_queue(),
                )
                break
            except Exception as exc:
                fail_c += 1
                self._statuses[idx] = "error"
                self._emit(
                    "file_error",
                    index=idx,
                    name=path.name,
                    err=str(exc),
                    queue=self._serialize_queue(),
                )

        unloaded = False
        if opts["auto_unload"] and self._engine.unload_model():
            unloaded = True

        with self._lock:
            self._is_running = False
            self._worker_thread = None

        self._emit(
            "batch_done",
            done=done_c,
            skipped=skip_c,
            fail=fail_c,
            cancelled=cancelled,
            unloaded=unloaded,
            vram=self._vram_state(),
        )
        if not cancelled and not self._closing:
            self._flash_taskbar()


def _bind_drag_and_drop(window: webview.Window, bridge: WhisperBridge) -> None:
    def on_dragover(_e) -> None:
        pass

    def on_drop(e) -> None:
        files = e.get("dataTransfer", {}).get("files") or []
        paths = [f["pywebviewFullPath"] for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if not paths:
            return
        res = bridge.add_paths(paths)
        bridge._emit("drop_result", added=res["added"], busy=res["busy"], queue=res["queue"])

    try:
        window.dom.document.events.dragover += DOMEventHandler(on_dragover, True, False)
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, False)
    except Exception:
        pass


def _show_fatal_error(message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, "Whisper Easy - Startup Error", 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


def main() -> int:
    try:
        _set_windows_app_id()
        bridge = WhisperBridge()
        index_path = str(UI_DIR / "index.html")

        window = webview.create_window(
            title="Whisper Easy",
            url=index_path,
            js_api=bridge,
            width=980,
            height=780,
            min_size=(820, 650),
            background_color="#090b10",
            text_select=True,
        )
        bridge._attach_window(window)

        dnd_bound = [False]

        def _on_loaded() -> None:
            if not dnd_bound[0]:
                dnd_bound[0] = True
                _bind_drag_and_drop(window, bridge)

        def _on_closing() -> None:
            bridge._closing = True
            bridge._cancel_event.set()
            with bridge._lock:
                worker = bridge._worker_thread
            if worker is not None and worker.is_alive():
                worker.join(timeout=2.0)

        window.events.loaded += _on_loaded
        window.events.closing += _on_closing

        icon_arg = str(ICON_PATH) if ICON_PATH.is_file() else None
        webview.start(icon=icon_arg, http_server=True, debug=False)
        return 0
    except Exception as exc:
        _show_fatal_error(
            f"Whisper Easy failed to start:\n\n{exc}\n\n"
            "Make sure Microsoft Edge WebView2 Runtime is installed and run setup.ps1."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
