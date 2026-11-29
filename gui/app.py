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
MAX_UPLOAD = 2 * 1024**3

uploads = {}   # id -> Path of uploaded file
outputs = {}   # id -> Path of a result in OUT
jobs = {}      # id -> live state of a running job, polled by the page
last_ping = time.monotonic()

PAGES_RE = re.compile(r"^[0-9][0-9,\- ]*$")
PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\] ")
LANG_RE = re.compile(r"^[a-z_]{3,8}(\+[a-z_]{3,8})*$")
PDF_ACTIONS = {"merge", "split", "compress", "topdf", "toimages", "pages", "delete",
               "rotate", "text", "images", "ocr"}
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
        return [[UV, "run", "--quiet", "--script", str(ROOT / "convert/imgconvert.py"), *files,
                 "-f", fmt, "-q", str(as_int(o.get("quality"), 1, 100, 92))]]
    if tool != "pdf" or action not in PDF_ACTIONS:
        raise ValueError("Unknown tool.")
    base = [UV, "run", "--quiet", "--script", str(ROOT / "pdf/pdftool.py"), action]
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
    if action in SINGLE_INPUT:
        return [base + [f] + extra for f in files]
    return [base + files + extra]


def unique(path):
    n = 2
    while path.exists():
        path = path.with_name(f"{path.stem.rsplit(' (', 1)[0]} ({n}){path.suffix}")
        n += 1
    return path


def new_job():
    return {"progress": 0.0, "label": "", "log": [], "outputs": [], "ok": None, "finished": False, "outDir": str(OUT)}


def run_job(state, tool, action, ids, opts):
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
            p = subprocess.Popen(cmd, cwd=job, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 env={**os.environ, "PYTHONUNBUFFERED": "1"})
            for line in p.stdout:
                # Strip the temp job folder so the user sees plain file names.
                line = line.rstrip().replace(str(job) + "/", "")
                if not line:
                    continue
                state["log"].append(line)
                m = PROGRESS_RE.match(line)  # the CLIs print "[done/total] ..." as each file finishes
                if m:
                    k, n = int(m[1]), int(m[2])
                    state["progress"] = (ci + k / n) / len(cmds)
                    state["label"] = f"{k} of {n} files" if len(cmds) == 1 else f"File {ci + 1} of {len(cmds)}"
            ok &= p.wait() == 0
            state["progress"] = (ci + 1) / len(cmds)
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
            return self.send(413, {"error": "File is empty or larger than 2 GB."})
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
            threading.Thread(target=run_job, args=(jobs[jid], tool, action, ids, opts), daemon=True).start()
            return self.send(200, {"job": jid})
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


def main():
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
