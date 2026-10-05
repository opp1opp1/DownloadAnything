"""DownloadAnything core: everything except the UI. Shared by the GUI (app.py) and the MCP server (mcp_server.py).

No tkinter here, no printing: functions return data or raise.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import yt_dlp

APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "DownloadAnything"
COOKIE_DIR = DATA_DIR / "cookies"
SETTINGS_FILE = DATA_DIR / "settings.json"

# Sites that may need a login (adult/sensitive on X, private on Facebook, 1080p+ on Bilibili...).
# "need" = cookie names that prove the login succeeded.
SITES = {
    "X": {"url": "https://x.com/i/flow/login", "need": {"auth_token", "ct0"}, "domains": ("x.com", "twitter.com"),
          "match": r"(x\.com|twitter\.com|t\.co)"},
    "Facebook": {"url": "https://www.facebook.com/login", "need": {"c_user", "xs"}, "domains": ("facebook.com", "fb.com"),
                 "match": r"(facebook\.com|fb\.watch|fb\.com)"},
    "Bilibili": {"url": "https://passport.bilibili.com/login", "need": {"SESSDATA", "bili_jct"}, "domains": ("bilibili.com",),
                 "match": r"(bilibili\.com|b23\.tv)"},
}
LOGIN_HINTS = ("no video could be found", "login", "log in", "sign in", "age", "sensitive", "nsfw", "private", "cookies", "authentication")
URL_RE = re.compile(r"https?://[^\s<>\"']+")
ARIA_MIN_BYTES = 8 * 1024 * 1024
KINDS = ("video", "audio", "image", "sub")


# ---------------- settings ----------------
DEFAULT_SETTINGS = {
    "out_dir": str(Path.home() / "Downloads"),
    # MCP only: "auto" = AI downloads straight away; "confirm" = server asks the user first (MCP elicitation)
    "download_policy": "auto",
    # True: prefer H.264 + AAC (plays everywhere, files ~2-3x bigger than AV1). False: yt-dlp default (AV1 first, smallest)
    "prefer_compatible": True,
}


def load_settings() -> dict:
    try:
        return {**DEFAULT_SETTINGS, **json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))}
    except Exception:  # noqa: BLE001
        return dict(DEFAULT_SETTINGS)


def save_settings(**changes) -> dict:
    s = {**load_settings(), **changes}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return s


# ---------------- tools / helpers ----------------
def find_aria2() -> str | None:
    """Bundled bin/aria2c.exe first, then PATH. Missing -> plain downloader (just slower)."""
    for p in (APP_DIR / "bin" / "aria2c.exe", APP_DIR / "aria2c.exe"):
        if p.exists():
            return str(p)
    return shutil.which("aria2c")


ARIA2 = find_aria2()


def _bundled(name: str) -> str | None:
    p = APP_DIR / "bin" / name
    return str(p) if p.exists() else None


FFMPEG_DIR = str(APP_DIR / "bin") if _bundled("ffmpeg.exe") else None  # else: whatever is on PATH
NODE = _bundled("node.exe")


def find_urls(text: str) -> list[str]:
    return [u.rstrip(".,)") for u in URL_RE.findall(text)]


SUPPORTED_HOSTS = ("youtube.com", "youtu.be", "bilibili.com", "b23.tv", "twitter.com", "x.com", "t.co",
                   "facebook.com", "fb.watch", "fb.com", "threads.com", "threads.net")


def is_threads(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url.strip()).hostname or "").lower()
    return host in ("threads.com", "threads.net") or host.endswith((".threads.com", ".threads.net"))


def is_supported(url: str) -> bool:
    """Real hostname check ('evil.com/?x.com' must not pass)."""
    from urllib.parse import urlparse
    try:
        u = urlparse(url.strip())
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in SUPPORTED_HOSTS)


def site_of(url: str) -> str | None:
    for name, cfg in SITES.items():
        if re.search(cfg["match"], url, re.I):
            return name
    return None


def needs_login_hint(url: str, err: str) -> str | None:
    """Site name if this failure looks like 'log in first' and we have no login for it yet."""
    site = site_of(url)
    if site and not is_logged_in(site) and any(h in err.lower() for h in LOGIN_HINTS):
        return site
    return None


# ---------------- accounts ----------------
def cookie_file(site: str) -> Path:
    return COOKIE_DIR / f"{site}.txt"


def is_logged_in(site: str) -> bool:
    return cookie_file(site).exists()


def logout(site: str) -> None:
    cookie_file(site).unlink(missing_ok=True)


def account_status() -> dict[str, bool]:
    return {s: is_logged_in(s) for s in SITES}


def merged_cookie_file() -> str | None:
    """yt-dlp rewrites its cookie file, so hand it a fresh merged copy every time."""
    files = [cookie_file(s) for s in SITES if cookie_file(s).exists()]
    if not files:
        return None
    out = COOKIE_DIR / "_merged.txt"
    lines = ["# Netscape HTTP Cookie File"]
    for f in files:
        lines += [l for l in f.read_text(encoding="utf-8").splitlines() if l and not l.startswith("# Netscape")]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


def find_browser() -> str | None:
    pf = [os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")]
    for base in pf:
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = Path(base) / rel
            if base and p.exists():
                return str(p)
    return shutil.which("msedge") or shutil.which("chrome")


def start_login(site: str) -> subprocess.Popen:
    """Launch the login flow in its own process (it opens a real browser window and exits when done).
    The caller may wait on the process; afterwards is_logged_in(site) tells whether it worked.
    Nothing here watches *who* logs in - the user, or a computer-use agent acting for them."""
    if site not in SITES:
        raise ValueError(f"unknown site {site!r}; choose from {list(SITES)}")
    if getattr(sys, "frozen", False):  # packaged: the GUI exe sits next to this one (the MCP exe is console-only)
        gui = Path(sys.executable).parent / "DownloadAnything.exe"
        cmd = [str(gui if gui.exists() else sys.executable)]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve().parent / "app.py")]
    return subprocess.Popen(cmd + ["--login", site])


def login_window(site: str) -> None:
    """Runs in its own process. Opens the user's REAL Edge/Chrome (own profile, so Google/Apple/passkey
    logins work - embedded browsers get blocked by Google), waits until the login cookies show up,
    reads them over the DevTools protocol, saves only this site's cookies and closes the window."""
    import socket
    import urllib.request

    from websockets.sync.client import connect

    cfg = SITES[site]
    exe = find_browser()
    if not exe:
        os._exit(2)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([exe, f"--remote-debugging-port={port}", "--remote-allow-origins=*",
                             f"--user-data-dir={DATA_DIR / 'browser-profile'}", "--no-first-run",
                             "--no-default-browser-check", cfg["url"]])
    ws_url = None
    for _ in range(40):
        time.sleep(0.5)
        try:
            ws_url = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2))["webSocketDebuggerUrl"]
            break
        except Exception:  # noqa: BLE001
            if proc.poll() is not None:
                os._exit(1)
    if not ws_url:
        os._exit(1)

    def get_cookies(ws):
        ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
        while True:
            r = json.loads(ws.recv())
            if r.get("id") == 1:
                return r["result"]["cookies"]

    with connect(ws_url, max_size=None) as ws:
        while proc.poll() is None:  # ends if the window is closed without logging in
            time.sleep(2)
            try:
                jar = get_cookies(ws)
            except Exception:  # noqa: BLE001
                break
            # keep ONLY this site's cookies - the browser may also hold e.g. a Google login
            jar = [c for c in jar if any(c["domain"].lstrip(".") == d or c["domain"].endswith("." + d) for d in cfg["domains"])]
            if cfg["need"] <= {c["name"] for c in jar}:
                COOKIE_DIR.mkdir(parents=True, exist_ok=True)
                rows = ["# Netscape HTTP Cookie File"]
                for c in jar:
                    dom = c["domain"]
                    exp = int(c["expires"]) if c.get("expires", -1) > 0 else 0
                    rows.append("\t".join([("#HttpOnly_" if c.get("httpOnly") else "") + dom,
                                           "TRUE" if dom.startswith(".") else "FALSE", c.get("path", "/"),
                                           "TRUE" if c.get("secure") else "FALSE", str(exp), c["name"], c["value"]]))
                cookie_file(site).write_text("\n".join(rows) + "\n", encoding="utf-8")
                try:
                    ws.send(json.dumps({"id": 2, "method": "Browser.close"}))
                except Exception:  # noqa: BLE001
                    pass
                break
    os._exit(0)


