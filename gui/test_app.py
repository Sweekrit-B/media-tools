#!/usr/bin/env python3
"""Checks for the GUI server's trust boundary. Run: gui/test_app.py"""
import http.client
import shutil
import threading
from http.server import ThreadingHTTPServer

import app


def rejected(**kw):
    try:
        app.build_commands(**kw)
    except ValueError:
        return True
    return False


files = ["/tmp/a.pdf", "/tmp/b.pdf"]
# Anything outside the whitelist is refused, not passed to a command.
assert rejected(tool="evil", action=None, files=files, o={})
assert rejected(tool="pdf", action="shell", files=files, o={})
assert rejected(tool="pdf", action="pages", files=files, o={"pages": "1; rm -rf ~"})
assert rejected(tool="pdf", action="pages", files=files, o={"pages": ""})
assert rejected(tool="pdf", action="ocr", files=files, o={"lang": "eng --sidecar /etc/x"})
# Numbers are clamped and choices fall back to defaults.
up = app.build_commands("upscale", None, ["/tmp/x.png"], {"scale": "99", "model": "evil", "format": "exe"})[0]
assert up[up.index("-s") + 1] == "4" and up[up.index("-m") + 1] == "photo" and "-f" not in up
cv = app.build_commands("convert", None, ["/tmp/x.png"], {"format": "sh", "quality": "-5"})[0]
assert cv[cv.index("-f") + 1] == "jpg" and cv[cv.index("-q") + 1] == "1"
# Single-input PDF actions run once per file.
rot = app.build_commands("pdf", "rotate", files, {"degrees": "-90", "pages": "2-3"})
assert len(rot) == 2 and rot[0][-4:] == ["/tmp/a.pdf", "-90", "-p", "2-3"]

# New tools: values are checked, odd text cannot become an option.
assert rejected(tool="fit", action=None, files=files, o={"size": "1080x2400; rm"})
assert rejected(tool="cutout", action=None, files=files, o={"bg": "red; rm -rf ~"})
assert rejected(tool="transcribe", action=None, files=files, o={"lang": "--device=cuda"})
assert rejected(tool="pdf", action="watermark", files=files, o={"text": ""})
assert rejected(tool="pdf", action="lock", files=files, o={"password": "a\nb"})
wm = app.build_commands("pdf", "watermark", files, {"text": "-o /etc/passwd", "opacity": "9"})[0]
assert wm[-4:] == ["--", *files, "-o /etc/passwd"] and wm[wm.index("--opacity") + 1] == "1"
vid = app.build_commands("video", "gif", files, {"width": "99999", "fps": "0", "start": "-5"})[0]
assert vid[vid.index("--width") + 1] == "1920" and vid[vid.index("--fps") + 1] == "1"
assert vid[vid.index("--start") + 1] == "0" and vid[-3:] == ["--", *files]
assert "--strip" in app.build_commands("convert", None, files, {"strip": True})[0]

# Host check and token check on a live server.
server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
port = server.server_port


def get(path, host, token=None):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.putrequest("GET", path, skip_host=True)
    c.putheader("Host", host)
    if token:
        c.putheader("X-Token", token)
    c.endheaders()
    r = c.getresponse()
    return r.status, r.read().decode()


status, body = get("/", "attacker.example")
assert status == 421 and app.TOKEN not in body, "token served to a foreign Host"
status, body = get("/", f"127.0.0.1:{port}")
assert status == 200 and app.TOKEN in body
assert get("/ping", f"127.0.0.1:{port}")[0] == 403
assert get("/ping", f"127.0.0.1:{port}", app.TOKEN)[0] == 200
assert get("/ping", "attacker.example", app.TOKEN)[0] == 421

# A real job: upload 3 images, convert in the background, poll progress until done.
import json
import tempfile
import time
from pathlib import Path

from PIL import Image

app.OUT = Path(tempfile.mkdtemp())
host = f"127.0.0.1:{port}"


def call(method, path, body=b"", ctype="application/octet-stream"):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request(method, path, body=body, headers={"Host": host, "X-Token": app.TOKEN, "Content-Type": ctype})
    r = c.getresponse()
    return r.status, json.loads(r.read())


