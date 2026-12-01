#!/usr/bin/env python3
"""
SnagIt by Echo404
A simple YouTube downloader: playlist, single video, or MP3.

Requirements:
  pip install -U "yt-dlp[default]"     (includes yt-dlp-ejs, the YouTube challenge solver)
  FFmpeg installed and on PATH         (needed for merging and mp3 conversion)
  A JavaScript runtime: deno (recommended), node, or bun
                                       (YouTube needs it or some formats go missing)

Run:
  python snagit.py                      interactive menu
  python snagit.py URL -q 720           one-liner (see: python snagit.py --help)
  python snagit.py -s lofi beats        search YouTube and watch in VLC/mpv
  python snagit.py -s song name -a -f   play the top result as audio only
  python snagit.py URL --sizes          size of one video at every quality (nothing is downloaded)
  python snagit.py URL -p --sizes       size of each playlist video, plus totals
  python snagit.py --web                local web interface (opens your browser)
  python snagit.py --web --check        ...straight to the requirements page
  python snagit.py --web --lan          also reachable from a phone on the same Wi-Fi

Web interface (--web): one box that takes a link or plain text.
  paste https://youtube.com/playlist?list=...   -> checklist of the playlist; tick videos,
                                                   pick 720p or MP3, press Download, and the
                                                   terminal starts it with the usual progress
  type "yung kai blue"                          -> YouTube search results (10 at a time)
  paste a single video link                     -> one video card (sizes at every quality, Watch / Audio / Download / MP3)
  playlist and queue: "Get sizes" shows the size of each video and the total
  --lan: run `snagit --web --lan`, scan the QR code (or open the address), enter the PIN,
  approve the device in the terminal, then paste links or stream music from Downloads.

Optional (for search thumbnails):
  pip install Pillow
Optional (QR code for --lan):
  pip install qrcode
"""

import argparse
import copy
import http.cookies
import http.server
import hmac
import importlib.util
import io
import json
import mimetypes
import os
import platform
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
import base64
import hashlib

if os.name == "nt":
    import msvcrt
else:
    import select
    import termios
    import tty

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    Image = None
    HAS_PIL = False

try:
    import yt_dlp
    HAS_YTDLP = True
except ImportError:
    yt_dlp = None
    HAS_YTDLP = False

VERSION = "1.5.0"
TWITTER = "@JeffreyPeter_"
QUALITIES = ("360", "480", "720", "1080")
DEFAULT_QUALITY = "720"
MP3_KBPS = 192   # bitrate of the MP3 conversion (also used to estimate MP3 sizes)
VERBOSE = False  # False = clean progress only, True = full yt-dlp output
# Saves to ~/Downloads/SnagIt (works on Windows, Linux and macOS)
OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "SnagIt")
RANGE_RE = re.compile(r"^\d+(-\d+)?(,\d+(-\d+)?)*$")

# JS runtimes yt-dlp can use, in order of preference
JS_RUNTIMES = ("deno", "node", "bun")

OS = platform.system()  # "Windows", "Linux", "Darwin" (macOS)
DENO_BIN = os.path.join(os.path.expanduser("~"), ".deno", "bin")

JACK = "[JACK]"      # not installed
ALRIGHT = "[ALRIGHT]"  # installed

BANNER_LINES = [
    "███████╗███╗   ██╗ █████╗  ██████╗ ██╗████████╗",
    "██╔════╝████╗  ██║██╔══██╗██╔════╝ ██║╚══██╔══╝",
    "███████╗██╔██╗ ██║███████║██║  ███╗██║   ██║   ",
    "╚════██║██║╚██╗██║██╔══██║██║   ██║██║   ██║   ",
    "███████║██║ ╚████║██║  ██║╚██████╔╝██║   ██║   ",
    "╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝ ╚═════╝ ╚═╝   ╚═╝   ",
]

# plain fallback for terminals that can't show block characters
BANNER_FALLBACK = r"""
  ____                    ___ _
 / ___| _ __   __ _  __ _|_ _| |_
 \___ \| '_ \ / _` |/ _` || || __|
  ___) | | | | (_| | (_| || || |_
 |____/|_| |_|\__,_|\__, |___|\__|
                    |___/
"""

# RGB gradient (start -> end), edit these two to change the banner colors
GRADIENT_START = (0, 224, 255)    # cyan
GRADIENT_END = (255, 60, 200)     # magenta


# ---------- requirements check ----------

def find_js_runtime():
    """Returns (name, path) of the first JS runtime found, or (None, None)."""
    # also look in ~/.deno/bin, where the Linux/macOS installer puts deno
    search_path = os.pathsep.join([os.environ.get("PATH", ""), DENO_BIN])
    for name in JS_RUNTIMES:
        path = shutil.which(name, path=search_path)
        if path:
            return name, path
    return None, None


def deno_install_plan():
    """Picks the right Deno install method for this OS.
    Returns (display_text, args, use_shell) or None if it can't auto-install."""
    if OS == "Windows":
        if shutil.which("winget"):
            cmd = ["winget", "install", "--id", "DenoLand.Deno", "-e",
                   "--accept-source-agreements", "--accept-package-agreements"]
            return "winget install DenoLand.Deno", cmd, False
        cmd = ["powershell", "-NoProfile", "-Command", "irm https://deno.land/install.ps1 | iex"]
        return "PowerShell: irm https://deno.land/install.ps1 | iex", cmd, False
    if OS in ("Linux", "Darwin"):
        missing = [t for t in ("curl", "unzip") if shutil.which(t) is None]
        if missing:
            print(f"  Deno's installer needs: {', '.join(missing)}")
            if OS == "Linux":
                print(f"  Install them first: sudo apt install {' '.join(missing)}\n")
            return None
        cmd = "curl -fsSL https://deno.land/install.sh | sh -s -- -y"
        return cmd, cmd, True
    return None


def js_install_hint():
    """Short one-line hint shown in the requirements checklist."""
    if OS == "Windows":
        return "winget install DenoLand.Deno  (or install Node.js)"
    if OS == "Linux":
        return "curl -fsSL https://deno.land/install.sh | sh  (or: sudo apt install nodejs)"
    if OS == "Darwin":
        return "brew install deno  (or: brew install node)"
    return "install deno or node from their websites"


def offer_js_install(ask=True):
    """Asks the user, then installs Deno using the method that fits their OS.
    ask=False skips the y/n question (the web page has its own button)."""
    plan = deno_install_plan()
    if plan is None:
        return
    display, args, use_shell = plan
    print(f"  Detected OS: {OS}")
    print(f"  I can install Deno for you with: {display}")
    if ask and input("  Install Deno now? (y/n): ").strip().lower() != "y":
        print()
        return
    print()
    try:
        result = subprocess.run(args, shell=use_shell)
    except Exception as e:
        print(f"\n  Install failed: {e}\n")
        return
    if result.returncode != 0:
        print("\n  Install didn't finish cleanly. Try the command above manually.\n")
        return
    name, _ = find_js_runtime()
    if name:
        print(f"\n  {ALRIGHT} JS runtime ({name}) is ready.\n")
    else:
        print("\n  Installed, but it isn't on PATH for this session yet.")
        print("  Close this terminal, open a new one, and run SnagIt again.\n")
        if OS == "Linux":
            print('  If it still isn\'t found: export PATH="$HOME/.deno/bin:$PATH"\n')


def requirement_checks():
    """The checklist data, shared by the terminal and the web page.
    Returns (checks, js_name, has_ejs) where checks is a list of (label, ok, fix_hint)."""
    js_name, js_path = find_js_runtime()
    has_ejs = importlib.util.find_spec("yt_dlp_ejs") is not None

    checks = [
        ("yt-dlp", HAS_YTDLP, 'pip install -U "yt-dlp[default]"'),
        ("yt-dlp-ejs (challenge solver)", has_ejs, 'pip install -U "yt-dlp[default]"'),
        ("FFmpeg", shutil.which("ffmpeg") is not None, "https://ffmpeg.org/download.html"),
        (
            f"JS runtime ({js_name})" if js_name else "JS runtime (deno/node/bun)",
            js_name is not None,
            js_install_hint(),
        ),
        ("Media player (VLC / mpv, for search)", any(find_player(n) for n in PLAYER_SPECS),
         "install VLC (videolan.org) or mpv (mpv.io)"),
        ("Pillow (search thumbnails, optional)", HAS_PIL, "pip install Pillow"),
    ]
    return checks, js_name, has_ejs


def check_requirements(verbose=True):
    """Prints the requirements checklist. Returns the JS runtime found (or None).
    With verbose=False (one-liner mode) only the warnings are printed."""
    checks, js_name, has_ejs = requirement_checks()

    if verbose:
        print("  Requirements:")
        for label, ok, fix in checks:
            print(f"  {ALRIGHT if ok else JACK:<10} {label}")
            if not ok:
                print(f"             -> {fix}")
        print()

    if not HAS_YTDLP:
        sys.exit("yt-dlp is required. Install it first, then run SnagIt again.")

    if not (js_name and has_ejs):
        print("[!] Without a JS runtime + yt-dlp-ejs, YouTube may hide formats")
        print('    and you can get "Requested format is not available".\n')
    if shutil.which("ffmpeg") is None:
        print("[!] Without FFmpeg, merging and MP3 conversion will fail.\n")

    return js_name