# ---------------- extract ----------------
def base_opts() -> dict:
    o = {
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "windowsfilenames": True,
        # a JS runtime is needed to avoid YouTube throttling
        "js_runtimes": {"node": {"path": NODE}} if NODE else {"node": {}, "deno": {}},
        "concurrent_fragment_downloads": 4,
    }
    if FFMPEG_DIR:
        o["ffmpeg_location"] = FFMPEG_DIR
    cf = merged_cookie_file()
    if cf:
        o["cookiefile"] = cf
    return o


def _describe(url: str, pidx, info: dict) -> dict:
    """One link (or one entry of a multi-video post) -> what can be downloaded from it."""
    fmts = info.get("formats") or []
    vid = lambda f: f.get("vcodec") not in (None, "none")  # noqa: E731
    sizes: dict[int, int] = {}  # height -> approx bytes (decides whether aria2 is worth it)
    for f in fmts:
        if f.get("height") and vid(f):
            sizes[f["height"]] = max(sizes.get(f["height"], 0), f.get("filesize") or f.get("filesize_approx") or 0)
    heights = sorted(sizes, reverse=True)

    subs: dict[str, tuple[str, bool]] = {}
    for lang in (info.get("subtitles") or {}):
        if lang != "live_chat":
            subs[lang] = (lang, False)
    auto = info.get("automatic_captions") or {}
    for lang in [l for l in auto if l.split("-")[0] in ("zh", "en", "ja", "ko")][:8]:
        subs.setdefault(f"{lang} (自動)", (lang, True))

    return {
        "url": url, "pidx": pidx, "id": info.get("id"),
        "title": info.get("title") or url,
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "sizes": sizes, "subs": subs,
        "options": {
            "video": ([f"{h}p-MP4" for h in heights] or ["最佳-MP4"]) if (heights or any(vid(f) for f in fmts)) else [],
            "audio": ["MP3", "M4A"] if any(f.get("acodec") not in (None, "none") for f in fmts) else [],
            "image": ["JPG"] if (info.get("thumbnail") or info.get("thumbnails")) else [],
            "sub": list(subs),
        },
    }


