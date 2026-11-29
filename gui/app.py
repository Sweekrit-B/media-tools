#!/usr/bin/env python3
"""Media Tools desktop GUI: a local web page backed by the three CLIs.

Serves gui/index.html on 127.0.0.1 with a per-launch token, runs the
upscale / imgconvert / pdftool commands on uploaded files, and moves results
into ~/Downloads/media-tools/. Exits when the window stops pinging.
"""
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path.home() / "Downloads" / "media-tools"
TOKEN = secrets.token_urlsafe(24)
WORK = Path(tempfile.mkdtemp(prefix="media-tools-"))
UV = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
IDLE_EXIT = 45  # seconds without a ping from the window before the server quits
MAX_UPLOAD = 50 * 1024**3  # long screen and lecture recordings run past 2 GB; uploads stream to disk

uploads = {}   # id -> Path of uploaded file
outputs = {}   # id -> Path of a result in OUT
jobs = {}      # id -> live state of a running job, polled by the page
preloaded = [] # (id, Path) of files passed on the command line
last_ping = time.monotonic()

PAGES_RE = re.compile(r"^[0-9][0-9,\- ]*$")
PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\] ")
LANG_RE = re.compile(r"^[a-z_]{3,8}(\+[a-z_]{3,8})*$")
PCT_RE = re.compile(r"^(\d{1,3})% ")  # within-file progress from vidtool / transcribe
SIZE_RE = re.compile(r"^(phone|iphone|tablet|1080p|1440p|4k|ultrawide|\d{2,5}x\d{2,5})$")
COLOUR_RE = re.compile(r"^(#[0-9a-fA-F]{6}|[a-z]{3,20})$")
CODE_RE = re.compile(r"^[a-z]{2,3}$")
PDF_ACTIONS = {"merge", "split", "compress", "topdf", "toimages", "pages", "delete",
               "rotate", "text", "images", "ocr", "number", "watermark", "lock", "unlock"}
PY = [sys.executable]  # system Python with Pillow: upscale, fit, vidtool
UVS = [UV, "run", "--quiet", "--script"]  # uv scripts bring their own dependencies
SINGLE_INPUT = {"split", "pages", "delete", "rotate"}


def pick(value, allowed, default):
    return value if value in allowed else default


def as_int(value, lo, hi, default):
    try:
        return min(hi, max(lo, int(value)))
    except (TypeError, ValueError):
        return default


def pages_spec(value, required):
    value = (value or "").strip()
    if not value and not required:
        return None
    if not PAGES_RE.match(value):
        raise ValueError("Pages must look like 1-3,5 (numbers, commas and dashes only).")
    return value


def as_float(value, lo, hi, default):
    try:
        return min(hi, max(lo, float(value)))
    except (TypeError, ValueError):
        return default


def short_text(value, limit, what):
    value = (value or "").strip()
    if not value or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"{what} must be 1-{limit} characters on one line.")
    return value


