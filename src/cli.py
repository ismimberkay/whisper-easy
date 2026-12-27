from __future__ import annotations

import argparse
import sys

from src.engine import (
    EXISTING_POLICIES,
    LANGUAGES,
    MODELS,
    OUTPUT_FORMATS,
    TranscriptionCancelled,
    TranscriptionEngine,
    collect_media_files,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Transcribe audio/video files with faster-whisper + ffmpeg.")
    parser.add_argument("paths", nargs="+", help="Audio/video files or folders to transcribe.")
    parser.add_argument("-m", "--model", choices=MODELS, default="large-v3", help="Whisper model (default: large-v3).")
    parser.add_argument("-l", "--language", choices=LANGUAGES, default="auto", metavar="LANG", help="Spoken language ISO code or 'auto' (default: auto).")
    parser.add_argument("-f", "--format", choices=OUTPUT_FORMATS, default="txt", help="Output format (default: txt).")
    parser.add_argument("--no-timestamps", action="store_true", help="Omit timestamps in TXT output.")
    parser.add_argument(
        "--existing",
        choices=EXISTING_POLICIES,
        default="overwrite",
        help="Behavior when output file exists (default: overwrite).",
    )
    parser.add_argument("-o", "--output-dir", default=None, help="Custom output folder (default: same as input).")
    parser.add_argument("--cpu", action="store_true", help="Force CPU/int8 execution.")
    args = parser.parse_args(argv)

    files = collect_media_files(args.paths)
    if not files:
        print("No supported audio/video files found.", file=sys.stderr)
        return 1

    engine = TranscriptionEngine()
    failed = 0
    try:
        for idx, path in enumerate(files, start=1):
            print(f"[{idx}/{len(files)}] {path.name}", flush=True)
            last_pct = [-1]

            def on_progress(pos: float, dur: float) -> None:
                if dur <= 0:
                    return
                pct = int((pos / dur) * 100)
                if pct >= last_pct[0] + 10 or pct >= 100:
                    last_pct[0] = pct
                    print(f"  Progress: {pct}%", flush=True)

            try:
                res = engine.transcribe_file(
                    path,
                    model_name=args.model,
                    language=args.language,
                    output_format=args.format,
                    include_timestamps=not args.no_timestamps,
                    existing_policy=args.existing,
                    output_dir=args.output_dir,
                    force_cpu=args.cpu,
                    on_progress=on_progress,
                    on_log=lambda msg: print(f"  {msg}", flush=True),
                )
                if res.skipped:
                    print(f"  SKIPPED (already exists): {path.name}", flush=True)
                else:
                    names = ", ".join(p.name for p in res.output_paths)
                    print(
                        f"  DONE {names} | {res.device}/{res.compute_type} | "
                        f"lang={res.language} ({res.language_probability:.2f}) | "
                        f"segments={res.segment_count} | {res.elapsed:.1f}s",
                        flush=True,
                    )
            except TranscriptionCancelled:
                print(f"  CANCELLED: {path.name}", flush=True)
                return 130
            except Exception as exc:
                failed += 1
                print(f"  ERROR {path.name}: {exc}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("\nInterrupted by user.", file=sys.stderr)
        return 130

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