def extract(url: str, opts: dict | None = None) -> list[dict]:
    """Look a link up without downloading. Returns one group per video (multi-video posts give several).
    Raises yt_dlp errors; use needs_login_hint(url, str(e)) to decide whether to ask for a login."""
    if is_threads(url):
        return _threads_extract(url)
    with yt_dlp.YoutubeDL(opts or base_opts()) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = info.get("entries")
    if entries:
        return [_describe(url, i, e) for i, e in enumerate([e for e in entries if e], 1)]
    return [_describe(url, None, info)]


# ---------------- Threads (no yt-dlp extractor exists) ----------------
# A public post's page loads its own <video> elements, so: open the post in a throwaway headless Edge/Chrome
# (own temp profile, no login), read the video URLs the page resolved, then download them with a plain GET.
# Private posts ("not available to everyone") show no video and are reported as such.
def _threads_page_videos(url: str, timeout: float = 25.0) -> dict:
    import socket
    import tempfile
    import urllib.request

    from websockets.sync.client import connect

    exe = find_browser()
    if not exe:
        raise RuntimeError("Edge or Chrome is required to read Threads posts but was not found.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    prof = tempfile.mkdtemp(prefix="da_threads_")
    proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={port}", "--remote-allow-origins=*",
                             f"--user-data-dir={prof}", "--no-first-run", "--mute-audio", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tabs = None
        for _ in range(40):
            time.sleep(0.5)
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2))
                break
            except Exception:  # noqa: BLE001
                if proc.poll() is not None:
                    raise RuntimeError("The browser exited unexpectedly.")
        if not tabs:
            raise RuntimeError("Could not start the headless browser.")
        ws_url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
        js = ("JSON.stringify({title: document.title, text: (document.body.innerText||'').slice(0,400),"
              " videos: [...document.querySelectorAll('video')].map(v => ({src: v.currentSrc || v.src,"
              " poster: v.poster, dur: v.duration, w: v.videoWidth, h: v.videoHeight}))})")
        with connect(ws_url, max_size=None) as ws:
            n = [0]

            def call(method, **params):
                n[0] += 1
                i = n[0]
                ws.send(json.dumps({"id": i, "method": method, "params": params}))
                while True:
                    r = json.loads(ws.recv(timeout=20))
                    if r.get("id") == i:
                        return r.get("result", {})
            call("Page.enable")
            call("Page.navigate", url=url)
            end, seen_at, page = time.time() + timeout, None, {}
            while time.time() < end:
                time.sleep(1)
                page = json.loads(call("Runtime.evaluate", expression=js, returnByValue=True)["result"].get("value") or "{}")
                ready = [v for v in page.get("videos", []) if (v.get("src") or "").startswith("http")]
                if ready:
                    seen_at = seen_at or time.time()
                    if time.time() - seen_at >= 2:  # let other videos of a carousel resolve too
                        break
            page["videos"] = [v for v in page.get("videos", []) if (v.get("src") or "").startswith("http")]
            return page
    finally:
        proc.kill()
        shutil.rmtree(prof, ignore_errors=True)


