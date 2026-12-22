"""Server hop: joins public Fisch servers one after another until one has the event you want.

How a server is checked
  * Fisch's status icons (bottom-right, above "Level"): weather, server modifiers such as
    Mutation Surge, time of day, season. Hovering one shows its name in a tooltip - that's
    read for every icon, so the check doesn't depend on catching an announcement.
  * The announcement band at the top of the screen ("There is currently a Shiny Surge!",
    hunts, merchants...), read the whole time the server is being looked at.

How a hop works
  * The server list comes from Roblox's public games API (no login needed).
  * Roblox is closed, then the server is joined with Roblox's own link
    roblox://experiences/start?placeId=...&gameInstanceId=...
"""
import ctypes
import difflib
import glob
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes

import numpy as np

import fisch_macro as fm

user32, kernel32, gdi32 = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.gdi32
FISCH_PLACE = 16732694052

# What can be picked. Names as the game spells them in its tooltips / announcements.
EVENTS = {
    "Server modifiers": ["Mutation Surge", "Shiny Surge", "Night of the Fireflies", "Night of the Luminous",
                         "Day of the Luminous", "Alpha Anomaly", "Moonlit Mirage"],
    "Weather": ["Aurora Borealis", "Northstar Borealis", "Starfall", "Eclipse", "Rainbow", "Frost Moon",
                "Stormy", "Rain", "Foggy", "Windy", "Clear", "Tropical Squall", "Raging Squall",
                "Sovereign Surge", "Sovereign Storm", "Sovereign Reckoning", "Abyssal Alignment",
                "Celestial Congregation", "Evershifting Eclipse", "Lunar Eclipse", "Meteoric Outburst"],
    # announced as e.g. "Great White Shark has been spotted near Tidefall!" - only seen if it's
    # announced while the server is being looked at (they're timed, local events)
    "Hunts & spawns (if announced while looking)": [
        "Megalodon", "Phantom Megalodon", "Great White Shark", "Great Hammerhead Shark", "Whale Shark",
        "Apex", "Lucky Pool", "Sunken Chest", "Meteor", "Strange Whirlpool", "Travelling Merchant",
        "Fish Abundance", "Absolute Darkness", "Blizzard", "Blue Moon"],
    "Fischmas (event modes)": ["Ornament Rush"],
    "Time & season": ["Day", "Night", "Spring", "Summer", "Autumn", "Winter"],
}

# Quest-log lines name events too ("Assist with an Ornament Rush (0/1)") - never evidence
_QUEST = re.compile(r"\(\s*\d+\s*/\s*\d+\s*\)|^\s*(assist|complete|obtain|catch|deliver|show|return|gather|"
                    r"collect|find|help|talk|bring|reach|visit|fish up)\b", re.IGNORECASE)


# Where each kind of event shows: status-icon tooltips, announcements, or the quest panel
ICON_GROUPS = ("Server modifiers", "Weather", "Time & season")
ANNOUNCE_GROUPS = ("Hunts & spawns (if announced while looking)",)
QUEST_EVENTS = ("Ornament Rush",)
_LOCATION = re.compile(r"^\W*(?:north|south|east|west)(?:\s*-?\s*(?:east|west))?\s+of\b", re.IGNORECASE)


def kinds_needed(wanted):
    """Which checks the wanted events need: {"icons", "announce", "quest"}."""
    known = {ev: g for g, names in EVENTS.items() for ev in names}
    need = set()
    for ev in wanted:
        g = known.get(ev)
        if ev in QUEST_EVENTS:
            need |= {"quest", "announce"}
        elif g in ICON_GROUPS:
            need.add("icons")
        elif g in ANNOUNCE_GROUPS:
            need.add("announce")
        else:                                          # typed by hand: look everywhere
            need |= {"icons", "announce", "quest"}
    return need


