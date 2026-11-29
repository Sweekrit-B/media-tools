#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["faster-whisper>=1.1", "av>=13,<14.3", "nvidia-cublas-cu12", "nvidia-cudnn-cu12>=9,<10"]
# ///
"""Checks for transcribe.py (uses the tiny model, about 75 MB). Run: transcribe/test_transcribe.py

No speech generator is available offline, so this checks the pipeline (decoding a video, writing
.txt/.srt, overwrite guard, timestamps), not recognition accuracy.
"""
import subprocess
import tempfile
from pathlib import Path

import transcribe as tr

assert tr.stamp(0) == "00:00:00,000"
assert tr.stamp(3723.4567) == "01:02:03,457"
assert tr.stamp(59.9996) == "00:01:00,000"  # rounding carries into the next unit

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    clip = d / "talk.mp4"  # video container with an audio track, like a lecture recording
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=320x240:d=4",
                    "-f", "lavfi", "-i", "sine=f=300:d=4", "-shortest", str(clip)], check=True)
    assert tr.main([str(clip), "-m", "tiny"]) == 0
    assert (d / "talk.txt").exists() and (d / "talk.srt").exists()
    assert tr.main([str(clip), "-m", "tiny"]) == 1  # outputs exist, no -y
    assert tr.main([str(d / "missing.wav"), "-m", "tiny"]) == 1

    # Dotted names keep their full stem: two parts must not share one transcript.
    for part in ("week1.part1", "week1.part2"):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=2", str(d / f"{part}.wav")], check=True)
    assert tr.main([str(d / "week1.part1.wav"), str(d / "week1.part2.wav"), "-m", "tiny"]) == 0
    assert (d / "week1.part1.txt").exists() and (d / "week1.part2.srt").exists() and not (d / "week1.txt").exists()

print("all transcribe tests passed")