def _threads_extract(url: str) -> list[dict]:
    from urllib.parse import urlparse
    page = _threads_page_videos(url)
    vids = page.get("videos") or []
    if not vids:
        raise RuntimeError("No video found on this Threads post. It may not be public (login required), "
                           "or it only contains images/text.")
    parts = [x for x in urlparse(url).path.split("/") if x]
    handle = parts[0] if parts else ""
    post_id = parts[parts.index("post") + 1] if "post" in parts and parts.index("post") + 1 < len(parts) else "post"
    caption = " ".join((page.get("title") or "").split())[:70]
    groups = []
    for i, v in enumerate(vids, 1):
        dur = v.get("dur")
        groups.append({
            "url": url, "pidx": i if len(vids) > 1 else None, "id": post_id,
            "title": f"{handle}: {caption}".strip(": "), "uploader": handle.lstrip("@"),
            "duration": dur if isinstance(dur, (int, float)) and dur == dur and dur != float("inf") else None,
            "sizes": {}, "subs": {},
            "options": {"video": [f"{v['h']}p-MP4" if v.get("h") else "原始畫質-MP4"], "audio": [],
                        "image": ["JPG"] if (v.get("poster") or "").startswith("http") else [], "sub": []},
            "direct": {"video": v["src"], "image": v.get("poster"), "referer": url},
        })
    return groups


def _safe_name(text: str, limit: int = 120) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")[:limit] or "download"


