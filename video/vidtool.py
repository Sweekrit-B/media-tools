#!/usr/bin/env python3
"""Shrink videos to a file-size limit, or turn clips into GIFs. Uses ffmpeg (NVENC when available).

Usage:
  vidtool shrink clip.mp4                     -> clip_10MB.mp4 (fits Discord's free limit)
  vidtool shrink talk.mkv --target-mb 25 --start 60 --duration 90
  vidtool gif clip.mp4 --start 3 --duration 4  -> clip.gif
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".gif", ".wmv", ".flv", ".3gp"}


def probe(src):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,bit_rate:stream=codec_type",
                        "-of", "json", str(src)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"not a readable video ({r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'ffprobe failed'})")
    info = json.loads(r.stdout)
    kinds = {s.get("codec_type") for s in info.get("streams", [])}
    if "video" not in kinds:
        raise RuntimeError("no video stream")
    fmt = info.get("format", {})
    return float(fmt.get("duration") or 0), "audio" in kinds, int(fmt.get("bit_rate") or 0) / 1000


def clip_args(a, duration):
    """-ss/-t for the requested part, and how long that part is."""
    start = max(0.0, a.start or 0.0)
    if duration and start >= duration:
        raise RuntimeError(f"--start {start:g}s is past the end ({duration:.1f}s)")
    length = min(a.duration or duration - start, duration - start) if duration else (a.duration or 0)
    args = (["-ss", f"{start:g}"] if start else []) + (["-t", f"{a.duration:g}"] if a.duration else [])
    return args, length


def ffmpeg(args, length, name):
    """Run ffmpeg, printing '<pct>% <name>' as it goes so callers can show progress."""
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "pipe:1", "-y", *args],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    last = -5
    for line in p.stdout:
        if line.startswith("out_time_us=") and length:
            try:
                pct = min(99, int(int(line.split("=")[1]) / 1e6 / length * 100))
            except ValueError:
                continue
            if pct >= last + 5:
                print(f"{pct}% {name}", flush=True)
                last = pct
    err = p.stderr.read().strip()
    if p.wait() != 0:
        raise RuntimeError(err.splitlines()[-1] if err else "ffmpeg failed")


def has_nvenc():
    r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    if "h264_nvenc" not in r.stdout:
        return False
    # Listed is not the same as usable (no NVIDIA GPU / driver): try one tiny frame.
    t = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.1",
                        "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    return t.returncode == 0


def shrink(src, dst, a, nvenc):
    duration, audio, src_kbps = probe(src)
    cut, length = clip_args(a, duration)
    if not length:
        raise RuntimeError("cannot tell how long this video is")
    if not cut and src.stat().st_size <= a.target_mb * 1e6:
        return f"already {src.stat().st_size / 1e6:.1f} MB, under the limit; no file written"
    budget_kbit = a.target_mb * 8000 * 0.96  # MB = 1,000,000 bytes; 4% for container overhead
    # Never above the source's own bitrate: CBR pads to the rate it is given, so a small clip would grow.
    total_kbps = min(budget_kbit / length, src_kbps or budget_kbit / length)
    audio_k = (96 if total_kbps > 600 else 48) if audio else 0
    video_k = total_kbps - audio_k
    if video_k < 80:
        raise RuntimeError(f"{length:.0f}s cannot fit in {a.target_mb:g} MB; use a bigger --target-mb or a shorter --duration")
    # Fewer pixels look better than a starved bitrate.
    ladder = [None, 1080, 720, 480, 360]
    step = 3 if video_k < 700 else 2 if video_k < 1800 else 1 if video_k < 5000 else 0
    # Each retry lowers both the bitrate and the resolution: very busy footage can need more bits
    # than the target even at the encoder's lowest quality, and fewer pixels is what fixes that.
    for attempt, factor in enumerate((1.0, 0.85, 0.7)):
        k, height = int(video_k * factor), ladder[min(step + attempt, len(ladder) - 1)]
        # NVENC's VBR can overshoot far past the target on busy footage; CBR keeps the size predictable.
        enc = (["-c:v", "h264_nvenc", "-preset", "p6", "-rc", "cbr", "-b:v", f"{k}k", "-maxrate", f"{k}k",
                "-bufsize", f"{k}k"] if nvenc else
               ["-c:v", "libx264", "-preset", "medium", "-b:v", f"{k}k", "-maxrate", f"{k}k", "-bufsize", f"{k}k"])
        vf = ["-vf", f"scale=-2:'min(ih,{height})'"] if height else []
        aud = ["-c:a", "aac", "-b:a", f"{audio_k}k"] if audio else ["-an"]
        ffmpeg([*cut, "-i", str(src), *vf, *enc, "-pix_fmt", "yuv420p", *aud, "-movflags", "+faststart", str(dst)],
               length, src.name)
        size_mb = dst.stat().st_size / 1e6
        if size_mb <= a.target_mb:
            return f"{size_mb:.1f} MB, {length:.0f}s" + (f", {height}p" if height else "") + (f" (attempt {attempt + 1})" if attempt else "")
    dst.unlink()
    raise RuntimeError(f"still {size_mb:.2f} MB after 3 tries; try a bigger --target-mb or a shorter --duration")


def gif(src, dst, a, _nvenc):
    duration, _, _ = probe(src)
    cut, length = clip_args(a, duration)
    if length > 30:
        raise RuntimeError(f"{length:.0f}s is long for a GIF (files get huge); pick up to 30s with --start/--duration")
    # One pass: build a palette from this clip, then dither with it, for far better colours than the default.
    graph = (f"fps={a.fps},scale={a.width}:-2:flags=lanczos,split[a][b];"
             f"[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a")
    ffmpeg([*cut, "-i", str(src), "-filter_complex", graph, "-loop", "0", str(dst)], length, src.name)
    return f"{dst.stat().st_size / 1e6:.1f} MB, {length:.1f}s at {a.fps} fps"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vidtool", description="Shrink videos or make GIFs.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")
    for name, help in [("shrink", "re-encode to fit a file-size limit"), ("gif", "turn a clip into an animated GIF")]:
        p = sub.add_parser(name, help=help, description=help)
        p.add_argument("inputs", nargs="+", type=Path)
        p.add_argument("--start", type=float, help="start at this many seconds")
        p.add_argument("--duration", type=float, help="keep this many seconds")
        p.add_argument("-o", "--output", type=Path, help="output folder (default: next to input)")
        p.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
        if name == "shrink":
            p.add_argument("--target-mb", type=float, default=10, help="size limit in MB (default 10, Discord's free limit)")
        else:
            p.add_argument("--width", type=int, default=480, help="width in pixels (default 480)")
            p.add_argument("--fps", type=int, default=12, help="frames per second (default 12)")
    a = ap.parse_args(argv)
    if a.cmd == "shrink" and not 0.1 <= a.target_mb <= 100000:
        ap.error("--target-mb must be between 0.1 and 100000")
    if a.cmd == "gif" and not (16 <= a.width <= 1920 and 1 <= a.fps <= 50):
        ap.error("--width must be 16-1920 and --fps 1-50")

    fn = shrink if a.cmd == "shrink" else gif
    nvenc = has_nvenc() if a.cmd == "shrink" else False
    n, failed = len(a.inputs), 0
    print(f"[0/{n}] starting" + (" (NVENC)" if nvenc else ""), flush=True)
    # shortcut: one video at a time; the encoder and disk are the bottleneck, and per-file % stays readable.
    for k, src in enumerate(a.inputs, 1):
        suffix = f"_{a.target_mb:g}MB.mp4" if a.cmd == "shrink" else ".gif"
        dst = (a.output or src.parent) / f"{src.stem}{suffix}"
        try:
            if not src.is_file():
                raise RuntimeError("not found")
            if dst.resolve() == src.resolve():
                raise RuntimeError("output would replace the input")
            if dst.exists() and not a.overwrite:
                raise RuntimeError(f"{dst} exists (use -y to replace)")
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Encode to a .part file; only a finished, checked result gets the real name.
            part = dst.with_name(f"{dst.stem}.part{dst.suffix}")
            try:
                note = fn(src, part, a, nvenc)
                if part.exists():
                    part.replace(dst)
                    print(f"[{k}/{n}] {src} -> {dst} ({note})", flush=True)
                else:
                    print(f"[{k}/{n}] {src}: {note}", flush=True)
            finally:
                part.unlink(missing_ok=True)  # also on Ctrl-C, so no cut-off video is left behind
        except Exception as e:
            print(f"[{k}/{n}] FAIL {src}: {e}", file=sys.stderr, flush=True)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