ids = []
for i in range(3):
    p = app.OUT / f"src{i}.png"
    Image.new("RGB", (64, 64), (i * 80, 10, 10)).save(p)
    ids.append(call("PUT", f"/upload?name=pic{i}.png", p.read_bytes())[1]["id"])
    p.unlink()
assert call("PUT", "/upload?name=..", b"x")[0] == 200  # ".." is renamed, not written as a directory
status, body = call("POST", "/run", json.dumps({"tool": "pdf", "action": "pages", "files": ids,
                                                "options": {"pages": "1;x"}}).encode(), "application/json")
assert status == 400  # bad options are refused before a job starts
status, body = call("POST", "/run", json.dumps({"tool": "convert", "files": ids,
                                                "options": {"format": "webp"}}).encode(), "application/json")
assert status == 200, body
seen = []
for _ in range(200):
    state = call("GET", f"/job/{body['job']}")[1]
    seen.append(state["progress"])
    if state["finished"]:
        break
    time.sleep(0.1)
assert state["ok"] and state["progress"] == 1.0, state
assert sorted(o["name"] for o in state["outputs"]) == ["pic0.webp", "pic1.webp", "pic2.webp"]
assert state["label"] == "3 of 3 files"
assert seen == sorted(seen), "progress went backwards"
assert call("GET", f"/job/{body['job']}")[0] == 404  # finished jobs are forgotten after the final read

# Within-file progress: a video job's "NN% clip.mp4" lines move the bar before the file is done.
import subprocess
vid = app.OUT / "rec.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "nullsrc=s=1280x720:d=12,geq=random(1)*255:128:128",
                "-c:v", "libx264", "-qp", "12", str(vid)], check=True)
vid_id = call("PUT", "/upload?name=rec.mp4", vid.read_bytes())[1]["id"]
vid.unlink()
status, body = call("POST", "/run", json.dumps({"tool": "video", "action": "shrink", "files": [vid_id],
                                                "options": {"targetMb": "1"}}).encode(), "application/json")
assert status == 200, body
partial = []
for _ in range(600):
    state = call("GET", f"/job/{body['job']}")[1]
    if state["finished"]:
        break
    partial.append(state["progress"])
    time.sleep(0.05)
assert state["ok"], state["log"]
assert any(0 < x < 1 for x in partial), f"bar never moved during the encode: {sorted(set(partial))}"
assert not any(line[:3].rstrip("%").isdigit() and "%" in line[:4] for line in state["log"]), "percent lines leaked into the log"

# Cancel: a slow job stops, and nothing it half-wrote is kept.
big = []
for i in range(12):
    src = app.OUT / f"big{i}.png"
    Image.effect_noise((2400, 2400), 80).convert("RGB").save(src)
    big.append(call("PUT", f"/upload?name=big{i}.png", src.read_bytes())[1]["id"])
    src.unlink()
status, body = call("POST", "/run", json.dumps({"tool": "convert", "files": big,
                                                "options": {"format": "avif"}}).encode(), "application/json")
time.sleep(1.5)
call("POST", "/cancel", json.dumps({"job": body["job"]}).encode(), "application/json")
for _ in range(100):
    state = call("GET", f"/job/{body['job']}")[1]
    if state["finished"]:
        break
    time.sleep(0.1)
assert state["finished"] and state["cancelled"] and not state["ok"] and not state["outputs"], state
assert not list(app.OUT.glob("big*")), "cancelled job left files behind"

# "Open in Media Tools": files given on the command line show up in the page with previews.
pre = app.OUT / "pre.png"
Image.new("RGB", (5, 5), "red").save(pre)
app.preload([str(pre), str(app.OUT / "missing.png")])
listed = call("GET", "/preloaded")[1]
assert [x["name"] for x in listed] == ["pre.png"]
c = http.client.HTTPConnection("127.0.0.1", port)
c.request("GET", f"/input/{listed[0]['id']}", headers={"Host": host, "X-Token": app.TOKEN})
r = c.getresponse()
assert r.status == 200 and r.getheader("Content-Type") == "image/png" and r.read()[:4] == b"\x89PNG"
shutil.rmtree(app.OUT, ignore_errors=True)
server.shutdown()
shutil.rmtree(app.WORK, ignore_errors=True)
print("all app tests passed")