def _download_direct(group: dict, kind: str, out: Path, on_progress: Callable[[dict], None] | None) -> str:
    """Plain streamed GET of a direct media URL (used for Threads)."""
    import urllib.request

    d = group["direct"]
    src = d.get(kind)
    if not src:
        raise RuntimeError(f"This post has no downloadable '{kind}'.")
    ext = ".jpg" if kind == "image" else ".mp4"
    idx = f" {group['pidx']}" if group.get("pidx") else ""
    path = out / f"{_safe_name(group['title'])} [{group['id']}]{idx}{ext}"
    last_err = None
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0", "Referer": d["referer"]})
            with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                done, t0 = 0, time.time()
                while chunk := r.read(256 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        sp = done / max(time.time() - t0, 1e-3)
                        on_progress({"phase": "downloading", "pct": done * 100 / total if total else None, "speed": sp,
                                     "eta": (total - done) / sp if total and sp else None})
            return str(path)
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt == 1 and "403" in str(e):  # signed URL expired: resolve a fresh one
                fresh = _threads_extract(group["url"])
                pick = next((g for g in fresh if g.get("pidx") == group.get("pidx")), fresh[0])
                src = pick["direct"].get(kind) or src
                continue
            break
    path.unlink(missing_ok=True)
    raise RuntimeError(f"Download failed: {last_err}")


# ---------------- download ----------------
def download(group: dict, kind: str, choice: str, out_dir: str,
             on_progress: Callable[[dict], None] | None = None, opts: dict | None = None) -> str | None:
    """Download one item of a group from extract(). Returns the final file path (None if unknown).
    on_progress receives {"phase": "preparing"|"downloading"|"processing", "pct": float|None, "speed": B/s|None, "eta": s|None}."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if group.get("direct"):
        if on_progress:
            on_progress({"phase": "preparing", "pct": None, "speed": None, "eta": None})
        return _download_direct(group, kind, out, on_progress)

    def hook(d):
        if not on_progress:
            return
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            on_progress({"phase": "downloading", "pct": d["downloaded_bytes"] * 100 / total if total else None,
                         "speed": d.get("speed"), "eta": d.get("eta")})
        elif d["status"] == "finished":
            on_progress({"phase": "processing", "pct": None, "speed": None, "eta": None})

    suffix = " (audio)" if kind == "audio" else ""
    o = {**(opts or base_opts()), "progress_hooks": [hook], "outtmpl": str(out / f"%(title).150B [%(id)s]{suffix}.%(ext)s")}
    if group.get("pidx"):
        o["playlist_items"] = str(group["pidx"])

    if kind == "video":
        m = re.match(r"(\d+)p", choice or "")
        h = f"[height<={m.group(1)}]" if m else ""
        hp = "[protocol=https]"  # direct https streams can use aria2; HLS cannot
        o.update(format=f"bv*{h}{hp}+ba{hp}/bv*{h}+ba/b{h}/b", merge_output_format="mp4")
        if load_settings()["prefer_compatible"]:  # same resolution: H.264 over HEVC/AV1, AAC over Opus
            o["format_sort"] = ["res", "vcodec:h264", "acodec:aac"]
        # aria2's 16 connections beat YouTube's per-connection throttle on big files,
        # but are *slower* than the native downloader on small ones (measured), so gate by size.
        sizes = group.get("sizes") or {}
        size = sizes.get(int(m.group(1))) if m else (max(sizes.values()) if sizes else 0)
        if ARIA2 and (not size or size > ARIA_MIN_BYTES):
            o["external_downloader"] = {"http": ARIA2, "https": ARIA2}
            DATA_DIR.mkdir(parents=True, exist_ok=True)  # aria2 errors are invisible with --quiet, so keep a log
            o["external_downloader_args"] = {"aria2c": ["-x16", "-s16", "-k1M", "--quiet=true",
                                                        "--disable-ipv6=true",  # signed URLs are bound to our IPv4
                                                        "--auto-save-interval=1",  # control file feeds our progress bar
                                                        f"--log={DATA_DIR / 'aria2.log'}", "--log-level=warn"]}
    elif kind == "audio":
        o.update(format="ba[protocol=https]/ba/b", postprocessors=[
            {"key": "FFmpegExtractAudio", "preferredcodec": (choice or "MP3").lower(), "preferredquality": "192"}])
    elif kind == "image":
        o.update(skip_download=True, writethumbnail=True,
                 postprocessors=[{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"}])
    elif kind == "sub":
        subs = group.get("subs") or {}
        lang, is_auto = subs[choice] if choice in subs else next(iter(subs.values()))
        o.update(skip_download=True, writesubtitles=not is_auto, writeautomaticsub=is_auto,
                 subtitleslangs=[lang], subtitlesformat="srt/best",
                 postprocessors=[{"key": "FFmpegSubtitlesConvertor", "format": "srt"}])

    if on_progress:
        on_progress({"phase": "preparing", "pct": None, "speed": None, "eta": None})
    stop = threading.Event()
    if on_progress and "external_downloader" in o:  # yt-dlp reports no progress for external downloaders
        threading.Thread(target=_watch_aria2, args=(out, group.get("id"), stop, on_progress), daemon=True).start()
    try:
        for attempt in (1, 2):
            try:
                with yt_dlp.YoutubeDL(o) as ydl:
                    info = ydl.extract_info(group["url"], download=True)
                break
            except yt_dlp.utils.DownloadError as e:
                # YouTube now and then answers 403 for a fresh signed URL; a second extraction gets a new one
                if attempt == 2 or "403" not in str(e):
                    raise
                time.sleep(1.5)
    finally:
        stop.set()
    if info and info.get("entries"):
        info = next((e for e in info["entries"] if e), info)
    reqs = (info or {}).get("requested_downloads") or []
    path = reqs[0].get("filepath") if reqs else None
    if kind in ("image", "sub") and info:  # reported path is the (skipped) video; find the real file
        exts = {".jpg", ".jpeg", ".png", ".webp"} if kind == "image" else {".srt", ".vtt"}
        found = [p for p in out.iterdir() if f"[{info.get('id')}]" in p.name and p.suffix.lower() in exts]
        path = str(max(found, key=lambda p: p.stat().st_mtime)) if found else None
    return path


def _aria2_progress(path: Path) -> tuple[int, int] | None:
    """(done_bytes, total_bytes) from an aria2 control file (.aria2), or None if unreadable.
    Layout: ver(2) ext(4) hashlen(4) hash piece_len(4) total_len(8) upload_len(8) bitfield_len(4) bitfield."""
    import struct
    try:
        b = path.read_bytes()
        if len(b) < 14:
            return None
        hl = struct.unpack(">I", b[6:10])[0]
        o = 10 + hl
        piece, total = struct.unpack(">IQ", b[o:o + 12])
        o += 12 + 8
        blen = struct.unpack(">I", b[o:o + 4])[0]
        bits = b[o + 4:o + 4 + blen]
        done_pieces = sum(bin(x).count("1") for x in bits)
        return min(done_pieces * piece, total), total
    except Exception:  # noqa: BLE001  (file being rewritten, etc.)
        return None


def _watch_aria2(out: Path, vid: str | None, stop: threading.Event, on_progress: Callable[[dict], None]) -> None:
    last = (time.time(), 0, None)
    while not stop.wait(1.0):
        # only this video's control files (an older interrupted download may have left others behind)
        for f in (p for p in out.glob("*.aria2") if not vid or f"[{vid}]" in p.name):
            r = _aria2_progress(f)
            if not r or r[1] <= 0:
                continue
            done, total = r
            now = time.time()
            speed = (done - last[1]) / (now - last[0]) if last[2] == f.name and now > last[0] else None
            last = (now, done, f.name)
            eta = (total - done) / speed if speed and speed > 0 else None
            on_progress({"phase": "downloading", "pct": done * 100 / total, "speed": speed, "eta": eta})


def fmt_duration(sec) -> str:
    if not sec:
        return ""
    h, r = divmod(int(sec), 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