def quest_panel_events(text, wanted):
    """Events running in this server according to the quest panel (top left). While an
    Ornament Rush is on, it gets its own entry there with the list of ornament locations
    ("West of ..."); the Fischmas quest line "Assist with an Ornament Rush (0/1)" is NOT it."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    hits = []
    for ev in wanted:
        e = _norm(ev)
        if e != "ornamentrush" and ev not in QUEST_EVENTS:
            continue
        title = any(e in _norm(l) and not re.search(r"assist|\(\s*\d+\s*/", l, re.IGNORECASE) for l in lines)
        locations = sum(1 for l in lines if _LOCATION.search(l))
        if title or (e == "ornamentrush" and locations >= 2):
            hits.append(ev)
    return hits


def event_lines(text):
    """OCR lines that could announce / show an event (quest-log lines dropped)."""
    return [l.strip() for l in text.splitlines() if l.strip() and not _QUEST.search(l)]


def _norm(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


def snap_event(title):
    """An OCR'd tooltip title -> the event's proper name when it's a known one."""
    t = _norm(title)
    best, score = None, 0.0
    for names in EVENTS.values():
        for ev in names:
            r = difflib.SequenceMatcher(None, t, _norm(ev)).ratio()
            if r > score:
                best, score = ev, r
    return best if score >= 0.8 else title


def match_title(title, wanted):
    """A tooltip's first line IS a name: it matches an event only as a whole (fuzzy), so
    "Rain" never matches "Rainbow" and "Night" never matches "Night of the Fireflies"."""
    t = _norm(title)
    hits = []
    for ev in wanted:
        e = _norm(ev)
        if e and t and (t == e or (len(e) >= 5 and difflib.SequenceMatcher(None, t, e).ratio() >= 0.86)):
            hits.append(ev)
    return hits


def match_text(text, wanted):
    """Announcements are sentences: an event (6+ letters) counts if its name is in there."""
    t = _norm(text)
    hits = []
    for ev in wanted:
        e = _norm(ev)
        if len(e) < 6:
            continue
        if e in t:
            hits.append(ev)
            continue
        n = len(e)
        for i in range(0, max(1, len(t) - n + 1)):
            if difflib.SequenceMatcher(None, t[i:i + n], e).ratio() >= 0.88:
                hits.append(ev)
                break
    return hits


# ------------------------------------------------------------------ Roblox -- #
def current_place(since=0.0):
    """(placeId, jobId) of the game the Roblox player joined last, from its own log files
    (only log files created after `since`, when given)."""
    folder = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Roblox", "logs")
    files = sorted((f for f in glob.glob(os.path.join(folder, "*.log"))
                    if "Player" in os.path.basename(f) and "Crash" not in f),
                   key=os.path.getmtime, reverse=True)
    if since:
        files = [f for f in files if os.path.getctime(f) >= since - 2]
    for f in files[:6]:
        try:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                joins = re.findall(r"Joining game '([0-9a-f-]{36})' place (\d+)", fh.read())
        except OSError:
            continue
        if joins:
            return int(joins[-1][1]), joins[-1][0]
    return None, None