def build_commands(tool, action, files, o):
    """Turn a GUI request into argv lists. Every value is whitelisted or range-checked."""
    files = [str(f) for f in files]
    if tool == "upscale":
        cmd = [sys.executable, str(ROOT / "upscale/upscale.py"), *files,
               "-s", str(pick(as_int(o.get("scale"), 2, 4, 4), {2, 3, 4}, 4)),
               "-m", pick(o.get("model"), {"photo", "anime"}, "photo")]
        if o.get("format") in {"png", "jpg", "webp"}:
            cmd += ["-f", o["format"]]
        if o.get("maxSize"):
            cmd += ["--max-size", str(as_int(o["maxSize"], 64, 20000, 8000))]
        return [cmd]
    if tool == "convert":
        fmt = pick(o.get("format"), {"jpg", "png", "webp", "heic", "avif", "tiff", "bmp", "gif"}, "jpg")
        return [[*UVS, str(ROOT / "convert/imgconvert.py"), *files, "-f", fmt,
                 "-q", str(as_int(o.get("quality"), 1, 100, 92)), *(["--strip"] if o.get("strip") else [])]]
    if tool == "fit":
        size = str(o.get("size") or "phone").lower()
        if not SIZE_RE.match(size):
            raise ValueError("Size must be a preset or WIDTHxHEIGHT, like 1080x2400.")
        return [[*PY, str(ROOT / "fit/fit.py"), *files, "--size", size,
                 "--mode", pick(o.get("mode"), {"cover", "blur"}, "cover"),
                 "--align", pick(o.get("align"), {"center", "top", "bottom", "left", "right"}, "center"),
                 "-m", pick(o.get("model"), {"photo", "anime"}, "photo")]]
    if tool == "cutout":
        cmd = [*UVS, str(ROOT / "cutout/cutout.py"), *files, "-m", pick(o.get("model"), {"general", "person", "anime"}, "general")]
        bg = (o.get("bg") or "").strip()
        if bg:
            if not COLOUR_RE.match(bg):
                raise ValueError("Background must be a colour name like white or a hex code like #1e90ff.")
            cmd += ["--bg", bg]
        return [cmd]
    if tool == "video":
        act = pick(action, {"shrink", "gif"}, "shrink")
        cmd = [*PY, str(ROOT / "video/vidtool.py"), act]
        if o.get("start"):
            cmd += ["--start", f"{as_float(o['start'], 0, 86400, 0):g}"]
        if o.get("duration"):
            cmd += ["--duration", f"{as_float(o['duration'], 0.1, 86400, 10):g}"]
        if act == "shrink":
            cmd += ["--target-mb", f"{as_float(o.get('targetMb'), 0.5, 4000, 10):g}"]
        else:
            cmd += ["--width", str(as_int(o.get("width"), 16, 1920, 480)), "--fps", str(as_int(o.get("fps"), 1, 50, 12))]
        return [cmd + ["--", *files]]
    if tool == "transcribe":
        cmd = [*UVS, str(ROOT / "transcribe/transcribe.py"), *files]
        if o.get("model") in {"small", "medium", "large-v3-turbo"}:
            cmd += ["-m", o["model"]]
        lang = (o.get("lang") or "").strip().lower()
        if lang:
            if not CODE_RE.match(lang):
                raise ValueError("Language must be a 2-letter code like en or es, or empty to detect.")
            cmd += ["--lang", lang]
        return [cmd]
    if tool != "pdf" or action not in PDF_ACTIONS:
        raise ValueError("Unknown tool.")
    base = [*UVS, str(ROOT / "pdf/pdftool.py"), action]
    extra = []
    if action == "split":
        at = pages_spec(o.get("at"), required=False)
        extra = ["--at", at] if at else ["--each"]
    elif action in {"pages", "delete"}:
        extra = [pages_spec(o.get("pages"), required=True)]
    elif action == "rotate":
        extra = [str(pick(as_int(o.get("degrees"), -270, 270, 90), {90, 180, 270, -90}, 90))]
        p = pages_spec(o.get("pages"), required=False)
        extra += ["-p", p] if p else []
    elif action == "compress":
        extra = ["--level", pick(o.get("level"), {"screen", "ebook", "printer"}, "ebook")]
    elif action == "toimages":
        extra = ["--dpi", str(as_int(o.get("dpi"), 36, 600, 150)),
                 "-f", pick(o.get("format"), {"png", "jpg"}, "png")]
        p = pages_spec(o.get("pages"), required=False)
        extra += ["-p", p] if p else []
    elif action == "ocr":
        lang = (o.get("lang") or "eng").strip()
        if not LANG_RE.match(lang):
            raise ValueError("Language must be a tesseract code such as eng or eng+spa.")
        extra = ["-l", lang]
    elif action == "number":
        label = short_text(o.get("label") or "{n}", 60, "Label")
        extra = ["--start", str(as_int(o.get("start"), -9999, 99999, 1)), "--label", label,
                 "--pos", pick(o.get("pos"), {"bottom-center", "bottom-right"}, "bottom-center")]
    elif action == "watermark":
        text = short_text(o.get("text"), 40, "Watermark text")
        # "--" so text such as "-DRAFT-" is not read as an option.
        return [base + ["--opacity", f"{as_float(o.get('opacity'), 0.05, 1, 0.15):g}", "--", *files, text]]
    elif action in {"lock", "unlock"}:
        extra = ["--password", short_text(o.get("password"), 128, "Password")]
    if action in SINGLE_INPUT:
        return [base + [f] + extra for f in files]
    return [base + files + extra]


def unique(path):
    n = 2
    while path.exists():
        path = path.with_name(f"{path.stem.rsplit(' (', 1)[0]} ({n}){path.suffix}")
        n += 1
    return path


procs = {}     # job id -> running Popen, so /cancel can stop it


def new_job():
    return {"progress": 0.0, "label": "", "log": [], "outputs": [], "ok": None, "finished": False,
            "cancelled": False, "outDir": str(OUT)}


