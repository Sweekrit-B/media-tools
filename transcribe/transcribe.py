#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["faster-whisper>=1.1", "av>=13,<14.3", "nvidia-cublas-cu12", "nvidia-cudnn-cu12>=9,<10"]
# ///
"""Transcribe audio or video locally with Whisper (faster-whisper). Writes .txt and .srt subtitles.

Usage:
  transcribe lecture.mp4                  -> lecture.txt, lecture.srt
  transcribe call.m4a --lang es -m small
The model downloads on first use: large-v3-turbo is about 1.6 GB, small about 0.5 GB.
"""
import argparse
import ctypes
import glob
import site
import sys
from pathlib import Path

MODELS = ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]


def load_cuda_libs():
    """Preload the pip-installed cuBLAS/cuDNN so CTranslate2 finds them without LD_LIBRARY_PATH."""
    for sp in site.getsitepackages():
        for pattern in ("nvidia/cublas/lib/libcublas*.so*", "nvidia/cudnn/lib/libcudnn*.so*"):
            for lib in sorted(glob.glob(f"{sp}/{pattern}")):
                try:
                    ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def stamp(seconds, sep=","):
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def open_model(name, device):
    from faster_whisper import WhisperModel

    if device in ("auto", "cuda"):
        try:
            load_cuda_libs()
            return WhisperModel(name or "large-v3-turbo", device="cuda", compute_type="float16"), "GPU"
        except Exception as e:
            if device == "cuda":
                raise SystemExit(f"error: GPU not usable: {e}")
    return WhisperModel(name or "small", device="cpu", compute_type="int8"), "CPU"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="transcribe", description="Transcribe audio or video to text and subtitles.")
    ap.add_argument("inputs", nargs="+", type=Path, help="audio or video files")
    ap.add_argument("-m", "--model", choices=MODELS, help="default: large-v3-turbo on GPU, small on CPU")
    ap.add_argument("--lang", help="language code like en or es (default: detect)")
    ap.add_argument("--device", choices=["auto", "cuda", "cpu"], default="auto")
    ap.add_argument("-o", "--output", type=Path, help="output folder (default: next to input)")
    ap.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
    a = ap.parse_args(argv)

    n, failed = len(a.inputs), 0
    print(f"[0/{n}] loading model", flush=True)
    model, where = open_model(a.model, a.device)
    print(f"model ready on {where}", flush=True)
    # shortcut: one file at a time; the model already uses the whole GPU (or every CPU core) per file.
    for k, src in enumerate(a.inputs, 1):
        base = (a.output or src.parent) / src.stem
        # Append, not with_suffix: "week1.part1" must not become "week1.txt".
        txt, srt = base.parent / f"{base.name}.txt", base.parent / f"{base.name}.srt"
        try:
            if not src.is_file():
                raise RuntimeError("not found")
            if (txt.exists() or srt.exists()) and not a.overwrite:
                raise RuntimeError(f"{txt.name} or {srt.name} exists (use -y to replace)")
            segments, info = model.transcribe(str(src), language=a.lang, vad_filter=True)
            lines, cues, last = [], [], -5
            for i, seg in enumerate(segments, 1):  # a generator: decoding happens as we iterate
                text = seg.text.strip()
                if text:
                    lines.append(text)
                    cues.append(f"{len(cues) + 1}\n{stamp(seg.start)} --> {stamp(seg.end)}\n{text}\n")
                pct = int(seg.end / info.duration * 100) if info.duration else 0
                if pct >= last + 5:
                    print(f"{min(pct, 99)}% {src.name}", flush=True)
                    last = pct
            base.parent.mkdir(parents=True, exist_ok=True)
            txt.write_text("\n".join(lines) + "\n")
            srt.write_text("\n".join(cues))
            words = sum(len(t.split()) for t in lines)
            lang = f"{info.language} ({info.language_probability:.0%})" if not a.lang else a.lang
            print(f"[{k}/{n}] {src} -> {txt.name}, {srt.name} ({words} words, {info.duration / 60:.1f} min, {lang})",
                  flush=True)
        except Exception as e:
            print(f"[{k}/{n}] FAIL {src}: {e}", file=sys.stderr, flush=True)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