def fetch_servers(place, cursor=None, tries=4, sleep=time.sleep):
    """One page (up to 100) of public servers: ([{id, playing, maxPlayers, ping}], next cursor)."""
    url = (f"https://games.roblox.com/v1/games/{int(place)}/servers/Public"
           f"?sortOrder=Desc&excludeFullGames=true&limit=100")
    if cursor:
        url += "&cursor=" + urllib.request.quote(cursor)
    req = urllib.request.Request(url, headers={"User-Agent": "FischMacro", "Accept": "application/json"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.load(r)
            return d.get("data") or [], d.get("nextPageCursor")
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < tries - 1:          # rate limited: back off
                sleep(8 * (i + 1))
                continue
            raise
    return [], None


class Visited:
    """Servers already joined - kept on disk so no server is joined twice, even across
    runs. Entries are forgotten after `hours` (a server's events change over time)."""

    def __init__(self, path, place, hours=6.0):
        self.path, self.place, self.ttl = path, str(place), hours * 3600
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        now = time.time()
        self.all = {p: {j: t for j, t in d.items() if now - t < self.ttl} for p, d in data.items()
                    if isinstance(d, dict)}
        self.ids = self.all.setdefault(self.place, {})

    def __contains__(self, job):
        return job in self.ids

    def __len__(self):
        return len(self.ids)

    def add(self, job):
        if job and job not in self.ids:
            self.ids[job] = time.time()
            try:
                with open(self.path, "w", encoding="utf-8") as f:
                    json.dump(self.all, f)
            except OSError:
                pass


def join(place, job):
    os.startfile(f"roblox://experiences/start?placeId={int(place)}&gameInstanceId={job}")


def roblox_pids():
    """Process ids of every running Roblox player."""
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq RobloxPlayerBeta.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
    except Exception:
        out = ""
    pids = set()
    for row in out.splitlines():
        parts = row.strip().strip('"').split('","')
        if len(parts) > 1 and parts[0].lower() == "robloxplayerbeta.exe" and parts[1].isdigit():
            pids.add(int(parts[1]))
    h = fm.find_roblox()
    if h:
        pids.add(fm._pid_of(h))
    return pids


def close_roblox(grace=1.5, timeout=8.0):
    """Closes Roblox and makes sure its processes are gone (a new join waits for them)."""
    import subprocess
    h = fm.find_roblox()
    if h:
        user32.PostMessageW(h, 0x0010, 0, 0)              # WM_CLOSE: the polite way first
    end = time.time() + grace
    while time.time() < end and roblox_pids():
        time.sleep(0.2)
    for pid in roblox_pids():
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=10,
                       creationflags=0x08000000)
    end = time.time() + timeout
    while time.time() < end:
        if not roblox_pids():
            return True
        time.sleep(0.25)
    return False


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def capture_window(h):
    """The game's client area as RGB, even when other windows are on top of it."""
    rc = wintypes.RECT()
    user32.GetClientRect(h, ctypes.byref(rc))
    w, hh = rc.right, rc.bottom
    if w < 100 or hh < 100:
        return None
    hdc = user32.GetDC(h)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, hh)
    gdi32.SelectObject(mdc, bmp)
    try:
        user32.PrintWindow(h, mdc, 3)                     # client only + full DirectX content
        bi = _BIH()
        bi.biSize, bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = ctypes.sizeof(_BIH), w, -hh, 1, 32
        buf = ctypes.create_string_buffer(w * hh * 4)
        gdi32.GetDIBits(mdc, bmp, 0, hh, buf, ctypes.byref(bi), 0)
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(h, hdc)
    return np.frombuffer(buf, np.uint8).reshape(hh, w, 4)[:, :, 2::-1].copy()