def run_job(jid, state, tool, action, ids, opts):
    """Run in a background thread, updating `state` as each file finishes so the page can poll it."""
    job = WORK / f"job-{uuid.uuid4().hex[:8]}"
    job.mkdir()
    try:
        files = []
        for i in ids:  # link so every input sits in one folder and outputs land beside them, without a second copy
            dst = unique(job / uploads[i].name)
            try:
                os.link(uploads[i], dst)
            except OSError:
                shutil.copy2(uploads[i], dst)
            files.append(dst)
        ok = True
        cmds = build_commands(tool, action, files, opts)
        for ci, cmd in enumerate(cmds):
            if state["cancelled"]:
                break
            # Own process group, so cancelling also stops uv's children, worker pools and ffmpeg.
            p = subprocess.Popen(cmd, cwd=job, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 env={**os.environ, "PYTHONUNBUFFERED": "1"}, start_new_session=True)
            procs[jid] = p
            k = n = 0
            for line in p.stdout:
                # Strip the temp job folder so the user sees plain file names.
                line = line.rstrip().replace(str(job) + "/", "")
                if not line:
                    continue
                pct = PCT_RE.match(line)
                if pct and n:  # "37% clip.mp4": how far into the file after the k finished ones
                    state["progress"] = max(state["progress"], (ci + (k + int(pct[1]) / 100) / n) / len(cmds))
                    continue
                state["log"].append(line)
                m = PROGRESS_RE.match(line)  # the CLIs print "[done/total] ..." as each file finishes
                if m:
                    k, n = int(m[1]), int(m[2])
                    state["progress"] = max(state["progress"], (ci + k / n) / len(cmds))
                    if k:
                        state["label"] = f"{k} of {n} files" if len(cmds) == 1 else f"File {ci + 1} of {len(cmds)}"
            ok &= p.wait() == 0
            procs.pop(jid, None)
            state["progress"] = (ci + 1) / len(cmds)
        if state["cancelled"]:
            # Files still being written may be cut off, so nothing from a cancelled job is kept.
            state["log"].append("Cancelled. Nothing was saved.")
            state["ok"] = False
            return
        OUT.mkdir(parents=True, exist_ok=True)
        for p in sorted(set(job.iterdir()) - set(files)):
            dst = unique(OUT / p.name)
            shutil.move(p, dst)
            for f in sorted(dst.iterdir()) if dst.is_dir() else [dst]:
                oid = uuid.uuid4().hex
                outputs[oid] = f
                state["outputs"].append({"id": oid, "name": f.name, "folder": dst.name if dst.is_dir() else None,
                                         "size": f.stat().st_size})
        state["ok"] = ok and bool(state["outputs"])
    except Exception as e:  # report instead of leaving the page polling a dead job
        state["log"].append(f"error: {e}")
        state["ok"] = False
    finally:
        shutil.rmtree(job, ignore_errors=True)
        state["finished"] = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        # A wrong Host means a DNS-rebinding page is calling; refuse before it can read the token from "/".
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            return True
        self.send(421, {"error": "wrong host"})
        return False

    def authed(self):
        # Token blocks other web pages in the browser from driving this local server.
        if not self.host_ok():
            return False
        if self.headers.get("X-Token") == TOKEN or parse_qs(urlparse(self.path).query).get("t") == [TOKEN]:
            return True
        self.send(403, {"error": "forbidden"})
        return False

    def do_GET(self):
        global last_ping
        url = urlparse(self.path)
        if url.path == "/":
            if not self.host_ok():
                return
            html = (HERE / "index.html").read_text().replace("__TOKEN__", TOKEN)
            return self.send(200, html.encode(), "text/html; charset=utf-8")
        if not self.authed():
            return
        if url.path == "/ping":
            last_ping = time.monotonic()
            return self.send(200, {"ok": True})
        if url.path == "/preloaded":
            return self.send(200, [{"id": i, "name": f.name, "size": f.stat().st_size} for i, f in preloaded])
        if url.path.startswith("/input/"):
            f = uploads.get(url.path[7:])
            if not f or f.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
                return self.send(404, {"error": "not found"})
            return self.send(200, f.read_bytes(), "image/" + {".jpg": "jpeg"}.get(f.suffix.lower(), f.suffix.lower()[1:]))
        if url.path.startswith("/job/"):
            state = jobs.get(url.path[5:])
            if not state:
                return self.send(404, {"error": "unknown job"})
            snapshot = {**state, "log": list(state["log"]), "outputs": list(state["outputs"])}
            if state["finished"]:
                jobs.pop(url.path[5:], None)  # the page has the final result; nothing else asks again
            return self.send(200, snapshot)
        if url.path.startswith("/file/"):
            f = outputs.get(url.path[6:])
            if not f or not f.exists():
                return self.send(404, {"error": "not found"})
            ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                     ".gif": "image/gif", ".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8",
                     ".avif": "image/avif", ".bmp": "image/bmp"}.get(f.suffix.lower(), "application/octet-stream")
            return self.send(200, f.read_bytes(), ctype)
        self.send(404, {"error": "not found"})

    def do_PUT(self):
        if not self.authed():
            return
        url = urlparse(self.path)
        if url.path != "/upload":
            return self.send(404, {"error": "not found"})
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= MAX_UPLOAD:
            return self.send(413, {"error": "File is empty or larger than 50 GB."})
        name = Path(unquote(parse_qs(url.query).get("name", ["file"])[0])).name[:200]
        if name in {"", ".", ".."}:
            name = "file"
        uid = uuid.uuid4().hex
        d = WORK / "uploads" / uid
        d.mkdir(parents=True)
        dst = d / name
        with open(dst, "wb") as fh:
            remaining = size
            while remaining:
                chunk = self.rfile.read(min(remaining, 1 << 20))
                if not chunk:
                    break
                fh.write(chunk)
                remaining -= len(chunk)
        uploads[uid] = dst
        self.send(200, {"id": uid})

    def do_POST(self):
        if not self.authed():
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        path = urlparse(self.path).path
        if path == "/run":
            tool, action, ids, opts = body.get("tool"), body.get("action"), body.get("files", []), body.get("options", {})
            try:
                if not ids or any(i not in uploads for i in ids):
                    raise ValueError("Add at least one file first.")
                build_commands(tool, action, ["/check"], opts)  # validate now so mistakes return 400, not a failed job
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            jid = uuid.uuid4().hex
            jobs[jid] = new_job()
            threading.Thread(target=run_job, args=(jid, jobs[jid], tool, action, ids, opts), daemon=True).start()
            return self.send(200, {"job": jid})
        if path == "/cancel":
            state, p = jobs.get(body.get("job", "")), procs.get(body.get("job", ""))
            if state and not state["finished"]:
                state["cancelled"] = True
                if p and p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            return self.send(200, {"ok": True})
        if path == "/reveal":
            f = outputs.get(body.get("id", ""))
            target = f if f and f.exists() else OUT
            OUT.mkdir(parents=True, exist_ok=True)
            # Files can select the item; fall back to opening the folder.
            if shutil.which("nautilus") and target != OUT:
                subprocess.Popen(["nautilus", "--select", str(target)])
            else:
                subprocess.Popen(["gio", "open", str(OUT)])
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


