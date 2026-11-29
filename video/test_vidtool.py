#!/usr/bin/env python3
"""Checks for vidtool.py using short generated test videos. Run: video/test_vidtool.py"""
import subprocess
import tempfile
from pathlib import Path

import vidtool as vt

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    clip = d / "clip.mp4"
    # 6 s of 1280x720 noise + a tone: noise is hard to compress, so the size limit really matters.
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "nullsrc=s=1280x720:d=6,geq=random(1)*255:128:128",
                    "-f", "lavfi", "-i", "sine=f=440:d=6", "-c:v", "libx264", "-qp", "10", "-c:a", "aac",
                    "-shortest", str(clip)], check=True)
    assert clip.stat().st_size > 2e6

    # Shrink to 0.5 MB: must land under the limit and keep audio.
    assert vt.main(["shrink", str(clip), "--target-mb", "0.5"]) == 0
    out = d / "clip_0.5MB.mp4"
    assert out.stat().st_size <= 0.5e6, out.stat().st_size
    duration, audio, _ = vt.probe(out)
    assert audio and 5 <= duration <= 6.5

    # A part of the clip, as a GIF.
    assert vt.main(["gif", str(clip), "--start", "1", "--duration", "2", "--width", "160", "--fps", "8"]) == 0
    g = d / "clip.gif"
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames,width",
                        "-of", "csv=p=0", str(g)], capture_output=True, text=True)
    width, frames = (int(x) for x in r.stdout.strip().split(","))
    assert width == 160 and 14 <= frames <= 18, (width, frames)

    # A video already under the limit is not re-encoded (CBR would pad it up to the limit).
    small = d / "small.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=8", "-c:v", "libx264",
                    "-crf", "32", str(small)], check=True)
    assert vt.main(["shrink", str(small)]) == 0 and not (d / "small_10MB.mp4").exists()
    # A clip of it is capped at the source bitrate, so it cannot come out bigger than the source.
    assert vt.main(["shrink", str(small), "--duration", "4"]) == 0
    assert (d / "small_10MB.mp4").stat().st_size <= small.stat().st_size

    # Interrupted encode: Ctrl-C leaves neither the output nor a .part file.
    import signal, sys, time
    p = subprocess.Popen([sys.executable, vt.__file__, "shrink", str(clip), "--target-mb", "1", "-o", str(d / "int")])
    time.sleep(1.5)
    p.send_signal(signal.SIGINT)
    p.wait()
    assert not list((d / "int").glob("*")) if (d / "int").exists() else True

    # A very tight target still fits by stepping the resolution down on retries.
    assert vt.main(["shrink", str(clip), "--target-mb", "0.1", "-o", str(d / "x")]) == 0
    assert (d / "x" / "clip_0.1MB.mp4").stat().st_size <= 0.1e6

    # Impossible target, past-the-end start, non-video input, existing output: each fails cleanly.
    long = d / "long.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=64x64:d=60", "-f", "lavfi",
                    "-i", "sine=d=60", "-shortest", str(long)], check=True)
    assert vt.main(["shrink", str(long), "--target-mb", "0.1"]) == 1  # 60 s cannot fit in 0.1 MB with audio
    assert vt.main(["gif", str(clip), "--start", "60", "-o", str(d / "y")]) == 1
    (d / "notes.txt").write_text("not a video")
    assert vt.main(["shrink", str(d / "notes.txt")]) == 1
    assert vt.main(["gif", str(clip), "--duration", "1"]) == 1  # clip.gif already exists

print("all vidtool tests passed")