def status_icons(img):
    """x centres (client px) of the status icons above "Level" in the bottom-right corner,
    and the row they sit on. Falls back to evenly spaced spots if they can't be separated
    (bright snow behind them)."""
    H, W = img.shape[:2]
    y0, y1, x0 = int(H * 0.872), int(H * 0.918), int(W * 0.80)
    band = img[y0:y1, x0:].astype(np.int16)
    white = band.min(axis=2) > 215
    green = (band[..., 1] > 170) & (band[..., 1] - band[..., 0] > 60) & (band[..., 1] - band[..., 2] > 15)
    m = white | green
    rows = m.mean(axis=1)
    if rows.max() > 0:
        r = np.flatnonzero(rows > 0.3 * rows.max())
        cy = y0 + int((r[0] + r[-1]) / 2)
    else:
        cy = int(H * 0.899)
    cols = m.sum(axis=0) >= 3
    xs, run_start, gap = [], None, 0
    for i, c in enumerate(np.r_[cols, False]):
        if c:
            run_start = i if run_start is None else run_start
            gap = 0
        elif run_start is not None:
            gap += 1
            if gap > 7 or i == len(cols):
                a, b = run_start, i - gap
                if 10 <= b - a + 1 <= 75:
                    xs.append(x0 + (a + b) // 2)
                run_start, gap = None, 0
    if not (2 <= len(xs) <= 10) or m.mean() > 0.35:
        step = max(18, int(W * 0.0094))
        xs = list(range(W - int(W * 0.02), W - int(W * 0.14), -step))
    return xs, cy


def ocr(img):
    import fisch_catch
    return fisch_catch.ocr(img)


# ---------------------------------------------------------------- hopper -- #
class Hopper:
    """Runs in its own thread. log(msg); on_status(text) for the app's status line."""

    def __init__(self, cfg, log, on_status=None, on_found=None):
        self.cfg, self.log = cfg, log
        self.on_status = on_status or (lambda s: None)
        self.on_found = on_found or (lambda ev, job: None)
        self._stop = threading.Event()
        self.thread = None
        self.visited = set()
        self.need = None
        self.found = None
        self._pages, self._cursor, self._listed_at = [], None, 0.0

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    def _sleep(self, s):
        if self._stop.wait(s):
            raise fm.Stopped

    # -- main loop ------------------------------------------------------------ #
    def _run(self):
        wanted = [e for e in self.cfg.get("hop_events", []) if e.strip()]
        try:
            if not wanted:
                self.log("Server hop: pick at least one event first.")
                return
            place, job = current_place()
            if self.cfg.get("hop_place") == "fisch" or not place:
                place = FISCH_PLACE
            self.visited = Visited(os.path.join(fm.HERE, "hop_visited.json"), place)
            self.need = kinds_needed(wanted)
            if job:
                self.visited.add(job)
            self.log(f"Server hop: looking for {', '.join(wanted)} (place {place}; "
                     f"{len(self.visited)} servers already visited in the last 6 h are skipped).")
            max_hops = int(self.cfg.get("hop_max", 50))
            # the server we're in right now might already have it
            h = fm.find_roblox()
            if h and self._check_server(wanted, job or "current", self._quest_text(h)):
                return
            for n in range(1, max_hops + 1):
                srv = self._next_server(place)
                if not srv:
                    self.log("Server hop: no more public servers to try - stopping.")
                    return
                self.visited.add(srv["id"])
                self.on_status(f"Hop {n}/{max_hops}: joining a server ({srv.get('playing', '?')}/"
                               f"{srv.get('maxPlayers', '?')} players)")
                t0 = time.time()
                close_roblox()
                old = roblox_pids()                       # anything left over is not the new game
                join(place, srv["id"])
                quest = self._wait_hud(old)
                if quest is None:
                    continue
                real = current_place(since=t0)[1]
                if real and real != srv["id"]:
                    self.visited.add(real)                # Roblox put us somewhere else
                self.log(f"Hop {n}: server {(real or srv['id'])[:8]} "
                         f"({srv.get('playing', '?')}/{srv.get('maxPlayers', '?')} players), "
                         f"loaded in {time.time() - t0:.0f}s")
                if self._check_server(wanted, real or srv["id"], quest):
                    return
            self.log(f"Server hop: {max_hops} servers checked, none had it - stopping.")
        except fm.Stopped:
            self.log("Server hop stopped.")
        except Exception as e:
            self.log(f"Server hop error: {e!r}")
        finally:
            if not self.found:
                self.on_status("Stopped")

    def _next_server(self, place):
        """A random never-visited public server with at least 2 free slots."""
        for _ in range(8):
            if time.time() - self._listed_at > 900:           # list is 15 min old: start over
                self._pages, self._cursor, self._listed_at = [], None, time.time()
                data, self._cursor = fetch_servers(place, None, sleep=self._sleep)
                self._pages += data
            fresh = [s for s in self._pages if s.get("id") not in self.visited
                     and s.get("playing", 0) <= s.get("maxPlayers", 99) - 2]
            if fresh:
                return random.choice(fresh[:40])
            if not self._cursor:
                if time.time() - self._listed_at > 60:
                    self._listed_at = 0.0                     # re-list once, new servers may exist
                    continue
                return None
            self._sleep(1.0)
            data, self._cursor = fetch_servers(place, self._cursor, sleep=self._sleep)
            self._pages += data
        return None

    def _quest_text(self, h, img=None):
        img = capture_window(h) if img is None else img
        if img is None:
            return ""
        H, W = img.shape[:2]
        return ocr(img[:int(H * 0.75), :int(W * 0.33)])

    def _wait_hud(self, old_pids=(), timeout=120.0):
        """Waits for the NEW game window and Fisch's HUD (pressing a key on Fisch's title
        screen). Returns the quest panel's text as
        soon as the HUD is up (that's all an Ornament Rush check needs), None if it never
        loads or Roblox shows a join error."""
        end, polls = time.time() + timeout, 0
        while time.time() < end:
            self._sleep(0.8)
            h = fm.find_roblox()
            if not h or fm._pid_of(h) in old_pids:
                continue                                      # not the new game yet
            img = capture_window(h)
            if img is None or float(img[::16, ::16].std()) < 4:
                continue                                      # black / blank while starting
            polls += 1
            H, W = img.shape[:2]
            quest = self._quest_text(h, img)
            quest_up = sum(1 for l in quest.splitlines() if len(l.strip()) > 6) >= 3
            corner = "" if quest_up else ocr(img[int(H * 0.88):int(H * 0.99), int(W * 0.80):])
            if quest_up or re.search(r"level\s*\d", corner, re.IGNORECASE):
                if "Ornament Rush" not in QUEST_EVENTS or "quest" not in self.need:
                    return quest
                self._sleep(1.2)                              # event entries can arrive a moment later
                return self._quest_text(h) or quest
            centre = ocr(img[int(H * 0.25):int(H * 0.75), int(W * 0.25):int(W * 0.75)]).lower()
            if "any key" in centre or "to continue" in centre:
                # Fisch's title screen ("press any key to continue") waits for a key
                pid = fm._pid_of(h)
                fm.INPUT_GUARD["hwnd"], fm.INPUT_GUARD["pid"] = h, pid
                if not fm.roblox_in_front(pid):
                    fm.activate_window(h)
                    self._sleep(0.3)
                fm.press_key("space")
                self._sleep(0.5)
                continue
            if polls % 3 == 0:
                if any(k in centre for k in ("error code", "disconnected", "server is full", "teleport failed",
                                             "restricted", "kicked")):
                    self.log("   couldn't join (" + centre.replace("\n", " ")[:60] + ") - next server")
                    return None
        self.log("   the game didn't finish loading - next server")
        return None

    def _check_server(self, wanted, job, quest=""):
        """Quest panel, announcements and (if needed) every status icon's tooltip."""
        self.on_status("Checking this server's events")
        h = fm.find_roblox()
        if not h:
            return False
        seen, found = [], []
        need = getattr(self, "need", None) or kinds_needed(wanted)
        if "quest" in need:
            found += quest_panel_events(quest, wanted)
            if found:
                seen.append(f"{found[0]} in the quest list")
        if not found and "announce" in need:
            found += self._read_announcements(h, wanted, seen)
        if not found and "icons" in need:
            found += self._read_icons(h, wanted, seen)
        if not found and need - {"icons"}:
            found += self._read_screen(h, wanted, seen)
        if not found and ANNOUNCE_GROUPS[0] in [g for g, n in EVENTS.items() if set(n) & set(wanted)]:
            # hunts only show while they're announced: watch the top of the screen a while
            look_until = time.time() + float(self.cfg.get("hop_look_seconds", 8))
            while not found and time.time() < look_until:
                self._sleep(1.0)
                found += self._read_announcements(h, wanted, seen)
        shown = ", ".join(dict.fromkeys(seen)) or "nothing matching"
        if found:
            ev = found[0]
            self.found = (ev, job)
            self.log(f"EVENT FOUND: {ev}  (server {job[:8]}; seen: {shown})")
            self.on_status(f"Found {ev}!")
            self._alert()
            self.on_found(ev, job)
            return True
        self.log(f"   no - seen: {shown}")
        return False

    def _read_announcements(self, h, wanted, seen):
        img = capture_window(h)
        if img is None:
            return []
        H, W = img.shape[:2]
        lines = event_lines(ocr(img[int(H * 0.02):int(H * 0.20), int(W * 0.18):int(W * 0.82)]))
        for line in lines:
            if (re.search(r"currently|appeared|spotted|started|has begun|surge|hunt|rush|ornament|santa",
                          line, re.IGNORECASE)
                    and line[:60] not in seen):
                seen.append(line[:60])
        return match_text("\n".join(lines), wanted)

    def _read_screen(self, h, wanted, seen):
        """The whole game view once: event timers / lists / markers can be anywhere."""
        img = capture_window(h)
        if img is None:
            return []
        lines = event_lines(ocr(img))
        hits = []
        for line in lines:
            got = match_text(line, wanted)
            if got:
                hits += got
                if line[:60] not in seen:
                    seen.append(line[:60])
        return hits

    def _hover_tip(self, h, x, cy, H, W):
        """Hovers one icon slot and returns its tooltip lines ([] if no tooltip)."""
        p = wintypes.POINT(int(x) - 3, int(cy))
        user32.ClientToScreen(h, ctypes.byref(p))
        user32.SetCursorPos(p.x, p.y)
        for _ in range(5):                                    # real movement: Roblox shows the tooltip
            fm._mouse(fm.MOUSEEVENTF_MOVE, 1, 0)
            time.sleep(0.04)
        for wait in (0.6, 0.6):                               # a freshly joined server can lag
            self._sleep(wait)
            img = capture_window(h)
            if img is None:
                continue
            # the tooltip sits just above the icons, right-aligned to the cursor - read only
            # that narrow box (wider picks up other on-screen text on the same lines)
            tip = img[max(0, cy - int(H * 0.09)):cy - int(H * 0.012),
                      max(0, int(x) - int(W * 0.14)):min(W, int(x) + int(W * 0.025))]
            lines = [re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9)!%]+$", "", l) for l in ocr(tip).splitlines()]
            lines = [l for l in lines if len(l) >= 3]
            if lines:
                return lines
        return []

    def _read_icons(self, h, wanted, seen):
        """Hovers every status icon slot (needs Roblox in front) and reads the tooltips.
        The icons are evenly spaced from the right edge, whatever their colour, so each
        slot is hovered by position until two empty slots in a row (past the last icon)."""
        img = capture_window(h)
        if img is None:
            return []
        H, W = img.shape[:2]
        _, cy = status_icons(img)
        if abs(cy - H * 0.899) > H * 0.02:
            cy = int(H * 0.899)
        s = H / 1369.0                                        # Roblox's UI scales with the window height
        pid = fm._pid_of(h)
        fm.INPUT_GUARD["hwnd"], fm.INPUT_GUARD["pid"] = h, pid
        found, titles = [], []
        for attempt in range(4):
            # Mouse moves only reach Roblox while it's the active window; and right after
            # joining, Fisch's own UI can take a few seconds before tooltips work - retry.
            if not fm.roblox_in_front(pid):
                fm.activate_window(h)
                self._sleep(0.6)
            front = fm.roblox_in_front(pid)
            got = self._icon_pass(h, cy, H, W, s, wanted, titles, found, seen)
            self.diag = f"icon pass {attempt + 1}: Roblox in front={front}, tooltips read={got}"
            if got:
                break
            self._sleep(2.5)
        # park the cursor in the middle of the game, off the HUD
        p = wintypes.POINT(W // 2, int(H * 0.38))
        user32.ClientToScreen(h, ctypes.byref(p))
        user32.SetCursorPos(p.x, p.y)
        return found

    def _icon_pass(self, h, cy, H, W, s, wanted, titles, found, seen):
        got, empty = 0, 0
        for k in range(10):
            x = int(W - s * (43 + 52.3 * k))
            lines = self._hover_tip(h, x, cy, H, W)
            if not lines:
                empty += 1
                if empty >= 2:
                    break
                continue
            empty = 0
            got += 1
            title = lines[0]
            if any(difflib.SequenceMatcher(None, _norm(title), t).ratio() >= 0.8 for t in titles):
                continue                                      # same icon read twice
            titles.append(_norm(title))
            hits = match_title(title, wanted) or match_text("\n".join(lines[:2]), wanted)
            seen.append(snap_event(title))
            found += hits
        return got

    def _alert(self):
        try:
            import winsound
            for _ in range(3):
                winsound.MessageBeep(0x40)
                time.sleep(0.35)
        except Exception:
            pass
        h = fm.find_roblox()
        if h:
            class FLASHWINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                            ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
            fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), h, 0x3 | 0xC, 0, 0)   # flash until focused
            user32.FlashWindowEx(ctypes.byref(fi))