def native_window(url):
    """Show the page in a GTK WebKit window. Returns False if WebKitGTK is not installed."""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import GLib, Gtk, WebKit2
    except (ImportError, ValueError):
        return False
    GLib.set_prgname("media-tools")  # matches StartupWMClass in the .desktop file, so the dock shows our icon
    win = Gtk.Window(title="Media Tools")
    win.set_default_size(1120, 820)
    try:
        win.set_icon_from_file(str(HERE / "icon.svg"))
    except GLib.Error:
        pass
    view = WebKit2.WebView()
    view.load_uri(url)
    win.add(view)
    win.connect("destroy", lambda *_: Gtk.main_quit())
    win.show_all()
    Gtk.main()
    return True


def open_window(url):
    for browser in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        exe = shutil.which(browser)
        if exe:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1120,780", "--class=media-tools"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    webbrowser.open(url)


def watchdog(server):
    while True:
        time.sleep(5)
        if time.monotonic() - last_ping > IDLE_EXIT:
            server.shutdown()
            return


def preload(paths):
    """Register files given on the command line (Open in Media Tools) as if they were uploaded."""
    for arg in paths:
        f = Path(arg)
        if f.is_file():
            uid = uuid.uuid4().hex
            d = WORK / "uploads" / uid
            d.mkdir(parents=True)
            try:
                os.link(f, d / f.name)
            except OSError:
                shutil.copy2(f, d / f.name)
            uploads[uid] = d / f.name
            preloaded.append((uid, uploads[uid]))


def main():
    preload(a for a in sys.argv[1:] if a != "--no-window")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Media Tools running at {url}", flush=True)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        if "--no-window" in sys.argv or not native_window(url):
            # Browser fallback: no close event, so quit once the page stops pinging.
            if "--no-window" not in sys.argv:
                open_window(url)
            watchdog(server)
    finally:
        server.shutdown()
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