def print_banner():
    """Prints the SnagIt banner with a diagonal RGB gradient (plain if colors are off)."""
    try:
        "█╗║╔═╝╚".encode(sys.stdout.encoding or "utf-8")
    except (UnicodeEncodeError, LookupError):
        print(BANNER_FALLBACK)
        return
    use_color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    if not use_color:
        print("\n" + "\n".join(BANNER_LINES) + "\n")
        return
    if OS == "Windows":
        os.system("")  # switches on ANSI colors in the Windows console
    rows, cols = len(BANNER_LINES), max(len(l) for l in BANNER_LINES)
    out = []
    for r, line in enumerate(BANNER_LINES):
        chars = []
        for c, ch in enumerate(line):
            if ch == " ":
                chars.append(ch)
                continue
            t = (c / cols) * 0.75 + (r / rows) * 0.25   # mostly left -> right, slightly top -> bottom
            rgb = [round(a + (b - a) * t) for a, b in zip(GRADIENT_START, GRADIENT_END)]
            chars.append(f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m{ch}")
        out.append("".join(chars) + "\033[0m")
    print("\n" + "\n".join(out) + "\n")


def welcome():
    print_banner()
    print("  Welcome to SnagIt by Echo404")
    print(f"  Twitter: {TWITTER}")
    print("  " + "-" * 30 + "\n")
    js_name = check_requirements()
    if js_name is None:
        offer_js_install()
        js_name, _ = find_js_runtime()
    return js_name


# ---------- input helpers ----------

def ask_choice(prompt, options):
    """options: list of (key, label). Returns the chosen key."""
    print(prompt)
    for i, (_, label) in enumerate(options, 1):
        print(f"  {i}) {label}")
    while True:
        raw = input(f"Choose 1-{len(options)}: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            print()
            return options[int(raw) - 1][0]
        print("Invalid choice, try again.")


def ask_link():
    while True:
        url = input("Paste the link: ").strip()
        if url.startswith("http"):
            print()
            return url
        print("That doesn't look like a valid link.")


def ask_quality():
    return ask_choice("Select quality:", [(q, f"{q}p") for q in QUALITIES])


def valid_range(text):
    if not RANGE_RE.match(text):
        return False
    for part in text.split(","):
        if "-" in part:
            a, b = map(int, part.split("-"))
            if a < 1 or b < a:
                return False
        elif int(part) < 1:
            return False
    return True


def ask_range():
    """Returns None for 'all', otherwise a yt-dlp playlist_items string."""
    while True:
        raw = input('Range (e.g. 1-5,8,10-12) or "all": ').strip().lower().replace(" ", "")
        if raw in ("all", ""):
            print()
            return None
        if valid_range(raw):
            print()
            return raw
        print('Invalid range. Use something like 5-20, 1-5,8,10-12, or "all".')


# ---------- yt-dlp options ----------

def base_options(playlist, items):
    if playlist:
        template = f"{OUTPUT_DIR}/%(playlist_title|Playlist)s/%(playlist_index|0)03d - %(title)s.%(ext)s"
    else:
        template = f"{OUTPUT_DIR}/%(title)s.%(ext)s"
    opts = {
        "outtmpl": template,
        "noplaylist": not playlist,
        "ignoreerrors": True,  # skip private/deleted videos
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "windowsfilenames": True,
    }
    if playlist and items:
        opts["playlist_items"] = items
    if playlist:
        # a short random pause between videos keeps YouTube from flagging a long run as a bot
        opts.update(sleep_interval=1, max_sleep_interval=4, sleep_interval_requests=0.5)
    # Tell yt-dlp which JS runtime to use (deno is on by default, node/bun are not)
    js_name, js_path = find_js_runtime()
    if js_name:
        opts["js_runtimes"] = {js_name: {"path": js_path}}
    return opts


def video_format(quality):
    """The format choice for a quality. Downloads and size estimates both use it, so they agree."""
    # Sort by closeness to the chosen height instead of a hard cap, so a video
    # that lacks the exact quality falls back to the nearest one instead of failing.
    # "res" is the smaller of width/height, so vertical Shorts get picked correctly.
    return {"format": "bv*+ba/b", "format_sort": [f"res:{quality}", "ext:mp4:m4a"]}


def video_options(quality, playlist, items):
    opts = base_options(playlist, items)
    opts.update(video_format(quality))
    opts["merge_output_format"] = "mp4"
    return opts


def mp3_options(playlist, items):
    opts = base_options(playlist, items)
    opts["format"] = "bestaudio/best"
    opts["postprocessors"] = [{
        "key": "FFmpegExtractAudio",
        "preferredcodec": "mp3",
        "preferredquality": str(MP3_KBPS),
    }]
    return opts


# ---------- clean (non-verbose) output ----------

def fmt_size(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024


def fmt_eta(sec):
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


class CleanUI:
    """Compact output: a header line per video, a live progress bar, then a result line."""

    def __init__(self, tap=None):
        self.tap = tap           # optional: the web page hears about each video through this
        self.entries = {}        # video key -> {"idx", "title", "state", "msg"}
        self.hints = []          # one-time tips collected from yt-dlp warnings
        try:
            "█░✓✗".encode(sys.stdout.encoding or "utf-8")
            self.full, self.empty, self.ok, self.bad = "█", "░", "✓", "✗"
        except (UnicodeEncodeError, LookupError):
            self.full, self.empty, self.ok, self.bad = "#", "-", "OK", "x"
        self.tty = sys.stdout.isatty()
        self.current = None      # id of the video being shown
        self.state = None        # None (in progress), "done" or "failed"
        self.bar_active = False
        self.done_count = 0
        self.failed_count = 0

    def _width(self):
        return shutil.get_terminal_size((80, 20)).columns - 1

    def _clear_bar(self):
        if self.bar_active:
            sys.stdout.write("\r" + " " * self._width() + "\r")
            self.bar_active = False

    def _mark_done(self, path=None):
        self._clear_bar()
        print(f"  {self.ok} Saved")
        self.done_count += 1
        self.state = "done"
        if self.current in self.entries:
            self.entries[self.current]["state"] = "done"
        if self.tap:
            self.tap("saved", {"path": path})

    def finish(self):
        """Closes the last video if nothing else did."""
        if self.current is not None and self.state is None:
            self._mark_done()

    def begin(self, info):
        key = info.get("id") or info.get("title")
        if key == self.current:
            return
        self.finish()
        self.current, self.state = key, None
        idx = info.get("playlist_index")
        total = info.get("n_entries") or info.get("playlist_count")
        prefix = f"[{idx}/{total}] " if idx and total else (f"[{idx}] " if idx else "")
        old = self.entries.get(key)
        retry = bool(old and old["state"] == "failed")
        if retry:
            self.failed_count -= 1      # it gets another chance, so it is not a failure yet
            old["state"] = None
        else:
            self.entries[key] = {"idx": idx, "title": info.get("title") or key, "state": None, "msg": ""}
        print(f"{prefix}{info.get('title') or key}" + ("  (retrying)" if retry else ""))
        if self.tap:
            self.tap("begin", info)

    def error(self, msg):
        self._clear_bar()
        msg = re.sub(r"^ERROR:\s*", "", str(msg)).strip()
        # "[youtube] abc123XYZ_-: Video unavailable" names a video that never started downloading
        who = re.match(r"\[[\w:]+\] ([\w-]{11}):", msg)
        if who and who.group(1) != self.current and who.group(1) not in self.entries:
            self.begin({"id": who.group(1), "title": who.group(1)})
        print(f"  {self.bad} {msg}")
        if self.current is not None and self.state is None:
            self.state = "failed"
            self.failed_count += 1
            if self.current in self.entries:
                self.entries[self.current].update(state="failed", msg=msg)
        if self.tap:
            self.tap("error", msg)

    def refused(self):
        """Playlist positions of videos YouTube answered with HTTP 403 (worth another try)."""
        return [e["idx"] for e in self.entries.values()
                if e["state"] == "failed" and e["idx"] and "403" in e["msg"]]

    def hint(self, text):
        if text not in self.hints:
            self.hints.append(text)

    # yt-dlp hooks
    def progress(self, d):
        info = d.get("info_dict") or {}
        if d.get("status") not in ("downloading", "finished"):
            return
        self.begin(info)  # 'finished' also covers files that already existed
        if d["status"] != "downloading" or not self.tty:
            return

        got = d.get("downloaded_bytes") or 0
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        frac = got / total if total else None
        if frac is None and d.get("fragment_count"):
            frac = (d.get("fragment_index") or 0) / d["fragment_count"]
        frac = min(max(frac, 0.0), 1.0) if frac is not None else None

        if info.get("vcodec") not in (None, "none"):
            kind = "video"
        elif info.get("acodec") not in (None, "none"):
            kind = "audio"
        else:
            kind = ""

        n = 24
        if frac is None:
            bar, pct = self.empty * n, f"{fmt_size(got):>7}"
        else:
            filled = int(frac * n)
            bar, pct = self.full * filled + self.empty * (n - filled), f"{frac * 100:5.1f}%"
        speed = f"{fmt_size(d['speed'])}/s" if d.get("speed") else ""
        eta = f"ETA {fmt_eta(d['eta'])}" if d.get("eta") is not None else ""
        line = f"  {kind:<5} {bar} {pct}  {speed:>10}  {eta}"
        sys.stdout.write("\r" + line.ljust(self._width())[:self._width()])
        sys.stdout.flush()
        self.bar_active = True

    def post(self, d):
        if d.get("postprocessor") == "MoveFiles" and d.get("status") == "finished":
            if self.current is not None and self.state is None:
                self._mark_done((d.get("info_dict") or {}).get("filepath"))


class CleanLogger:
    """Swallows yt-dlp's own messages; only errors are shown (through CleanUI)."""

    def __init__(self, ui):
        self.ui = ui

    def debug(self, msg): pass
    def info(self, msg): pass

    def warning(self, msg):
        low = str(msg).lower()
        if "js runtime" in low or "challenge" in low:
            self.ui.hint("yt-dlp could not solve YouTube's JavaScript challenge. Install Deno (or Node.js 20+) "
                         "and restart; this is a common cause of 403 errors.")
        elif "po token" in low:
            self.ui.hint("YouTube asked for a PO token for some formats. Updating yt-dlp usually fixes this.")

    def error(self, msg): self.ui.error(msg)


RETRY_WAITS = (8, 20)   # seconds to wait before each extra try at videos YouTube refused with HTTP 403


def retry_options(opts, attempt):
    """Gentler settings for a second chance: one connection, small chunks, then IPv4 only."""
    r = dict(opts)
    r.update(concurrent_fragment_downloads=1, http_chunk_size=10 * 1024 * 1024,
             retries=10, fragment_retries=10, sleep_interval=2, max_sleep_interval=6)
    if attempt >= 2:
        r["source_address"] = "0.0.0.0"   # some networks get a 403 over IPv6 but not IPv4
    return r


def run(url, opts, tap=None):
    """tap(kind, d) is optional: the web page uses it to mirror what happens. kind is one of
    "progress", "post" (yt-dlp hooks), "begin" (a video starts), "saved", "error" and "tick"."""
    print("Snagging... \n")
    ui = None
    if not VERBOSE:
        ui = CleanUI(tap)
        opts.update(
            quiet=True, no_warnings=True, noprogress=True,
            logger=CleanLogger(ui),
            progress_hooks=[ui.progress],
            postprocessor_hooks=[ui.post],
        )
    if tap:
        opts.setdefault("progress_hooks", []).append(lambda d: tap("progress", d))
        opts.setdefault("postprocessor_hooks", []).append(lambda d: tap("post", d))

    def starting(info, *, incomplete=False):
        # yt-dlp asks this right before it downloads each video, so we know which one is current
        # even when it fails before the first byte (a 403 never reaches the progress hook)
        if ui and not incomplete:
            ui.begin(info)
        return None
    opts["match_filter"] = starting

    with yt_dlp.YoutubeDL(opts) as ydl:
        code = ydl.download([url])

    if not ui:
        if code:
            print("\nSomething failed, check the messages above. Nothing (or not everything) was saved.")
        else:
            print(f"\nDone! Files saved in {OUTPUT_DIR}")
        return code

    ui.finish()
    for attempt, wait in enumerate(RETRY_WAITS, 1):
        todo = ui.refused()
        if not todo:
            break
        print(f"\nYouTube refused {len(todo)} video(s). Trying again in {wait}s "
              f"(attempt {attempt}/{len(RETRY_WAITS)}) with gentler settings...\n")
        for _ in range(wait):
            time.sleep(1)
            if tap:
                tap("tick", None)      # lets the web page cancel while we wait
        ropts = retry_options(opts, attempt)
        if any(e["idx"] for e in ui.entries.values()):
            ropts["playlist_items"] = ",".join(str(i) for i in todo)
        with yt_dlp.YoutubeDL(ropts) as ydl:
            ydl.download([url])
        ui.finish()

    if ui.refused():
        ui.hint("YouTube keeps refusing some videos (HTTP 403). Update yt-dlp, since it changes often "
                "(pip install -U \"yt-dlp[default]\"), then run the failed ones again. "
                "If it still happens, wait a while: YouTube limits how much one connection can fetch in a row.")
    summary = f"{ui.done_count} saved"
    if ui.failed_count:
        summary += f", {ui.failed_count} failed"
    print(f"\nDone! {summary}. Files in {OUTPUT_DIR}")
    for tip in ui.hints:
        print(f"\nTip: {tip}")
    return 1 if ui.failed_count else code


# ---------- search & watch (browse YouTube results in the terminal) ----------

SEARCH_PAGE = 10             # results fetched per batch (more load as you scroll down)
SEARCH_MAX = 200             # stop loading after this many results
THUMB_W, THUMB_ROWS = 11, 3  # thumbnail size in terminal cells (1 cell = 1x2 pixels)
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# dual = the player can take a separate video + audio stream (higher quality online).
# Players without it get a single combined stream (usually up to 720p).
PLAYER_SPECS = {
    "vlc": {"bins": ("vlc",), "dual": True},
    "mpv": {"bins": ("mpv",), "dual": True},
    "iina": {"bins": ("iina-cli",), "dual": False},   # macOS
    "ffplay": {"bins": ("ffplay",), "dual": False},   # ships with FFmpeg
}


def player_paths(name):
    """Common install locations for players that aren't always on PATH."""
    if name == "vlc":
        paths = ["/Applications/VLC.app/Contents/MacOS/VLC"]
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(var)
            if base:
                paths.append(os.path.join(base, "VideoLAN", "VLC", "vlc.exe"))
        return paths
    if name == "mpv":
        return ["/opt/homebrew/bin/mpv", "/usr/local/bin/mpv"]
    if name == "iina":
        return ["/Applications/IINA.app/Contents/MacOS/iina-cli"]
    return []


def find_player(name):
    """Returns the executable path for a player name (or a custom command/path), else None."""
    spec = PLAYER_SPECS.get(name)
    if spec:
        for b in spec["bins"]:
            path = shutil.which(b)
            if path:
                return path
        for path in player_paths(name):
            if os.path.isfile(path):
                return path
        return None
    return shutil.which(name) or (name if os.path.isfile(name) else None)


def available_players(preferred=None):
    names = [n for n in PLAYER_SPECS if find_player(n)]
    if preferred and preferred not in names:
        if find_player(preferred):
            names.insert(0, preferred)   # a custom player given with -P
        else:
            print(f"Player '{preferred}' was not found on this system, ignoring it.\n")
    return names


def config_path():
    if OS == "Windows":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "snagit", "config.json")


def load_config():
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        os.makedirs(os.path.dirname(config_path()), exist_ok=True)
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def pick_default_player(names, preferred=None):
    if preferred in names:
        return preferred
    saved = load_config().get("player")
    if saved in names:
        return saved
    return names[0] if names else None


class QuietLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def short_error(ex):
    text = ANSI_RE.sub("", str(ex)).strip()
    text = re.sub(r"^ERROR:\s*", "", text)
    return (text.splitlines() or [type(ex).__name__])[0][:150]


def resolve_stream(url, quality, dual, audio_only=False):
    """Asks yt-dlp for direct stream URLs. Returns (title, video_url, audio_url or None)."""
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "logger": QuietLogger()}
    if audio_only:
        opts["format"] = "bestaudio/best"
    elif dual:
        opts["format"] = "bv*+ba/b"
        opts["format_sort"] = [f"res:{quality}", "ext:mp4:m4a"]
    else:
        opts["format"] = "b[acodec!=none][vcodec!=none]/b"
        opts["format_sort"] = [f"res:{quality}"]
    js_name, js_path = find_js_runtime()
    if js_name:
        opts["js_runtimes"] = {js_name: {"path": js_path}}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    fmts = info.get("requested_formats") or [info]
    if audio_only:
        return info.get("title") or url, fmts[0]["url"], None
    has_v = lambda f: f.get("vcodec") not in (None, "none")
    has_a = lambda f: f.get("acodec") not in (None, "none")
    video = next((f for f in fmts if has_v(f)), fmts[0])
    audio = next((f for f in fmts if not has_v(f) and has_a(f)), None)
    return info.get("title") or url, video["url"], (audio["url"] if audio else None)


def build_player_cmd(name, exe, title, video_url, audio_url, audio_only=False):
    if name == "vlc":
        cmd = [exe]
        if audio_only:
            cmd += ["--no-video", "--play-and-exit"]
        if audio_url:
            cmd.append("--input-slave=" + audio_url)
        return cmd + ["--meta-title=" + title, video_url]
    if name == "mpv":
        cmd = [exe, "--ytdl=no", "--force-media-title=" + title]
        if audio_only:
            cmd.append("--no-video")
        if audio_url:
            cmd.append("--audio-file=" + audio_url)
        return cmd + [video_url]
    if name == "ffplay":
        cmd = [exe, "-autoexit", "-window_title", title]
        if audio_only:
            cmd.append("-nodisp")
        return cmd + [video_url]
    return [exe, video_url]   # iina and any custom player: just hand it the URL


def launch_detached(cmd):
    """Starts the player on its own so the list stays usable while it plays."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if OS == "Windows":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


# --- terminal helpers ---

def detect_truecolor():
    if OS == "Windows" or os.environ.get("WT_SESSION"):
        return True
    if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return True
    return os.environ.get("TERM_PROGRAM") in ("iTerm.app", "vscode", "WezTerm", "ghostty")


def rgb256(r, g, b):
    """Nearest color in the 256-color palette (for terminals without truecolor)."""
    if abs(r - g) < 10 and abs(g - b) < 10:
        if r < 8:
            return 16
        if r > 248:
            return 231
        return round((r - 8) / 247 * 24) + 232
    return 16 + 36 * round(r / 255 * 5) + 6 * round(g / 255 * 5) + round(b / 255 * 5)


def render_thumb(data, truecolor):
    """Turns image bytes into THUMB_ROWS strings of half-block characters (2 pixels per cell)."""
    resample = getattr(Image, "Resampling", Image).LANCZOS
    img = Image.open(io.BytesIO(data)).convert("RGB").resize((THUMB_W, THUMB_ROWS * 2), resample)
    px = img.load()

    def color(kind, rgb):
        if truecolor:
            return f"\033[{kind};2;{rgb[0]};{rgb[1]};{rgb[2]}m"
        return f"\033[{kind};5;{rgb256(*rgb)}m"

    rows = []
    for r in range(THUMB_ROWS):
        cells = [color(38, px[c, 2 * r]) + color(48, px[c, 2 * r + 1]) + "▀" for c in range(THUMB_W)]
        rows.append("".join(cells) + "\033[0m")
    return rows


def char_w(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def fit(text, width):
    """Clips text to `width` terminal cells (wide characters count as 2). Returns (text, used)."""
    total = sum(char_w(c) for c in text)
    if total <= width:
        return text, total
    out, used = [], 0
    for ch in text:
        cw = char_w(ch)
        if used + cw > width - 1:
            break
        out.append(ch)
        used += cw
    return "".join(out) + "…", used + 1


def fmt_duration(sec):
    if not sec:
        return "--:--"
    h, rest = divmod(int(sec), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_views(n):
    if n is None:
        return ""
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return f"{n / div:.1f}{suffix}".replace(".0", "") + " views"
    return f"{int(n)} views"


class Terminal:
    """Single-key input on an alternate screen (like `less`). Windows, Linux and macOS."""

    # longest first, so "[5~" is tried before shorter ones
    SEQS = sorted({
        "[A": "up", "OA": "up", "[B": "down", "OB": "down",
        "[5~": "pgup", "[6~": "pgdn",
        "[H": "home", "OH": "home", "[1~": "home", "[7~": "home",
        "[F": "end", "OF": "end", "[4~": "end", "[8~": "end",
    }.items(), key=lambda kv: -len(kv[0]))
    WIN_KEYS = {"H": "up", "P": "down", "I": "pgup", "Q": "pgdn", "G": "home", "O": "end"}

    def __init__(self):
        self.buf = ""

    def __enter__(self):
        try:
            sys.stdout.reconfigure(errors="replace")   # odd characters in titles never crash the UI
        except (AttributeError, ValueError):
            pass
        if OS == "Windows":
            os.system("")   # switches on ANSI colors in the Windows console
        else:
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        sys.stdout.write("\033[?1049h\033[?25l\033[?7l\033[2J")   # alt screen, hide cursor, no wrap
        sys.stdout.flush()
        return self

    def __exit__(self, *exc):
        sys.stdout.write("\033[0m\033[?7h\033[?25h\033[?1049l")
        sys.stdout.flush()
        if OS != "Windows":
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    @staticmethod
    def _norm(ch):
        if ch in ("\r", "\n"):
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x03":      # Ctrl+C (Windows returns it as a plain key)
            return "q"
        if ch == "\x1b":
            return "esc"
        return ch if ch.isprintable() else "other"

    def _parse(self):
        b = self.buf
        if b[0] == "\x1b":
            rest = b[1:]
            if not rest:
                self.buf = ""
                return "esc"
            for seq, name in self.SEQS:
                if rest.startswith(seq):
                    self.buf = rest[len(seq):]
                    return name
            m = re.match(r"[\[O][0-9;]*[A-Za-z~]", rest)
            self.buf = rest[m.end():] if m else rest
            return "other"
        self.buf = b[1:]
        return self._norm(b[0])

    def poll_key(self, timeout=0.1):
        """Returns a key name ('up', 'down', 'enter', 'q', ...) or None if nothing was pressed."""
        if self.buf:
            return self._parse()
        if OS == "Windows":
            end = time.time() + timeout
            while time.time() < end:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        return self.WIN_KEYS.get(msvcrt.getwch(), "other")
                    return self._norm(ch)
                time.sleep(0.02)
            return None
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return None
        self.buf += os.read(self.fd, 64).decode("utf-8", "ignore")
        return self._parse() if self.buf else None


# --- the results browser ---

class SearchSession:
    """Holds the search results, cursor position and background loaders."""

    def __init__(self, query, quality, players, player, thumbs, audio_only=False):
        self.audio_only = audio_only
        self.proc = None                       # the audio player started from this list (if any)
        self.query = query
        self.quality = quality
        self.players = players
        self.player = player
        self.use_thumbs = thumbs
        self.truecolor = detect_truecolor()
        self.results, self.seen = [], set()
        self.thumbs = {}                       # video id -> rendered lines (None if it failed)
        self.thumb_slots = threading.Semaphore(6)
        self.cursor = self.top = 0
        self.vis = 1                           # items that fit on screen (set when drawing)
        self.loading = self.exhausted = False
        self.lock = threading.Lock()
        self.status = ""
        self.version = 0                       # bumped whenever something changes, triggers a redraw

    def touch(self):
        self.version += 1

    def set_status(self, msg):
        self.status = msg
        self.touch()

    # -- loading results --

    def ensure_more(self):
        """Starts loading the next batch when you get near the end of the list."""
        with self.lock:
            if self.loading or self.exhausted or len(self.results) >= SEARCH_MAX:
                return
            if self.results and self.cursor < len(self.results) - 3:
                return
            self.loading = True
            want = len(self.results) + SEARCH_PAGE
        threading.Thread(target=self._fetch, args=(want,), daemon=True).start()
        self.touch()

    def _fetch(self, want):
        entries, failed = [], False
        try:
            opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
                    "skip_download": True, "logger": QuietLogger()}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearch{want}:{self.query}", download=False)
                entries = [e for e in ((info or {}).get("entries") or []) if e and e.get("id")]
        except Exception as ex:
            failed = True
            self.status = f"Search failed: {short_error(ex)}  (press r to retry)"
        added = []
        with self.lock:
            for e in entries:
                if e["id"] in self.seen:
                    continue
                self.seen.add(e["id"])
                vid = e["id"]
                added.append({
                    "id": vid,
                    "title": CONTROL_RE.sub(" ", e.get("title") or vid),
                    "channel": CONTROL_RE.sub(" ", e.get("channel") or e.get("uploader") or ""),
                    "duration": e.get("duration"),
                    "views": e.get("view_count"),
                    "live": e.get("live_status") in ("is_live", "is_upcoming"),
                    "url": e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={vid}",
                })
            self.results.extend(added)
            if failed or not added:
                self.exhausted = True          # nothing new to show; 'r' tries again
            self.loading = False
        for entry in added:
            self._start_thumb(entry["id"])
        self.touch()

    def retry(self):
        with self.lock:
            self.exhausted = False
        self.set_status("Retrying...")
        self.ensure_more()

    # -- thumbnails --

    def _start_thumb(self, vid):
        if self.use_thumbs:
            threading.Thread(target=self._load_thumb, args=(vid,), daemon=True).start()

    def _load_thumb(self, vid):
        with self.thumb_slots:
            try:
                req = urllib.request.Request(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                                             headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    self.thumbs[vid] = render_thumb(resp.read(), self.truecolor)
            except Exception:
                self.thumbs[vid] = None
        self.touch()

    # -- player --

    def cycle_player(self):
        if not self.players:
            self.set_status("No media player found. Install VLC or mpv (or use -P).")
            return
        i = self.players.index(self.player) if self.player in self.players else -1
        self.player = self.players[(i + 1) % len(self.players)]
        cfg = load_config()
        cfg["player"] = self.player
        save_config(cfg)
        self.set_status(f"Player: {self.player}")

    def cycle_quality(self):
        i = QUALITIES.index(self.quality) if self.quality in QUALITIES else 0
        self.quality = QUALITIES[(i + 1) % len(QUALITIES)]
        self.set_status(f"Watch quality: {self.quality}p")

    def play(self, entry):
        if not self.player:
            self.set_status("No media player found. Install VLC or mpv (or use -P).")
            return
        exe = find_player(self.player)
        if not exe:
            self.set_status(f"Can't find {self.player} anymore. Press p to switch player.")
            return
        threading.Thread(target=self._play, args=(entry, self.player, exe, self.quality, self.audio_only),
                         daemon=True).start()

    def toggle_audio(self):
        self.audio_only = not self.audio_only
        self.set_status("Audio only: Enter now plays just the sound" if self.audio_only
                        else "Video mode: Enter opens the video")

    def stop(self):
        """Stops the audio started from this list. Returns True if something was playing."""
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            return True
        return False

    def _play(self, entry, name, exe, quality, audio_only):
        self.set_status(f"Getting stream: {entry['title']}")
        try:
            dual = PLAYER_SPECS.get(name, {}).get("dual", False)
            title, video_url, audio_url = resolve_stream(entry["url"], quality, dual, audio_only)
            if audio_only:
                self.stop()                    # one song at a time
            proc = launch_detached(build_player_cmd(name, exe, title, video_url, audio_url, audio_only))
            if audio_only:
                self.proc = proc
            time.sleep(1.5)
            code = proc.poll()
            if code not in (None, 0):
                self.set_status(f"{name} closed right away (exit code {code}). Try another player with p.")
            else:
                self.set_status(f"Playing {'audio' if audio_only else 'video'} in {name}: {title}")
        except Exception as ex:
            self.set_status(f"Could not play: {short_error(ex)}")


def render_item(s, i, cols):
    """The lines for one result: thumbnail on the left, title / channel info / link on the right."""
    e = s.results[i]
    selected = i == s.cursor
    thumbs = s.use_thumbs
    n_rows = THUMB_ROWS if thumbs else 2
    text_w = max(cols - 2 - ((THUMB_W + 2) if thumbs else 0), 10)
    meta = " | ".join(b for b in (e["channel"], "LIVE" if e["live"] else fmt_duration(e["duration"]),
                                  fmt_views(e["views"])) if b)
    texts = [f"{i + 1}. {e['title']}", meta, e["url"]]
    if thumbs:
        art = s.thumbs.get(e["id"])
        if not art:   # still loading (or failed): grey placeholder
            art = ["\033[48;5;238m" + " " * THUMB_W + "\033[0m"] * THUMB_ROWS
    lines = []
    for r in range(n_rows):
        marker = "\033[1;36m>\033[0m " if selected and r == 0 else "  "
        left = marker + (art[r] + "  " if thumbs else "")
        txt, used = fit(texts[r], text_w)
        if selected and r < 2:
            txt = f"\033[7m{txt}{' ' * (text_w - used)}\033[0m"
        elif r == 0:
            txt = f"\033[1m{txt}\033[0m"
        elif r == 2:
            txt = f"\033[2m{txt}\033[0m"
        lines.append(left + txt)
    return lines


def build_frame(s):
    cols, rows = shutil.get_terminal_size((80, 24))
    n_rows = THUMB_ROWS if s.use_thumbs else 2
    item_h = n_rows + 1                        # one blank line between videos
    body_rows = max(rows - 4, item_h)
    s.vis = max(body_rows // item_h, 1)
    total = len(s.results)
    s.cursor = max(0, min(s.cursor, total - 1)) if total else 0
    if s.cursor < s.top:
        s.top = s.cursor
    if s.cursor >= s.top + s.vis:
        s.top = s.cursor - s.vis + 1

    # header bar
    right = f" player: {s.player or 'none'} | {'audio only' if s.audio_only else f'quality: {s.quality}p'} "
    left, used = fit(f" SnagIt search: {s.query}", max(cols - len(right), 10))
    header = f"\033[7m{left}{' ' * max(cols - used - len(right), 0)}{right}\033[0m"
    lines = [header, "-" * cols]

    # results
    body = []
    for i in range(s.top, min(s.top + s.vis, total)):
        body.extend(render_item(s, i, cols))
        body.append("")
    if not total:
        body.append("  Searching..." if s.loading else "  No results.")
    elif s.loading and s.top + s.vis >= total:
        body.append("  Loading more...")
    body = body[:body_rows]
    body += [""] * (body_rows - len(body))
    lines.extend(body)

    # footer
    pos = f"{min(s.cursor + 1, total)}/{total}{'' if s.exhausted else '+'}"
    status, _ = fit(f" {pos}   {s.status}", cols)
    keys, _ = fit(" q quit | Enter play | a audio | s stop | p player | / search | d save | m mp3 | u quality",
                  cols)
    lines += [status, f"\033[2m{keys}\033[0m"]
    return "\033[H" + "\033[K\n".join(lines) + "\033[K\033[J"


def browse(s, term):
    """Runs the list until the user picks an action. Returns (action, entry)."""
    last_version, last_size = -1, None
    s.ensure_more()
    while True:
        size = shutil.get_terminal_size()
        if s.version != last_version or size != last_size:
            last_version = s.version
            if size != last_size and last_size is not None:
                sys.stdout.write("\033[2J")
            last_size = size
            sys.stdout.write(build_frame(s))
            sys.stdout.flush()
        key = term.poll_key(0.1)
        s.ensure_more()
        if key is None:
            continue
        n = len(s.results)
        last = max(n - 1, 0)
        if key in ("q", "esc"):
            return "quit", None
        elif key in ("down", "j"):
            s.cursor = min(s.cursor + 1, last)
        elif key in ("up", "k"):
            s.cursor = max(s.cursor - 1, 0)
        elif key in ("pgdn", "space", "f"):
            s.cursor = min(s.cursor + s.vis, last)
        elif key in ("pgup", "b"):
            s.cursor = max(s.cursor - s.vis, 0)
        elif key in ("home", "g"):
            s.cursor = 0
        elif key in ("end", "G"):
            s.cursor = last
        elif key == "enter" and n:
            s.play(s.results[s.cursor])
        elif key == "a":
            s.toggle_audio()
        elif key == "s":
            s.set_status("Stopped." if s.stop() else "Nothing is playing from this list.")
        elif key == "p":
            s.cycle_player()
        elif key == "u":
            s.cycle_quality()
        elif key == "r":
            s.retry()
        elif key == "/":
            return "search", None
        elif key in ("d", "m") and n:
            return ("download" if key == "d" else "mp3"), s.results[s.cursor]
        s.touch()


def search_flow(query, quality=None, player=None, thumbs=True, audio_only=False):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("Search mode needs an interactive terminal.")
    players = available_players(player)
    current = pick_default_player(players, player)
    quality = quality or DEFAULT_QUALITY
    try:
        "▀".encode(sys.stdout.encoding or "utf-8")
        encodable = True
    except (UnicodeEncodeError, LookupError):
        encodable = False
    use_thumbs = thumbs and HAS_PIL and encodable and "NO_COLOR" not in os.environ

    def new_session(q):
        s = SearchSession(q, quality, players, current, use_thumbs, audio_only)
        if thumbs and not use_thumbs:
            s.status = "Thumbnails off (install Pillow: pip install Pillow)" if not HAS_PIL else "Thumbnails off"
        if not players:
            s.status = "No media player found. Install VLC or mpv, or use -P /path/to/player"
        return s

    session = new_session(query)
    try:
        while True:
            with Terminal() as term:
                action, entry = browse(session, term)
            quality, current, audio_only = session.quality, session.player, session.audio_only
            if action == "quit":
                return 0
            if action == "search":
                text = input("Search YouTube (empty = back to the list): ").strip()
                if text:
                    session.stop()
                    session = new_session(text)
                continue
            try:
                print(f"\n{entry['title']}\n")
                if action == "download":
                    run(entry["url"], video_options(ask_quality(), False, None))
                else:
                    run(entry["url"], mp3_options(False, None))
            except KeyboardInterrupt:
                print("\nCancelled.")
            except Exception as e:
                print(f"\nError: {e}")
            input("\nPress Enter to go back to the list...")
    finally:
        session.stop()   # don't leave music playing after you quit


def play_first(query, quality, player, audio_only):
    """One-liner mode: search, take the top result, play it right here (Ctrl+C to stop)."""
    players = available_players(player)
    name = pick_default_player(players, player)
    exe = find_player(name) if name else None
    if not exe:
        sys.exit("No media player found. Install VLC or mpv, or use -P /path/to/player")
    print(f'Searching "{query}"...')
    try:
        opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
                "skip_download": True, "logger": QuietLogger()}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
            entries = [e for e in ((info or {}).get("entries") or []) if e and e.get("id")]
        if not entries:
            sys.exit("No results.")
        e = entries[0]
        url = e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
        shown = CONTROL_RE.sub(" ", e.get("title") or e["id"])
        print(f"Playing {'audio' if audio_only else 'video'} in {name}: {shown}")
        print("(Ctrl+C to stop)\n")
        dual = PLAYER_SPECS.get(name, {}).get("dual", False)
        title, video_url, audio_url = resolve_stream(url, quality or DEFAULT_QUALITY, dual, audio_only)
    except KeyboardInterrupt:
        return 130
    except Exception as ex:
        sys.exit(f"snagit: {short_error(ex)}")
    cmd = build_player_cmd(name, exe, title, video_url, audio_url, audio_only)
    # mpv is happy in the terminal; GUI players would just spam it with log lines
    quiet = {} if name == "mpv" else dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return subprocess.call(cmd, **quiet)
    except KeyboardInterrupt:
        return 0


def search_main(args):
    global VERBOSE, OUTPUT_DIR
    VERBOSE = args.verbose
    if not HAS_YTDLP:
        sys.exit("yt-dlp is required. Install it: pip install -U \"yt-dlp[default]\"")
    check_requirements(verbose=False)
    if args.output:
        OUTPUT_DIR = os.path.abspath(os.path.expanduser(args.output))
    query = " ".join(args.search).strip()
    if not query:
        sys.exit("snagit: the search text is empty")
    if args.first:
        return play_first(query, args.quality, args.player, args.audio)
    return search_flow(query, args.quality, args.player, not args.no_thumbs, args.audio)


def flow_search():
    query = ""
    while not query:
        query = input("Search YouTube: ").strip()
    print()
    search_flow(query)


# ---------- flows ----------

def flow_playlist():
    url = ask_link()
    quality = ask_quality()
    items = ask_range()
    run(url, video_options(quality, True, items))


def flow_single():
    url = ask_link()
    quality = ask_quality()
    run(url, video_options(quality, False, None))


def flow_mp3():
    kind = ask_choice("MP3 from:", [("single", "Single video"), ("playlist", "Playlist")])
    url = ask_link()
    if kind == "playlist":
        items = ask_range()
        run(url, mp3_options(True, items))
    else:
        run(url, mp3_options(False, None))


def interactive_main(verbose=None):
    global VERBOSE
    welcome()
    if verbose is None:
        style = ask_choice(
            "Output style:",
            [("clean", "Clean (just progress and video names)"),
             ("verbose", "Verbose (full yt-dlp messages)")],
        )
        VERBOSE = style == "verbose"
    else:
        VERBOSE = verbose
    while True:
        choice = ask_choice(
            "What do you want to snag?",
            [("playlist", "Playlist"), ("single", "Single video"), ("mp3", "MP3 (audio only)"),
             ("search", "Search YouTube & watch")],
        )
        try:
            {"playlist": flow_playlist, "single": flow_single, "mp3": flow_mp3,
             "search": flow_search}[choice]()
        except KeyboardInterrupt:
            print("\nCancelled.")
        except Exception as e:
            print(f"\nError: {e}")

        again = input("\nSnag something else? (y/n): ").strip().lower()
        if again != "y":
            print("\nThanks for using SnagIt. See you, Echo404 out ;)")
            print(f"Follow me on Twitter: {TWITTER}")
            break
        print()


# ---------- web interface (--web) ----------
# A small local web UI on top of everything above. Standard library only.
# Downloads are queued and run by ONE worker thread through the normal run(), so the
# clean progress output shows in the terminal exactly like the other modes.

WEB_PORT = 8642
WEB_PLAYLIST_PAGE = 100
WEB_LAN_TIMEOUT = 30                       # idle minutes before --lan turns itself off
WEB_TEST_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"   # 19-second video used by "Test"
AUDIO_EXTS = (".mp3", ".m4a", ".opus", ".ogg", ".oga", ".flac", ".wav", ".aac")
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4v")
MEDIA_EXTS = AUDIO_EXTS + VIDEO_EXTS
PARTIAL_RE = re.compile(r"\.f\d+\.\w+$|\.temp\.\w+$", re.I)   # yt-dlp's unfinished pieces
EXTRA_MIME = {".m4a": "audio/mp4", ".opus": "audio/ogg", ".mp3": "audio/mpeg", ".aac": "audio/aac",
              ".mkv": "video/x-matroska", ".webm": "video/webm", ".flac": "audio/flac"}
WEB_FILE = "snagit.html"   # the web interface lives in its own file
INDEX_HTML = b""            # filled in by load_web_page()
WEB_CSP = ""
QUIET_PATHS = ("/api/events", "/api/state")   # requests that don't count as "activity" for --lan-timeout

APP = None   # the WebApp instance, set by web_main()


# --- the web page (snagit.html): found, loaded, and locked down with a CSP built from its own hashes ---

def web_file_candidates():
    """Where to look for snagit.html: next to snagit.py first, then the per-user data folder."""
    here = os.path.dirname(os.path.realpath(__file__))
    if OS == "Windows":
        data = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "snagit")
    else:
        data = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "snagit")
    return [os.path.join(here, WEB_FILE), os.path.join(data, WEB_FILE)]


def build_csp(page):
    def hashes(tag):
        found = re.findall(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), page, re.S)
        return " ".join("'sha256-%s'" % base64.b64encode(hashlib.sha256(t.encode("utf-8")).digest()).decode()
                        for t in found) or "'none'"
    return ("default-src 'none'; script-src %s; style-src %s; img-src 'self' https://i.ytimg.com data:; "
            "media-src 'self' https: blob:; connect-src 'self'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'" % (hashes("script"), hashes("style")))


def load_web_page():
    global INDEX_HTML, WEB_CSP
    for path in web_file_candidates():
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        INDEX_HTML, WEB_CSP = raw, build_csp(raw.decode("utf-8"))
        return path
    return None



class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# --- small pure helpers (easy to test) ---

def compress_indices(nums):
    """[1,2,3,5,8] -> '1-3,5,8' (a yt-dlp playlist_items string)."""
    nums = sorted(set(int(n) for n in nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(out)


def safe_http_url(text):
    """Returns the text if it is a plain http(s) link, else None. Nothing else is ever accepted."""
    text = (text or "").strip()
    if not text or len(text) > 2000 or CONTROL_RE.search(text) or " " in text:
        return None
    try:
        p = urllib.parse.urlsplit(text)
        ok = p.scheme in ("http", "https") and bool(p.hostname)
    except ValueError:
        return None
    return text if ok else None


def classify_input(text):
    """What did the user type in the one box? Returns (kind, value):
    ('playlist', url) | ('video', url) | ('search', text)."""
    text = (text or "").strip()
    url = safe_http_url(text)
    if not url and re.match(r"^(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/\S+$", text, re.I):
        url = safe_http_url("https://" + text)
    if not url:
        return "search", text
    p = urllib.parse.urlsplit(url)
    qs = urllib.parse.parse_qs(p.query)
    host = (p.hostname or "").lower()
    is_yt = host == "youtu.be" or host.endswith(("youtube.com", "youtube-nocookie.com"))
    if "list" in qs or p.path.rstrip("/") == "/playlist":
        lid = (qs.get("list") or [""])[0]
        if is_yt and lid:
            return "playlist", "https://www.youtube.com/playlist?list=" + urllib.parse.quote(lid, safe="")
        return "playlist", url
    return "video", url


def lan_addresses():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))     # no packet is sent; just asks the OS which NIC it would use
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        ips += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.")]


def need_ytdlp():
    if not HAS_YTDLP:
        raise ApiError("yt-dlp isn't installed. Open the Check page and press Update yt-dlp.", 503)


def probe_opts(**extra):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "logger": QuietLogger()}
    js_name, js_path = find_js_runtime()
    if js_name:
        opts["js_runtimes"] = {js_name: {"path": js_path}}
    opts.update(extra)
    return opts


# ---------- download sizes: one video at every quality, and playlist totals ----------

SIZE_CACHE = {}                               # video url -> (time, result)
SIZE_TTL, SIZE_CACHE_MAX = 6 * 3600, 3000
SIZE_LOCK = threading.Lock()
SIZE_SLOTS = threading.BoundedSemaphore(3)    # at most 3 YouTube lookups at once, however many tabs ask
VCODEC_ORDER = ("av01", "vp09.02", "vp09", "vp9", "hev", "hvc", "avc", "h264", "vp8", "h263", "theora")


def format_bytes(f, duration):
    """(bytes, estimated?) for one yt-dlp format, or (None, True) when nothing is known."""
    if f.get("filesize"):
        return int(f["filesize"]), False
    if f.get("filesize_approx"):
        return int(f["filesize_approx"]), True
    rate = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0))      # kbit/s
    if rate and duration:
        return int(rate * 125 * duration), True
    return None, True


def pick_by_hand(formats, quality):
    """Stand-in for yt-dlp's own choice, only used if asking yt-dlp fails. Same idea as
    res:QUALITY then mp4: closest height first, then mp4, fps, codec and bitrate."""
    q = int(quality)
    rank = lambda c: next((i for i, p in enumerate(VCODEC_ORDER) if (c or "").lower().startswith(p)), len(VCODEC_ORDER))

    def res(f):
        h = f.get("height") or 0
        return min(h, f.get("width") or h)

    def key(f):
        r = res(f)
        return (r > q, r if r > q else -r, f.get("ext") != "mp4", -(f.get("fps") or 0),
                rank(f.get("vcodec")), -(f.get("tbr") or 0))
    vids = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    if not vids:
        return []
    best = min(vids, key=key)
    if best.get("acodec") not in (None, "none"):
        return [best]
    auds = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    if not auds:
        return [best]
    return [best, min(auds, key=lambda f: (f.get("ext") != "m4a", -(f.get("abr") or f.get("tbr") or 0)))]


def quality_size(info, formats, quality, duration):
    """What a download at this quality would be: {"b": bytes or None, "a": estimated?, "h": height}."""
    chosen = None
    try:    # let yt-dlp choose exactly like a real download would
        base = {k: v for k, v in info.items()
                if not k.startswith("__") and k not in ("requested_formats", "requested_downloads", "requested_subtitles")}
        with yt_dlp.YoutubeDL(probe_opts(**video_format(quality))) as ydl:
            done = ydl.process_ie_result(copy.deepcopy(base), download=False)
        chosen = done.get("requested_formats") or [done]
    except Exception:
        chosen = None
    if not chosen or not any(f.get("filesize") or f.get("filesize_approx") or f.get("tbr") or f.get("vbr")
                             for f in chosen):
        chosen = pick_by_hand(formats, quality) or chosen
    if not chosen:
        return {"b": None, "a": True, "h": None}
    parts = [format_bytes(f, duration) for f in chosen]
    total = None if any(b is None for b, _ in parts) else sum(b for b, _ in parts)
    height = next((f.get("height") for f in chosen if f.get("vcodec") not in (None, "none") and f.get("height")), None)
    return {"b": total, "a": any(a for _, a in parts), "h": height}


def video_sizes(url):
    """The size of one video at 360p, 480p, 720p, 1080p and as MP3. Nothing is downloaded."""
    need_ytdlp()
    with SIZE_LOCK:
        hit = SIZE_CACHE.get(url)
    if hit and time.time() - hit[0] < SIZE_TTL:
        return hit[1]
    with SIZE_SLOTS:
        try:
            with yt_dlp.YoutubeDL(probe_opts(noplaylist=True, ignore_no_formats_error=True)) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            raise ApiError(short_error(e), 502)
        if not info or not info.get("id"):
            raise ApiError("Couldn't read that video.", 502)
        if info.get("live_status") in ("is_live", "is_upcoming"):
            raise ApiError("Live streams don't have a fixed size.", 422)
        duration = info.get("duration")
        formats = [f for f in info.get("formats") or [] if f.get("format_id")]
        sizes = {q: quality_size(info, formats, q, duration) for q in QUALITIES}
    sizes["mp3"] = {"b": int(duration * MP3_KBPS * 125) if duration else None, "a": True, "h": None}
    result = {"id": info["id"], "title": CONTROL_RE.sub(" ", info.get("title") or info["id"]),
              "duration": duration, "sizes": sizes}
    with SIZE_LOCK:
        SIZE_CACHE[url] = (time.time(), result)
        if len(SIZE_CACHE) > SIZE_CACHE_MAX:
            for old in sorted(SIZE_CACHE, key=lambda k: SIZE_CACHE[k][0])[:SIZE_CACHE_MAX // 10]:
                del SIZE_CACHE[old]
    return result


def expand_range(text):
    """'1-3,8' -> 1, 2, 3, 8"""
    for part in text.split(","):
        a, _, b = part.partition("-")
        yield from range(int(a), int(b or a) + 1)


def sizes_main(args):
    """snagit URL --sizes: print what a download would take, without downloading anything."""
    if not HAS_YTDLP:
        sys.exit("yt-dlp is required. Install it: pip install -U \"yt-dlp[default]\"")
    url = args.url
    if not url.startswith("http"):
        sys.exit(f"snagit: '{url}' doesn't look like a valid link")
    show = lambda r: "n/a" if r["b"] is None else ("~" if r["a"] else " ") + fmt_size(r["b"])
    label = lambda q, r: ("MP3" if q == "mp3" else f"{q}p") + (f" (closest: {r['h']}p)" if r["h"] and str(r["h"]) != q and q != "mp3" else "")
    if not args.playlist:
        if args.range:
            print("Note: -r/--range only applies with -p/--playlist, ignoring it.\n")
        try:
            r = video_sizes(url)
        except ApiError as e:
            sys.exit(f"snagit: {e}")
        print(f"{r['title']}  ({fmt_duration(r['duration'])})")
        for q, v in r["sizes"].items():
            print(f"  {label(q, v):<22}{show(v):>11}")
        return 0

    opts = probe_opts(extract_flat=True, ignoreerrors=True)
    if args.range:
        opts["playlist_items"] = args.range
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = list((info or {}).get("entries") or [])
    if not entries:
        sys.exit("snagit: couldn't read that playlist (private, deleted, or not a playlist).")
    pick = "mp3" if args.audio else (args.quality or DEFAULT_QUALITY)
    pick_label = "MP3" if pick == "mp3" else f"{pick}p"
    print(f"{info.get('title') or 'Playlist'}: {len(entries)} videos, sizes at {pick_label}\n")
    sums, est, known, failed = {q: 0 for q in (*QUALITIES, "mp3")}, {}, 0, 0
    for i, e in zip(expand_range(args.range) if args.range else iter(range(1, len(entries) + 1)), entries):
        if not e or not e.get("id"):
            continue
        title = CONTROL_RE.sub(" ", e.get("title") or e["id"])
        head = f"[{i}] {title[:58]:<58} "
        try:
            r = video_sizes(f"https://www.youtube.com/watch?v={e['id']}")
        except ApiError as err:
            failed += 1
            print(head + f"n/a ({err})")
            continue
        print(head + f"{show(r['sizes'][pick]):>11}", flush=True)
        known += 1
        for q, v in r["sizes"].items():
            if v["b"] is not None:
                sums[q] += v["b"]
                est[q] = est.get(q, False) or v["a"]
    print(f"\nTotal for {known} video{'s' if known != 1 else ''}" + (f" ({failed} couldn't be sized)" if failed else ""))
    for q, v in sums.items():
        print(f"  {'MP3' if q == 'mp3' else q + 'p':<22}{('~' if est.get(q) else ' ') + fmt_size(v):>11}")
    return 0


def web_search(query, offset):
    """Same yt-dlp extract_flat search SearchSession uses, 10 more results at a time."""
    need_ytdlp()
    s = SearchSession(query, DEFAULT_QUALITY, [], None, False)
    want = min(offset + SEARCH_PAGE, SEARCH_MAX)
    s._fetch(want)                                  # runs synchronously and fills s.results
    if s.status.startswith("Search failed"):
        raise ApiError(s.status, 502)
    items = s.results[offset:want]
    return {"items": items, "more": len(s.results) >= want and want < SEARCH_MAX}


def web_playlist(url, start):
    need_ytdlp()
    end = start + WEB_PLAYLIST_PAGE - 1
    opts = probe_opts(extract_flat=True, ignoreerrors=True, playlist_items=f"{start}-{end}")
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ApiError("Couldn't read that playlist (private, deleted, or not a playlist).", 502)
    entries = list(info.get("entries") or [])
    rows = []
    for i, e in enumerate(entries):
        if not e or not e.get("id"):
            continue
        rows.append({"index": start + i, "id": e["id"],
                     "title": CONTROL_RE.sub(" ", e.get("title") or e["id"]),
                     "duration": e.get("duration"),
                     "channel": CONTROL_RE.sub(" ", e.get("channel") or e.get("uploader") or "")})
    total = info.get("playlist_count") or info.get("n_entries")
    return {"url": url, "title": CONTROL_RE.sub(" ", info.get("title") or "Playlist"),
            "count": total, "items": rows, "has_more": len(entries) >= WEB_PLAYLIST_PAGE
            and (not total or start + len(entries) - 1 < total)}


def web_video(url):
    need_ytdlp()
    opts = probe_opts(noplaylist=True, ignore_no_formats_error=True, extract_flat="in_playlist")
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info or not info.get("id"):
        raise ApiError("Couldn't read that link.", 502)
    return {"id": info["id"], "title": CONTROL_RE.sub(" ", info.get("title") or info["id"]),
            "channel": CONTROL_RE.sub(" ", info.get("channel") or info.get("uploader") or ""),
            "duration": info.get("duration"), "views": info.get("view_count"),
            "live": info.get("live_status") in ("is_live", "is_upcoming"),
            "url": info.get("webpage_url") or url}


def web_lookup(text):
    kind, value = classify_input(text)
    if not value:
        raise ApiError("Type or paste something first.")
    if kind == "search":
        r = web_search(value, 0)
        return {"kind": "search", "query": value, **r}
    if kind == "playlist":
        return {"kind": "playlist", **web_playlist(value, 1)}
    return {"kind": "video", "item": web_video(value)}


def list_downloads():
    root, out = OUTPUT_DIR, []
    if not os.path.isdir(root):
        return out
    for dirpath, _, names in os.walk(root):
        for name in names:
            ext = os.path.splitext(name)[1].lower()
            if ext not in MEDIA_EXTS or PARTIAL_RE.search(name):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out.append({"path": rel, "name": name, "folder": os.path.dirname(rel), "size": st.st_size,
                        "mtime": int(st.st_mtime), "audio": ext in AUDIO_EXTS})
    out.sort(key=lambda f: -f["mtime"])
    return out[:3000]


def resolve_download_path(rel):
    """Maps a URL path under /files/ to a real file inside OUTPUT_DIR, or None (path traversal safe)."""
    rel = urllib.parse.unquote(rel)
    if not rel or "\x00" in rel or "\\" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") or ":" in p for p in parts):
        return None
    root = os.path.realpath(OUTPUT_DIR)
    full = os.path.realpath(os.path.join(root, *parts))
    try:
        if os.path.commonpath([root, full]) != root or full == root:
            return None
    except ValueError:
        return None
    if (not os.path.isfile(full) or os.path.splitext(full)[1].lower() not in MEDIA_EXTS
            or PARTIAL_RE.search(os.path.basename(full))):
        return None
    return full


def parse_byte_range(header, size):
    """None = no usable Range header (send everything); 'bad' = unsatisfiable; else (start, end)."""
    m = re.match(r"^\s*bytes=(\d*)-(\d*)\s*$", header or "")
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    a, b = m.groups()
    if a == "":
        n = int(b)
        if n == 0:
            return "bad"
        start, end = max(size - n, 0), size - 1
    else:
        start = int(a)
        end = min(int(b), size - 1) if b else size - 1
    if size == 0 or start >= size or start > end:
        return "bad"
    return start, end


def web_check_data(app):
    checks, js_name, has_ejs = requirement_checks()

    def first_line(cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=6, stdin=subprocess.DEVNULL)
            lines = (r.stdout or r.stderr).strip().splitlines()
            return lines[0].strip()[:70] if lines else ""
        except Exception:
            return ""

    detail = [""] * len(checks)
    if HAS_YTDLP:
        try:
            detail[0] = yt_dlp.version.__version__
        except Exception:
            pass
    if has_ejs:
        try:
            import importlib.metadata as md
            detail[1] = md.version("yt-dlp-ejs")
        except Exception:
            pass
    ff = shutil.which("ffmpeg")
    if ff:
        m = re.search(r"version\s+(\S+)", first_line([ff, "-version"]))
        detail[2] = m.group(1) if m else ""
    _, js_path = find_js_runtime()
    if js_path:
        detail[3] = first_line([js_path, "--version"])
    detail[4] = ", ".join(n for n in PLAYER_SPECS if find_player(n))
    if HAS_PIL:
        try:
            import PIL
            detail[5] = PIL.__version__
        except Exception:
            pass
    rows = [{"label": label, "ok": ok, "fix": fix, "detail": detail[i]}
            for i, (label, ok, fix) in enumerate(checks)]
    lan = None
    if app.lan:
        ip = app.lan_ips[0] if app.lan_ips else None
        hint = {"Windows": "Windows: choose Allow when the firewall asks about Python.",
                "Darwin": "macOS: choose Allow when asked about incoming connections."}.get(
                    OS, f"Linux: sudo ufw allow {app.port}")
        lan = {"on": app.lan_on, "address": f"http://{ip}:{app.port}/" if ip else None,
               "port": app.port, "firewall": hint}
    return {"checks": rows, "lan": lan, "python": platform.python_version(), "version": VERSION}


# --- jobs and the queue ---

class Job:
    def __init__(self, kind, label, url=None, quality=None, playlist=False, items=None, total=None, fn=None):
        self.id = 0
        self.kind, self.label, self.url = kind, label, url
        self.quality, self.playlist, self.items, self.total, self.fn = quality, playlist, items, total, fn
        self.status = "queued"          # queued | running | done | failed | cancelled
        self.cancel = False
        self.title, self.idx, self.n = "", None, total
        self.pct, self.speed, self.eta, self.phase = None, "", "", ""
        self.done, self.error, self.note = 0, "", ""
        self.videos, self.vmap, self.cur, self.failed = [], {}, None, 0   # one row per video, like the CLI
        self.bytes, self.streams = 0, {}   # bytes saved so far; per video, the size of each piece it downloaded

    def public(self):
        # while running, send every row; afterwards only the failures when the list is long
        rows = self.videos if self.status == "running" or len(self.videos) <= 100 else \
            [v for v in self.videos if v["s"] == "bad"]
        return {"videos": [[v["i"], v["t"], v["s"], v["e"], v.get("z")] for v in rows], "failed": self.failed,
                "bytes": self.bytes,
                "id": self.id, "kind": self.kind, "label": self.label, "quality": self.quality,
                "status": self.status, "title": self.title, "idx": self.idx, "n": self.n, "pct": self.pct,
                "speed": self.speed, "eta": self.eta, "phase": self.phase, "done": self.done,
                "error": self.error, "note": self.note}


class WebApp:
    def __init__(self, port, lan, lan_timeout, start_view="home"):
        self.port, self.lan, self.lan_on, self.lan_timeout = port, lan, lan, lan_timeout
        self.start_view = start_view
        self.token = secrets.token_urlsafe(24)
        self.pin = self.new_pin()
        self.lan_ips = lan_addresses() if lan else []
        self.allowed_hosts = {"localhost", "127.0.0.1", "[::1]"}
        if lan:
            name = socket.gethostname().lower()
            self.allowed_hosts |= set(self.lan_ips) | {name, name + ".local"}
        self.lock = threading.RLock()
        self.cond = threading.Condition()
        self.version, self.last_touch = 0, 0.0
        self.jobs, self.next_id, self.q, self.current = [], 1, queue.Queue(), None
        self.paired, self.pending, self.approvals = set(), {}, queue.Queue()
        self.fails, self.global_fails = {}, []
        self.last_lan = time.time()
        self.audio_proc = None
        self.stopping = False

    # -- security --

    @staticmethod
    def new_pin():
        return f"{secrets.randbelow(10 ** 6):06d}"

    def token_ok(self, value):
        return bool(value) and hmac.compare_digest(value.encode("utf-8", "ignore"), self.token.encode())

    def host_ok(self, header):
        """Only our own names are accepted, which blocks DNS-rebinding (evil.com pointing at 127.0.0.1)."""
        header = (header or "").strip().lower()
        if header.startswith("["):
            host, _, rest = header[1:].partition("]")
            host, port = "[" + host + "]", rest.lstrip(":")
        else:
            host, _, port = header.partition(":")
        return host in self.allowed_hosts and port == str(self.port)

    def origin_ok(self, origin):
        try:
            p = urllib.parse.urlsplit(origin)
        except ValueError:
            return False
        return p.scheme == "http" and self.host_ok(p.netloc)

    def is_paired(self, dev):
        return bool(dev) and dev in self.paired

    # -- live updates --

    def touch(self, soon=False):
        now = time.time()
        if soon and now - self.last_touch < 0.25:
            return
        self.last_touch = now
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def snapshot(self):
        with self.lock:
            jobs = [j.public() for j in self.jobs]
        return json.dumps({"jobs": jobs, "lan_on": self.lan_on}).encode()

    # -- queue --

    def add_job(self, job):
        with self.lock:
            job.id, self.next_id = self.next_id, self.next_id + 1
            self.jobs.append(job)
            finished = [j for j in self.jobs if j.status in ("done", "failed", "cancelled")]
            for j in finished[:-40]:
                self.jobs.remove(j)
        self.q.put(job)
        self.touch()
        return job.id

    def cancel_queued(self, jid):
        with self.lock:
            for j in self.jobs:
                if j.id == jid and j.status == "queued":
                    j.status, j.cancel = "cancelled", True
        self.touch()

    def worker(self):
        while True:
            job = self.q.get()
            if job.status != "queued":
                continue
            job.status = "running"
            self.current = job
            self.touch()
            try:
                code = self.run_download(job) if job.kind == "download" else job.fn(job)
                job.status = "done" if not code else "failed"
                if code and not job.error:
                    job.error = "Something failed - check the terminal for details."
            except KeyboardInterrupt:
                job.status = "cancelled"
                print("\n[web] Job cancelled.")
            except Exception as e:
                job.status, job.error = "failed", short_error(e)
                print(f"\n[web] Error: {job.error}")
            finally:
                job.pct = None
                self.current = None
                self.touch()

    def run_download(self, job):
        if job.quality == "mp3":
            opts = mp3_options(job.playlist, job.items)
        else:
            opts = video_options(job.quality, job.playlist, job.items)
        print(f"\n[web] Job {job.id}: {job.label}")
        return run(job.url, opts, tap=self.make_tap(job))

    @staticmethod
    def saved_size(path, pieces):
        """Size of a finished file: the file itself, else the sum of what was downloaded for it."""
        try:
            if path and os.path.isfile(path):
                return os.path.getsize(path)
        except OSError:
            pass
        return sum((pieces or {}).values()) or None

    def make_tap(self, job):
        """Mirrors what the terminal shows onto the web page (and honors Ctrl+C / cancel)."""
        def row(state=None, msg=""):
            v = job.vmap.get(job.cur)
            if v is not None:
                if state:
                    v["s"], v["e"] = state, msg[:200]
            return v

        def tap(kind, d):
            if job.cancel:
                raise KeyboardInterrupt
            if kind == "begin":
                key = d.get("id") or d.get("title")
                with self.lock:
                    job.cur = key
                    v = job.vmap.get(key)
                    if v is None:
                        v = {"i": d.get("playlist_index"), "t": str(d.get("title") or key)[:120], "s": "run", "e": ""}
                        job.vmap[key] = v
                        job.videos.append(v)
                    else:
                        if v["s"] == "bad":
                            job.failed -= 1
                        v["s"], v["e"] = "run", ""
                    job.title, job.idx = v["t"], v["i"] or job.idx
                    job.n = d.get("n_entries") or d.get("playlist_count") or job.total or job.n
                    job.pct, job.speed, job.eta, job.phase = 0, "", "", "starting"
                self.touch()
                return
            if kind == "saved":
                size = self.saved_size((d or {}).get("path"), job.streams.pop(job.cur, None))
                with self.lock:
                    job.done += 1
                    v = row("ok")
                    if size:
                        job.bytes += size
                        if v is not None:
                            v["z"] = size
                    job.pct, job.phase = 100, "saved"
                self.touch()
                return
            if kind == "error":
                with self.lock:
                    v = job.vmap.get(job.cur)
                    if v is not None and v["s"] != "bad":
                        job.failed += 1
                    row("bad", d)
                    job.pct, job.phase = None, "failed"
                self.touch()
                return
            if kind == "post":
                if d.get("postprocessor") == "MoveFiles" and d.get("status") == "finished":
                    if VERBOSE:   # without the clean output there are no "saved" events
                        job.done, job.pct, job.phase = job.done + 1, 100, "saved"
                        job.bytes += self.saved_size((d.get("info_dict") or {}).get("filepath"), None) or 0
                        self.touch()
                elif d.get("status") == "started":
                    job.phase = "converting"
                    self.touch(soon=True)
                return
            if kind != "progress" or d.get("status") not in ("downloading", "finished"):
                return
            info = d.get("info_dict") or {}
            if not job.title:
                job.title = info.get("title") or job.title
            job.idx = info.get("playlist_index") or job.idx
            job.n = info.get("n_entries") or info.get("playlist_count") or job.total or job.n
            if d["status"] == "finished":
                job.phase = "processing"
                # remember each piece's size, for files that were already there and so never get moved
                job.streams.setdefault(job.cur, {})[d.get("filename")] = d.get("total_bytes") or d.get("downloaded_bytes") or 0
            else:
                got = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                frac = got / total if total else None
                if frac is None and d.get("fragment_count"):
                    frac = (d.get("fragment_index") or 0) / d["fragment_count"]
                job.pct = round(min(max(frac, 0.0), 1.0) * 100, 1) if frac is not None else None
                job.speed = f"{fmt_size(d['speed'])}/s" if d.get("speed") else ""
                job.eta = fmt_eta(d["eta"]) if d.get("eta") is not None else ""
                job.phase = "downloading"
            self.touch(soon=True)
        return tap

    def add_task(self, label, fn):
        return self.add_job(Job("task", label, fn=fn))

    # -- LAN: pairing, approval, auto-off --

    def try_pin(self, ip, pin):
        """Returns (ok, message, retry_seconds). Wrong PINs are rate limited per device and overall."""
        now = time.time()
        with self.lock:
            rec = self.fails.setdefault(ip, [0, 0.0])
            if now < rec[1]:
                return False, "Too many wrong PINs. Wait a bit and try again.", int(rec[1] - now)
            if hmac.compare_digest(str(pin).encode("utf-8", "ignore"), self.pin.encode()):
                rec[0] = 0
                return True, "", 0
            rec[0] += 1
            if rec[0] >= 5:
                rec[0], rec[1] = 0, now + 300
            self.global_fails = [t for t in self.global_fails if now - t < 600] + [now]
            if len(self.global_fails) >= 10:          # someone is guessing: new PIN, old guesses are useless
                self.global_fails = []
                self.pin = self.new_pin()
                print(f"\n[lan] Several wrong PINs in a row. New PIN: {self.pin}")
            return False, "Wrong PIN.", 0

    def request_approval(self, ip):
        rid = secrets.token_urlsafe(12)
        req = {"ip": ip, "state": "waiting", "t": time.time()}
        with self.lock:
            self.pending[rid] = req
        self.approvals.put(req)
        return rid

    def approver(self):
        """Asks in the terminal, one device at a time."""
        while True:
            req = self.approvals.get()
            if req["state"] != "waiting" or time.time() - req["t"] > 120 or not self.lan_on:
                req["state"] = "denied"
                continue
            print(f"\n{req['ip']} wants to connect. Allow? [y/N] ", end="", flush=True)
            try:
                ans = input().strip().lower()
            except (EOFError, OSError):
                ans = "n"
            if req["state"] == "waiting":
                req["state"] = "allowed" if ans in ("y", "yes") else "denied"
            print(f"[lan] {req['ip']}: {'allowed' if req['state'] == 'allowed' else 'denied'}")

    def approval_status(self, rid, ip):
        with self.lock:
            req = self.pending.get(rid)
            if not req or req["ip"] != ip:
                return None, None
            if req["state"] == "waiting" and time.time() - req["t"] > 120:
                req["state"] = "denied"
            state = req["state"]
            if state == "allowed":
                dev = secrets.token_urlsafe(24)
                self.paired.add(dev)
                self.last_lan = time.time()
                del self.pending[rid]
                return state, dev
            if state == "denied":
                del self.pending[rid]
            return state, None

    def watchdog(self):
        while not self.stopping:
            time.sleep(15)
            if self.lan_on and self.lan_timeout > 0 and time.time() - self.last_lan > self.lan_timeout * 60:
                self.lan_on = False
                self.paired.clear()
                print(f"\n[lan] No activity for {self.lan_timeout} minutes: LAN access is now OFF. "
                      "Restart with --lan to turn it on again.")
                self.touch()

    # -- desktop player --

    def stop_audio(self):
        proc, self.audio_proc = self.audio_proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


# --- the HTTP handler ---

class WebHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SnagIt"
    sys_version = ""
    timeout = 120

    def log_message(self, *args):
        pass

    def is_local_client(self):
        ip = self.client_address[0]
        return ip in ("127.0.0.1", "::1") or ip.startswith("::ffff:127.")

    def do_GET(self): self._handle()
    def do_HEAD(self): self._handle()
    def do_POST(self): self._handle()

    # -- responses --

    def _send(self, code, body, ctype, extra=(), cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", WEB_CSP)
        if code >= 400:
            self.send_header("Connection", "close")
            self.close_connection = True
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _text(self, code, msg):
        self._send(code, msg.encode(), "text/plain; charset=utf-8")

    def _json(self, obj, code=200, extra=()):
        self._send(code, json.dumps(obj).encode(), "application/json", extra)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > 1_000_000:
            raise ApiError("Bad request size", 413)
        raw = self.rfile.read(n) if n else b""
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            raise ApiError("Invalid JSON")
        if not isinstance(data, dict):
            raise ApiError("Invalid JSON")
        return data

    # -- the gate: host, origin, token, LAN pairing --

    def _handle(self):
        app = APP
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path, method = parsed.path, self.command
            self.local = self.is_local_client()
            if not app.host_ok(self.headers.get("Host", "")):
                return self._text(403, "Blocked: unexpected Host header.")
            origin = self.headers.get("Origin")
            if origin is not None and not app.origin_ok(origin):
                return self._text(403, "Blocked: cross-site request.")
            if method == "POST":
                if origin is None and self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
                    return self._text(403, "Blocked: cross-site request.")
                if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
                    return self._text(415, "Expected JSON.")
            if not self.local and not app.lan_on:
                return self._text(403, "LAN access is off.")

            qs = urllib.parse.parse_qs(parsed.query)
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                pass
            cookie = lambda name: cookies[name].value if name in cookies else ""
            tq = (qs.get("t") or [""])[0]
            if tq and app.token_ok(tq):
                if method == "GET" and path in ("/", "/check"):     # set the cookie, then hide the token
                    rest = urllib.parse.urlencode([(k, v) for k in qs if k != "t" for v in qs[k]])
                    self.send_response(302)
                    self.send_header("Location", path + ("?" + rest if rest else ""))
                    self.send_header("Set-Cookie", f"snagit_t={app.token}; Path=/; HttpOnly; SameSite=Strict")
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.end_headers()
                    return
            elif not app.token_ok(cookie("snagit_t")):
                return self._text(403, "Missing or wrong token. Open the link printed in the terminal.")

            if not self.local:
                if not app.is_paired(cookie("snagit_d")):
                    return self._unpaired(method, path, qs)
                if path not in QUIET_PATHS:
                    app.last_lan = time.time()
            self._route(method, path, qs)
        except ApiError as e:
            self._json({"error": str(e)}, e.code)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            try:
                self._json({"error": short_error(e)}, 500)
            except OSError:
                self.close_connection = True

    def _unpaired(self, method, path, qs):
        app = APP
        ip = self.client_address[0]
        if method == "GET" and path in ("/", "/check"):
            return self._send(200, INDEX_HTML, "text/html; charset=utf-8")   # the page shows its own PIN screen
        if method == "POST" and path == "/pair":
            data = self._body()
            ok, msg, wait = app.try_pin(ip, data.get("pin", ""))
            if not ok:
                return self._json({"error": msg, "retry": wait}, 429 if wait else 403)
            return self._json({"pending": app.request_approval(ip)})
        if method == "GET" and path == "/pair/status":
            state, dev = app.approval_status((qs.get("id") or [""])[0], ip)
            extra = ()
            if dev:
                extra = [("Set-Cookie", f"snagit_d={dev}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000")]
            return self._json({"state": state or "denied"}, 200, extra)
        self._json({"error": "This device isn't paired yet."}, 401)

    # -- routes --

    def _route(self, method, path, qs):
        app = APP
        arg = lambda name, default="": (qs.get(name) or [default])[0]
        if method in ("GET", "HEAD"):
            if path in ("/", "/check"):
                return self._send(200, INDEX_HTML, "text/html; charset=utf-8")
            if path.startswith("/files/"):
                return self._file(path[len("/files/"):], arg("dl") == "1")
            if path == "/api/events":
                return self._events()
            if path == "/api/state":
                cfg = load_config()
                players = available_players()
                return self._json({
                    "version": VERSION, "local": self.local, "start_view": app.start_view,
                    "lan": {"enabled": app.lan, "on": app.lan_on},
                    "config": {"watch": cfg.get("web_watch", "browser"),
                               "player": pick_default_player(players), "players": players},
                    "qualities": list(QUALITIES), "default_quality": DEFAULT_QUALITY,
                    "output_dir": OUTPUT_DIR, "has_ytdlp": HAS_YTDLP})
            if path == "/api/lookup":
                return self._json(web_lookup(arg("q")))
            if path == "/api/search":
                q = arg("q").strip()
                if not q:
                    raise ApiError("Empty search")
                return self._json(web_search(q, max(0, min(int(arg("offset", "0") or 0), SEARCH_MAX))))
            if path == "/api/playlist":
                url = safe_http_url(arg("url"))
                if not url:
                    raise ApiError("Only http/https links are accepted.")
                return self._json(web_playlist(url, max(1, int(arg("start", "1") or 1))))
            if path == "/api/sizes":
                url = safe_http_url(arg("url"))
                if not url:
                    raise ApiError("Only http/https links are accepted.")
                return self._json(video_sizes(url))
            if path == "/api/downloads":
                return self._json({"files": list_downloads()})
            if path == "/api/check":
                return self._json(web_check_data(app))
        elif method == "POST":
            return self._post(path, self._body())
        self._text(404, "Not found")

    def _need_local(self):
        if not self.local:
            raise ApiError("This can only be done from the computer running SnagIt.", 403)

    def _post(self, path, d):
        app = APP
        if path == "/api/download":
            need_ytdlp()
            url = safe_http_url(d.get("url"))
            if not url:
                raise ApiError("Only http/https links are accepted.")
            quality = str(d.get("quality") or DEFAULT_QUALITY)
            if quality != "mp3" and quality not in QUALITIES:
                raise ApiError("Unknown quality.")
            label = CONTROL_RE.sub(" ", str(d.get("title") or url))[:120]
            playlist, items, total = d.get("kind") == "playlist", None, None
            if playlist and not d.get("all"):
                try:
                    nums = [int(n) for n in d.get("indices") or []]
                except (TypeError, ValueError):
                    raise ApiError("Bad selection.")
                if not nums or len(nums) > 50000 or min(nums) < 1:
                    raise ApiError("Nothing selected.")
                items = compress_indices(nums)
                total = len(set(nums))
                if not valid_range(items):
                    raise ApiError("Bad selection.")
                label = f"{label} ({total} selected)"
            elif playlist:
                label += " (all)"
            jid = app.add_job(Job("download", label, url, quality, playlist, items, total))
            return self._json({"id": jid})
        if path == "/api/cancel":
            app.cancel_queued(int(d.get("id") or 0))
            return self._json({"ok": True})
        if path == "/api/stream":
            need_ytdlp()
            url = safe_http_url(d.get("url"))
            if not url:
                raise ApiError("Only http/https links are accepted.")
            q = str(d.get("quality") or DEFAULT_QUALITY)
            title, video_url, _ = resolve_stream(url, q if q in QUALITIES else DEFAULT_QUALITY,
                                                 False, bool(d.get("audio")))
            return self._json({"title": title, "url": video_url})
        if path == "/api/play":
            self._need_local()
            need_ytdlp()
            url = safe_http_url(d.get("url"))
            if not url:
                raise ApiError("Only http/https links are accepted.")
            audio = bool(d.get("audio"))
            names = available_players()
            name = pick_default_player(names)
            exe = find_player(name) if name else None
            if not exe:
                raise ApiError("No media player found. Install VLC or mpv, or use the browser player.", 503)
            q = str(d.get("quality") or DEFAULT_QUALITY)
            dual = PLAYER_SPECS.get(name, {}).get("dual", False)
            title, video_url, audio_url = resolve_stream(url, q if q in QUALITIES else DEFAULT_QUALITY, dual, audio)
            if audio:
                app.stop_audio()
            proc = launch_detached(build_player_cmd(name, exe, title, video_url, audio_url, audio))
            if audio:
                app.audio_proc = proc
            return self._json({"ok": True, "player": name, "title": title})
        if path == "/api/config":
            self._need_local()
            cfg = load_config()
            if "watch" in d:
                if d["watch"] not in ("browser", "desktop"):
                    raise ApiError("Unknown setting.")
                cfg["web_watch"] = d["watch"]
            if "player" in d:
                if d["player"] not in available_players():
                    raise ApiError("That player isn't installed.")
                cfg["player"] = d["player"]
            save_config(cfg)
            return self._json({"ok": True})
        if path == "/api/action":
            self._need_local()
            name = d.get("name")
            if name == "update":
                return self._json({"id": app.add_task("Update yt-dlp", task_update_ytdlp)})
            if name == "deno":
                return self._json({"id": app.add_task("Install Deno", task_install_deno)})
            raise ApiError("Unknown action.")
        if path == "/api/test":
            need_ytdlp()
            t0 = time.time()
            try:
                title, _, _ = resolve_stream(WEB_TEST_URL, "360", False, False)
                return self._json({"ok": True, "title": title, "secs": round(time.time() - t0, 1)})
            except Exception as e:
                return self._json({"ok": False, "error": short_error(e)})
        self._text(404, "Not found")

    # -- server-sent events --

    def _events(self):
        app = APP
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", WEB_CSP)
        self.end_headers()
        self.close_connection = True
        last = -1
        try:
            while not app.stopping:
                with app.cond:
                    if app.version == last:
                        app.cond.wait(15)
                    ver = app.version
                if not self.local and not app.lan_on:
                    return
                if ver != last:
                    self.wfile.write(b"data: " + app.snapshot() + b"\n\n")
                    last = ver
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass

    # -- files (path-traversal safe, with Range so audio/video can seek) --

    def _file(self, rel, as_download):
        full = resolve_download_path(rel)
        if not full:
            return self._text(404, "Not found")
        size = os.path.getsize(full)
        ext = os.path.splitext(full)[1].lower()
        ctype = EXTRA_MIME.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        extra = [("Accept-Ranges", "bytes")]
        if as_download:
            name = os.path.basename(full)
            ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", name)
            extra.append(("Content-Disposition",
                          f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}"))
        rng = parse_byte_range(self.headers.get("Range"), size)
        if rng == "bad":
            return self._send(416, b"", ctype, extra + [("Content-Range", f"bytes */{size}")])
        code, start, end = (200, 0, size - 1) if rng is None else (206, rng[0], rng[1])
        if code == 206:
            extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
        length = max(end - start + 1, 0)
        self.send_response(code)
        for k, v in [("Content-Type", ctype), ("Content-Length", str(length)), ("Cache-Control", "private, no-cache"),
                     ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", "sandbox")] + extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD" or not length:
            return
        try:
            with open(full, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True


class WebServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# --- tasks that run in the terminal through the same queue ---

def task_update_ytdlp(job):
    print("\n[web] Updating yt-dlp...\n")
    code = subprocess.call([sys.executable, "-m", "pip", "install", "-U", "yt-dlp[default]"])
    if code == 0:
        job.note = "Updated. Restart snagit --web to use the new version."
        print("\n[web] yt-dlp updated. Restart snagit --web to use it.\n")
    return code


def task_install_deno(job):
    print("\n[web] Installing Deno...\n")
    offer_js_install(ask=False)          # same logic as the terminal menu, just without input()
    if find_js_runtime()[0]:
        return 0
    job.error = "Not detected yet. If the installer finished, open a new terminal and run snagit again."
    return 1


# --- starting everything ---

def print_lan_info(app):
    ip = app.lan_ips[0] if app.lan_ips else None
    print("  " + "=" * 60)
    print("  WARNING: LAN mode is ON. Anyone on this network can reach the page.")
    print("  They still need the link's token, the PIN, and your approval here.")
    print("  " + "=" * 60)
    if not ip:
        print("  Couldn't work out this computer's network address.\n")
        return
    url = f"http://{ip}:{app.port}/?t={app.token}"
    print(f"  Network: {url}")
    print(f"  PIN:     {app.pin}   (a new device enters this once)")
    print(f"  Auto-off after {app.lan_timeout} idle minutes." if app.lan_timeout > 0 else "  Auto-off is disabled.")
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass    # qrcode is optional (pip install qrcode); the address above works fine
    if not sys.stdin.isatty():
        print("  Note: no interactive terminal, so new devices can't be approved.")
    print()


def web_main(args):
    global VERBOSE, OUTPUT_DIR, APP
    VERBOSE = args.verbose
    if args.output:
        OUTPUT_DIR = os.path.abspath(os.path.expanduser(args.output))
    if not load_web_page():
        sys.exit(f"snagit: can't find {WEB_FILE} (the web interface). Put it next to snagit.py or in "
                 + os.path.dirname(web_file_candidates()[1]))
    if not HAS_YTDLP and not args.check:
        sys.exit("yt-dlp is required. Install it: pip install -U \"yt-dlp[default]\"  "
                 "(or run snagit --web --check to install it from the browser)")
    if HAS_YTDLP:
        check_requirements(verbose=False)
    port = args.port or WEB_PORT
    lan_timeout = WEB_LAN_TIMEOUT if args.lan_timeout is None else args.lan_timeout
    APP = app = WebApp(port, args.lan, lan_timeout, "check" if args.check else "home")
    try:
        httpd = WebServer(("0.0.0.0" if args.lan else "127.0.0.1", port), WebHandler)
    except OSError as e:
        sys.exit(f"snagit: can't use port {port} ({e.strerror or e}). Is SnagIt already running? Try --port N")

    threading.Thread(target=app.worker, daemon=True).start()
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    if args.lan:
        threading.Thread(target=app.approver, daemon=True).start()
        threading.Thread(target=app.watchdog, daemon=True).start()

    local_url = f"http://localhost:{port}/{'check' if args.check else ''}?t={app.token}"
    print(f"\n  SnagIt web {VERSION}")
    print(f"  Open:  {local_url}")
    print(f"  Saving to: {OUTPUT_DIR}")
    print("  Ctrl+C cancels the running download. Press it twice quickly (or when idle) to quit.\n")
    if args.lan:
        print_lan_info(app)
    if not args.no_open:
        try:
            webbrowser.open(local_url)
        except Exception:
            pass

    last_int = 0.0
    while True:
        try:
            time.sleep(0.5)
        except KeyboardInterrupt:
            now, cur = time.time(), app.current
            if cur is not None and now - last_int > 2:
                cur.cancel, last_int = True, now
                print("\n[web] Cancelling the current job... (Ctrl+C again within 2 seconds quits SnagIt)")
                app.touch()
                continue
            break
    print("\nStopping SnagIt web. Bye.")
    app.stopping = True
    app.stop_audio()
    httpd.shutdown()
    httpd.server_close()
    return 0


# ---------- command line (one-liner) mode ----------

def range_arg(text):
    text = text.replace(" ", "")
    if not valid_range(text):
        raise argparse.ArgumentTypeError(
            f"invalid range '{text}' (use something like 5-20 or 1-5,8,10-12)")
    return text


def build_parser():
    p = argparse.ArgumentParser(
        prog="snagit",
        description="SnagIt by Echo404: download YouTube videos, playlists or MP3s. "
                    "Run with no arguments for the interactive menu.",
        epilog="examples:\n"
               "  snagit URL -q 720              single video at 720p\n"
               "  snagit URL -p -q 1080 -r 1-5   first 5 videos of a playlist\n"
               "  snagit URL -a                  single video as MP3\n"
               "  snagit URL -a -p               whole playlist as MP3\n"
               "  snagit URL -p -v               playlist with full yt-dlp output\n"
               "  snagit URL --sizes             size of one video at every quality\n"
               "  snagit URL -p --sizes -q 1080  size of every playlist video at 1080p, plus totals\n"
               "  snagit -s lofi hip hop         search YouTube, browse results, watch\n"
               "  snagit -s lofi -P mpv -q 1080  same, using mpv at 1080p\n"
               "  snagit -s song name -a -f      play the top result as audio only, no list\n"
               "  snagit -s song name -a         browse results, Enter plays just the audio\n"
               "  snagit --web                   local web interface (paste a link or type a search)\n"
               "  snagit --web --check           web interface, straight to the requirements page\n"
               "  snagit --web --lan             also reachable from a phone on the same Wi-Fi\n\n"
               f"made by Echo404 - Twitter: {TWITTER}\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("url", nargs="?", help="video or playlist link (asked for if omitted)")
    p.add_argument("-q", "--quality", choices=QUALITIES, metavar="{" + ",".join(QUALITIES) + "}",
                   help=f"video quality in p (default: {DEFAULT_QUALITY})")
    p.add_argument("-p", "--playlist", action="store_true",
                   help="treat the link as a playlist (default: single video)")
    p.add_argument("-a", "--audio", action="store_true",
                   help="audio only, converted to MP3 (combine with -p for a playlist); "
                        "with -s: play audio only, no video")
    p.add_argument("-r", "--range", type=range_arg, metavar="RANGE",
                   help='playlist items to get, e.g. 1-5,8,10-12 (default: all; needs -p)')
    p.add_argument("-o", "--output", metavar="DIR",
                   help=f"output folder (default: {OUTPUT_DIR})")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="show full yt-dlp output (default: clean progress only)")
    p.add_argument("-s", "--search", nargs="+", metavar="TEXT",
                   help="search YouTube and browse the results (Enter = watch, d = download)")
    p.add_argument("-f", "--first", action="store_true",
                   help="with -s: skip the list and play the top result right away")
    p.add_argument("-P", "--player", metavar="NAME",
                   help="player for search mode: vlc, mpv, iina, ffplay, or any command/path "
                        "(default: last one used, else the first one found)")
    p.add_argument("-T", "--no-thumbs", action="store_true",
                   help="search mode: don't show thumbnails")
    p.add_argument("--sizes", action="store_true",
                   help="show the download size at every quality (a playlist: every video, plus totals) "
                        "without downloading anything; with -p, -r and -q/-a picking the per-video column")
    p.add_argument("-i", "--interactive", action="store_true",
                   help="force the interactive menu")
    p.add_argument("--web", action="store_true",
                   help=f"start the local web interface (http://localhost:{WEB_PORT}/)")
    p.add_argument("--port", type=int, metavar="N", help=f"with --web: fixed port (default: {WEB_PORT})")
    p.add_argument("--no-open", action="store_true", help="with --web: don't open the browser automatically")
    p.add_argument("--check", action="store_true", help="with --web: open straight to the requirements page")
    p.add_argument("--lan", action="store_true",
                   help="with --web: also listen on the local network (phone on the same Wi-Fi). "
                        "Needs a PIN and your approval for each device")
    p.add_argument("--lan-timeout", type=int, metavar="M",
                   help=f"with --lan: turn LAN access off after M idle minutes (default: {WEB_LAN_TIMEOUT}, 0 = never)")
    p.add_argument("-V", "--version", action="version", version=f"SnagIt {VERSION}")
    return p


def cli_main(args):
    global OUTPUT_DIR, VERBOSE
    VERBOSE = args.verbose
    if not HAS_YTDLP:
        sys.exit("yt-dlp is required. Install it: pip install -U \"yt-dlp[default]\"")
    check_requirements(verbose=False)

    if args.output:
        OUTPUT_DIR = os.path.abspath(os.path.expanduser(args.output))
    if args.range and not args.playlist:
        print("Note: -r/--range only applies with -p/--playlist, ignoring it.\n")
        args.range = None
    if args.audio and args.quality:
        print("Note: -q/--quality is ignored for audio (MP3).\n")

    url = args.url
    if url is None:
        url = ask_link()
    elif not url.startswith("http"):
        sys.exit(f"snagit: '{url}' doesn't look like a valid link")

    if args.audio:
        opts = mp3_options(args.playlist, args.range)
    else:
        opts = video_options(args.quality or DEFAULT_QUALITY, args.playlist, args.range)
    return run(url, opts)


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.first and args.search is None:
        parser.error("-f/--first needs -s/--search")
    web_only = [n for n, v in (("--port", args.port), ("--no-open", args.no_open), ("--check", args.check),
                               ("--lan", args.lan), ("--lan-timeout", args.lan_timeout)) if v]
    if web_only and not args.web:
        parser.error(f"{', '.join(web_only)} need --web")
    if args.lan_timeout is not None and not args.lan:
        parser.error("--lan-timeout needs --lan")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.lan_timeout is not None and args.lan_timeout < 0:
        parser.error("--lan-timeout can't be negative")
    if args.sizes:
        if args.web or args.search is not None or args.interactive:
            parser.error("--sizes can't be combined with --web, -s or -i")
        if not args.url:
            parser.error("--sizes needs a link")
        sys.exit(sizes_main(args))
    if args.web:
        if args.url or args.search is not None or args.interactive:
            parser.error("--web can't be combined with a link, -s or -i")
        sys.exit(web_main(args))
    if args.search is not None:
        sys.exit(search_main(args))
    if args.interactive or len(sys.argv) == 1:
        interactive_main(True if args.verbose else None)
    else:
        sys.exit(cli_main(args))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBye.")
        sys.exit(130)
