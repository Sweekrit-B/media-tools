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
shutil.rmtree(app.OUT, ignore_errors=True)
server.shutdown()
shutil.rmtree(app.WORK, ignore_errors=True)
print("all app tests passed")
