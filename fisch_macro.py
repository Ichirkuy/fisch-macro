"""
Fisch auto-fishing engine (screen reading + simulated input only).

Loop:  CAST (hold left click)  ->  SHAKE (navigation-mode Enter spam, or click the
shake button by color)  ->  REEL (keep your bar over the fish by holding/releasing
left click)  ->  repeat.

The desktop app (fisch_macro_app.py) drives this module.
"""

import ctypes
import json
import re
import os
import sys
import threading
import time
from collections import deque
from ctypes import wintypes

import numpy as np
import mss
import mss.tools

import fisch_mechanics as mech
import fisch_precise
import fisch_reel

MSS = getattr(mss, "MSS", None) or mss.mss

# Config lives next to the .exe when packaged, next to the script otherwise.
HERE = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
SHOT_PATH = os.path.join(HERE, "calibration_shot.png")

DEFAULTS = {
    "reel_region": None,        # [left, top, right, bottom] screen pixels of the reel track
    "bar_color": None,          # RGB of your (white-ish) controllable bar
    "fish_color": None,         # RGB of the fish marker
    "color_tolerance": 20,      # per channel
    "fish_tolerance": 22,       # per channel for the fish marker (kept tight: track is purple-ish too)
    "min_bar_width": 12,        # px of bar color needed to count as "reeling"

    "cast_hold": 0.3,           # seconds to hold click when casting (0.25 s is the shortest that casts reliably)
    "after_cast_wait": 0.1,

    "shake_mode": "click",      # "click" (mouse - safe) or "navigation" (\\ + Enter)
    "nav_toggle_key": "backslash",
    "shake_interval": 0.12,
    "shake_timeout": 25.0,
    "shake_color": None,        # RGB of shake button (click mode only)
    "shake_tolerance": 20,

    "control_lead": 0.12,       # seconds of velocity look-ahead for the reel bar
    "bar_lost_timeout": 1.2,    # seconds without the bar = catch finished
    "after_catch_wait": 0.0,    # recast right away
    "deadzone": 2,              # px of hysteresis so the click doesn't flicker
    "auto_invert": False,       # detect & follow inverted controls (Dreambreaker, Ancient Idol)
    "tap_on_fish": False,       # rapid-tap while the fish is in the bar (Requiem)
    "overdrive": "auto",        # "off" | "auto" (engages on small bars / fast fish) | "always"
    "overdrive_latency": 0.02,  # starting guess for input lag; Overdrive learns the real value

    "catch_region": None,       # where the catch popup text appears (None = whole screen)
    "catch_read_time": 2.5,     # seconds spent reading the popup after each catch
    "goals": [],                # "fish until" goals, see fisch_catch.py
    "auto_calibrate": True,     # find the reel on screen automatically (no clicks)
    "auto_equip": True,         # equip the rod (hotbar key) if it isn't in hand
    "equip_key": "1",           # the rod's hotbar slot
}

# Settings that each rod profile can override. Screen layout (reel_region) and the
# shake button color stay global; bar/fish colors are per rod because some rods
# recolor the reel bar.
PROFILE_KEYS = [
    "bar_color", "fish_color", "color_tolerance", "min_bar_width",
    "cast_hold", "after_cast_wait", "shake_mode", "shake_interval", "shake_timeout",
    "control_lead", "deadzone", "bar_lost_timeout", "after_catch_wait",
    "auto_invert", "tap_on_fish", "mech", "reel_region", "overdrive",
]

# Rod tags (from rods.json) that the macro can't fully play by itself.
UNSUPPORTED_TAGS = {
    "alt_minigame_rhythm": "uses a rhythm minigame instead of the reel bar",
    "bar_moves_vertically": "its bar moves vertically",
    "dual_minigame": "runs two minigames at once",
    "choice_popup": "shows a pick-a-fish popup on every hook",
}
PARTIAL_TAGS = {
    "special_action_key": "its Special Action (Shift/RMB) mechanic isn't used",
    "hold_charge_meter": "its charge-meter bonus isn't timed",
    "timed_input": "timed bonus inputs aren't attempted",
    "zone_select": "zone/sign selection isn't attempted",
    "dodge_hazard": "hazards aren't dodged",
    "timed_avoid": "timed dodges aren't attempted",
    "avoid_fish": "it can't tell the good fish from the bad one - calibrate fish color on the WHITE fish",
    "reverse_progress": "reverse-progress states aren't handled perfectly",
    "hold_mechanic": "its hold/squeeze mechanic isn't used",
    "centre_zone": "centre-zone bonuses aren't aimed for",
    "chaotic_minigame": "random gimmicks can break detection",
    "fail_condition": "wrong-zone penalties aren't avoided",
    "manual_activation": "its manual ability isn't activated",
    "avoid_key_Q": "never press Q with this rod (the macro doesn't)",
}


def rod_support(rod):
    """Returns ("full"|"special"|"partial"|"unsupported", [reasons]).

    "special" = the rod has a mechanics recipe (fisch_mechanics.RECIPES)."""
    recipe = mech.RECIPES.get(rod.get("name", ""))
    if recipe:
        return ("special" if recipe["steps"] else "full"), [recipe["summary"]]
    tags = rod.get("macro_tags", [])
    bad = [UNSUPPORTED_TAGS[t] for t in tags if t in UNSUPPORTED_TAGS]
    if bad:
        return "unsupported", bad
    part = [PARTIAL_TAGS[t] for t in tags if t in PARTIAL_TAGS]
    return ("partial", part) if part else ("full", [])

# --------------------------------------------------------------------------- #
# Rod database + profiles
# --------------------------------------------------------------------------- #
BUNDLE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def load_rods():
    """rods.json next to the exe wins (so it can be updated), else the bundled copy."""
    for d in (HERE, BUNDLE_DIR):
        path = os.path.join(d, "rods.json")
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                return {r["name"]: r for r in data.get("rods", [])}
            except (OSError, ValueError, KeyError):
                pass
    return {}


def _num(v, default=0.0):
    return v if isinstance(v, (int, float)) else default


def suggest_profile(rod):
    """Turns a rod's stats into starting macro settings.

    - Control widens/shrinks your reel bar: small bars need more look-ahead and a
      lower minimum width to be detected; big bars can be lazier.
    - Lure speed changes how long the bite takes, so the shake timeout scales.
    - Rods with special minigame notes get a slightly bigger tolerance (recolors).
    """
    control = _num(rod.get("control"))
    lure = _num(rod.get("lure_speed"))
    res = _num(rod.get("resilience"))
    tags = set(rod.get("macro_tags", []))

    # Bar is ~30% of the track at Control 0, +10% per +0.1 Control.
    lead = 0.13 - control * 0.2
    if res < 0:                       # low resilience = fish jumps more often
        lead += min(-res, 100) / 1000
    if tags & {"bar_speed_changes", "fast_reel", "bar_physics_changes", "fish_speed_changes"}:
        lead += 0.04
    p = {
        "control_lead": round(min(max(lead, 0.04), 0.3), 2),
        "min_bar_width": 6 if control < 0 else (10 if control < 0.2 else 14),
        "deadzone": 1 if control < 0.1 else (2 if control < 0.3 else 4),
        # Bite time scales with (1 - lure/100); shakes shorten it further.
        "shake_timeout": float(round(min(max(35 * (1 - min(lure, 60) / 100), 15), 60))),
        "auto_invert": bool(tags & {"inverted_controls", "state_changes", "chaotic_minigame"}),
        "tap_on_fish": "tap_spam_reward" in tags,
    }
    if tags & {"random_control", "control_changes", "temporary_bar_shrink", "low_control", "control_cap"}:
        p["min_bar_width"] = 5        # bar can get tiny mid-reel
    if tags & {"bar_color_change", "ui_shake", "screen_dim", "inverted_controls"}:
        p["color_tolerance"] = 35     # bar look changes mid-reel
    elif rod.get("macro_notes"):
        p["color_tolerance"] = 25
    recipe = mech.RECIPES.get(rod.get("name", ""))
    if recipe:
        p.update(recipe.get("profile", {}))
        p["mech"] = mech.recipe_template(rod["name"])
        if not recipe["steps"]:
            p["mech"]["_ready"] = True
    return p


def effective_config(cfg, rod_name=None):
    """Global settings with the rod's profile overrides on top."""
    eff = {k: v for k, v in cfg.items() if k != "profiles"}
    rod_name = rod_name if rod_name is not None else cfg.get("active_rod")
    prof = cfg.get("profiles", {}).get(rod_name or "", {})
    for k in PROFILE_KEYS:
        if prof.get(k) is not None:
            eff[k] = prof[k]
    return eff

# --------------------------------------------------------------------------- #
# Win32 input (SendInput with scan codes - Roblox accepts these)
# --------------------------------------------------------------------------- #
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, not scaled
except Exception:
    user32.SetProcessDPIAware()

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0002, 0x0008
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
KEYEVENTF_EXTENDEDKEY = 0x0001
SCANCODES = {"enter": 0x1C, "backslash": 0x2B, "shift": 0x2A, "comma": 0x33, "period": 0x34,
             ",": 0x33, ".": 0x34, "space": 0x39,
             # extended keys (arrows) are marked with 0xE0 in the high byte
             "left": 0xE04B, "up": 0xE048, "down": 0xE050, "right": 0xE04D}
SCANCODES.update(zip("qwertyuiop", range(0x10, 0x1A)))
SCANCODES.update(zip("asdfghjkl", range(0x1E, 0x27)))
SCANCODES.update(zip("zxcvbnm", range(0x2C, 0x33)))
SCANCODES.update(zip("1234567890", range(0x02, 0x0C)))     # number row (hotbar slots)
VK_F7, VK_F8 = 0x76, 0x77


# While the macro runs, input is only sent while Roblox is the active window - a
# click or key must never land in another program (e.g. the macro's own window).
INPUT_GUARD = {"hwnd": None, "pid": None}
MOUSEEVENTF_RIGHTUP = 0x0010


def _pid_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def roblox_in_front(pid):
    """Is any window of the Roblox process the active one? (Its window can be re-created -
    fullscreen toggle, reconnect - so the exact handle isn't a reliable test.)"""
    fg = user32.GetForegroundWindow()
    return bool(fg) and bool(pid) and _pid_of(fg) == pid


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def user_idle_seconds():
    """Seconds since the last keyboard/mouse input on this PC."""
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def activate_window(hwnd):
    """Brings a window to the front even when our process isn't the active one (F8 pressed
    while another program had focus): Windows only lets the foreground process switch
    windows, so briefly attach to its input queue and tap ALT, then switch."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                                   # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    if user32.GetForegroundWindow() == hwnd:
        return True
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    me = kernel32.GetCurrentThreadId()
    attached = bool(fg_tid) and fg_tid != me and user32.AttachThreadInput(me, fg_tid, True)
    try:
        user32.keybd_event(0x12, 0, 0, 0)                            # ALT down/up unlocks the switch
        user32.keybd_event(0x12, 0, 2, 0)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_tid, False)
    time.sleep(0.2)
    return user32.GetForegroundWindow() == hwnd


def _send(inp):
    pid = INPUT_GUARD["pid"]
    if pid and not roblox_in_front(pid):
        releases = (inp.type == INPUT_MOUSE and inp.u.mi.dwFlags & (MOUSEEVENTF_LEFTUP | MOUSEEVENTF_RIGHTUP)) or \
                   (inp.type == INPUT_KEYBOARD and inp.u.ki.dwFlags & KEYEVENTF_KEYUP)
        if not releases:                     # button/key releases always go out (nothing stays held)
            return
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


_WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def find_roblox():
    """Handle of the visible Roblox game window, or None."""
    found = []

    def cb(h, _):
        n = user32.GetWindowTextLengthW(h)
        if n and user32.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            if buf.value.strip() == "Roblox":
                found.append(h)
        return True
    user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return found[0] if found else None


user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND


def _root_at(x, y):
    h = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    return user32.GetAncestor(h, 2) if h else None          # GA_ROOT


def _mouse(flags, dx=0, dy=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    _send(inp)


_HELD = {"left": False}


def mouse_down():
    _HELD["left"] = True
    _mouse(MOUSEEVENTF_LEFTDOWN)


def mouse_up():
    # Only release what WE pressed: a stray "button up" lands on whatever is under the
    # cursor (e.g. the macro's own Start/Stop button, which fires on release).
    if not _HELD["left"]:
        return
    _HELD["left"] = False
    _mouse(MOUSEEVENTF_LEFTUP)


def click_at(x, y):
    user32.SetCursorPos(int(x), int(y))
    _mouse(MOUSEEVENTF_MOVE, 1, 0)  # nudge so Roblox registers the hover
    time.sleep(0.02)
    mouse_down()
    time.sleep(0.03)
    mouse_up()


def _key(name, up):
    sc = SCANCODES[name.lower()]
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
    if sc > 0xFF:
        flags |= KEYEVENTF_EXTENDEDKEY
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.u.ki = KEYBDINPUT(0, sc & 0xFF, flags, 0, 0)
    _send(inp)


def press_key(name, hold=0.02):
    _key(name, False)
    time.sleep(hold)
    _key(name, True)
    time.sleep(0.01)


def right_click():
    _mouse(MOUSEEVENTF_RIGHTDOWN)
    time.sleep(0.03)
    _mouse(MOUSEEVENTF_RIGHTUP)


def both_clicks():
    _mouse(MOUSEEVENTF_RIGHTDOWN)
    _mouse(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.08)
    _mouse(MOUSEEVENTF_LEFTUP)
    _mouse(MOUSEEVENTF_RIGHTUP)
    time.sleep(0.1)


class HotkeyWatcher:
    """Edge-detects global key presses (works while Roblox has focus)."""

    def __init__(self):
        self.down = {}

    def pressed(self, vk):
        is_down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
        was_down = self.down.get(vk, False)
        self.down[vk] = is_down
        return is_down and not was_down


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg.update(json.load(f))
        except (OSError, ValueError):
            pass
    if not cfg.get("timing_v2"):
        # one-time: shorter waits around each cast (old defaults were 1.0 s / 2.0 s)
        if cfg.get("after_cast_wait") == 1.0:
            cfg["after_cast_wait"] = DEFAULTS["after_cast_wait"]
        if cfg.get("after_catch_wait") == 2.0:
            cfg["after_catch_wait"] = DEFAULTS["after_catch_wait"]
        cfg["timing_v2"] = True
    if not cfg.get("timing_v3"):
        # one-time: recast immediately after a catch (previous defaults 1.2 s / 0.5 s)
        if cfg.get("after_catch_wait") in (1.2, 2.0):
            cfg["after_catch_wait"] = DEFAULTS["after_catch_wait"]
        if cfg.get("after_cast_wait") in (0.5, 1.0):
            cfg["after_cast_wait"] = DEFAULTS["after_cast_wait"]
        cfg["timing_v3"] = True
    if not cfg.get("timing_v4"):
        # one-time: skip the cast power minigame - a short click casts right away
        if cfg.get("cast_hold") == 1.0:
            cfg["cast_hold"] = DEFAULTS["cast_hold"]
        for prof in cfg.get("profiles", {}).values():
            if prof.get("cast_hold") == 1.0:
                prof["cast_hold"] = DEFAULTS["cast_hold"]
        cfg["timing_v4"] = True
    return cfg


def save_config(cfg):
    keep = {k: v for k, v in cfg.items() if not k.startswith("_")}   # "_" keys are live runtime state
    with open(CONFIG_PATH, "w") as f:
        json.dump(keep, f, indent=2)


# --------------------------------------------------------------------------- #
# Vision
# --------------------------------------------------------------------------- #
def grab(sct, region):
    """region = [l, t, r, b] -> RGB uint8 array."""
    l, t, r, b = region
    img = np.asarray(sct.grab({"left": l, "top": t, "width": r - l, "height": b - t}))
    return img[:, :, 2::-1]  # BGRA -> RGB


def color_mask(img, rgb, tol):
    diff = np.abs(img.astype(np.int16) - np.array(rgb, dtype=np.int16))
    return np.all(diff <= tol, axis=2)


def longest_run(cols):
    best, start = None, None
    for i, v in enumerate(list(cols) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i - 1)
            start = None
    return best


def biggest_cluster(counts, gap=6):
    """Column clusters of a per-column hit count -> (start, end) of the strongest, or None.

    Uses the strongest cluster instead of a median, so scenery that happens to share
    the fish's colour elsewhere in the box can't drag the fish position around."""
    idx = np.nonzero(counts)[0]
    if idx.size == 0:
        return None
    splits = np.nonzero(np.diff(idx) > gap)[0] + 1
    best, best_w = None, -1
    for grp in np.split(idx, splits):
        w = counts[grp].sum()
        if w > best_w:
            best, best_w = (int(grp[0]), int(grp[-1])), w
    return best


def _bridge(mask, max_gap):
    idx = np.nonzero(mask)[0]
    if idx.size >= 2:
        d = np.diff(idx)
        for i in np.nonzero((d > 1) & (d <= max_gap))[0]:
            mask[idx[i]:idx[i + 1]] = True
    return mask


def read_reel(img, cfg):
    """Returns (bar_left, bar_right, fish_x) in region pixels; parts may be None."""
    return read_reel_ex(img, cfg)[:3]


class BarTracker:
    """Rebuilds a bar edge hidden under the fish icon from the bar's known width.

    When the fish sits on the bar's edge you can't see where the bar ends; without
    this the measured centre jumps by up to half the icon width (40+ px), which
    looks like the bar teleporting and wrecks Overdrive's physics learning."""

    def __init__(self):
        self.widths = deque(maxlen=5)      # short memory: some rods shrink the bar mid-reel

    def update(self, l, r, amb):
        if l is None:
            return l, r
        if amb is None:
            self.widths.append(r - l)
            return l, r
        if len(self.widths) < 3:
            return l, r
        w = float(np.median(self.widths))
        if amb == "left":
            return r - w, r
        if amb == "right":
            return l, l + w
        return l, r


def reel_state(cfg, img):
    """Per-screen-layout memory for the structural reader (span, levels, offset)."""
    key = (img.shape[1], tuple(cfg["bar_band"]))
    st = cfg.get("_v3")
    if not isinstance(st, dict) or st.get("key") != key:
        st = {"key": key}
        mem = cfg.get("reel_memory")
        mk = mem.get("key") if isinstance(mem, dict) else None
        if mk and len(mk) == 2 and (int(mk[0]), tuple(int(v) for v in mk[1])) == key:
            # what earlier sessions learned about this reel: protects from the first cast on
            for k in ("trk", "bar", "bw", "line_fish"):
                if k in mem:
                    st[k] = mem[k]
            if mem.get("span"):
                st["span"] = tuple(mem["span"])
                st["spans"] = [st["span"]] * 6
        cfg["_v3"] = st
    return st


def reel_memory(cfg):
    """Learned reel facts worth keeping between sessions (JSON-safe), or None."""
    st = cfg.get("_v3")
    if not isinstance(st, dict) or "trk" not in st or not st.get("span"):
        return None
    return {"key": [int(st["key"][0]), [int(v) for v in st["key"][1]]],
            "trk": round(float(st["trk"]), 1), "bar": round(float(st["bar"]), 1),
            "bw": round(float(st.get("bw") or 0), 1), "span": [int(v) for v in st["span"]],
            "line_fish": bool(st.get("line_fish"))}


def read_reel_ex(img, cfg):
    """(bar_left, bar_right, fish_x, hidden_edge).

    With a calibrated band the structural reader decides where the bar is (it
    doesn't care what colours the bar/track/scenery are). A fish drawn as a dark
    line is found there too; other fish icons fall back to colour / shape."""
    if not cfg.get("bar_band"):
        return _read_reel_old(img, cfg)
    st = reel_state(cfg, img)
    l, r, fish, amb = fisch_reel.read_reel_v3(img, cfg, st)
    st["present"] = l is not None
    if l is None:
        return None, None, fish, None
    st["line_fish"] = fish is not None or st.get("line_fish", False)
    if fish is None:
        dy = st.get("dy", 0)
        c2 = dict(cfg, bar_band=[cfg["bar_band"][0] + dy, cfg["bar_band"][1] + dy])
        if cfg.get("fish_color") is not None:
            cl = biggest_cluster(color_mask(img[::2], cfg["fish_color"],
                                            cfg.get("fish_tolerance", cfg["color_tolerance"])).sum(axis=0))
            fish = (cl[0] + cl[1]) / 2 if cl else None
        if fish is None:
            fish = _fish_by_shape(img, c2, c2["bar_band"], (l, r))
    return l, r, fish, amb


def _read_reel_old(img, cfg):
    """Like read_reel, plus which bar edge (if any) is hidden under the fish icon.

    Two bar detectors:
      * brightness band (calibrated "bar_band"/"bar_v"): Fisch's control bar is a
        rainbow GRADIENT, so a single colour can't describe it - but it is always far
        brighter than the dark track. Only the track's own rows are used, so the
        progress bar and scenery below/above don't count.
      * single colour (older calibrations).
    """
    tol = cfg["color_tolerance"]
    band = cfg.get("bar_band")
    if band:
        V = img[band[0]:band[1]].max(axis=2)
        bar_cols = np.median(V, axis=0) >= cfg["bar_v"]   # median ignores the arrow icons
    else:
        bar_cols = color_mask(img, cfg["bar_color"], tol).sum(axis=0) >= 2

    # every 2nd row is plenty for a tall icon and halves the work
    if cfg.get("fish_color") is not None:
        fish_counts = color_mask(img[::2], cfg["fish_color"], cfg.get("fish_tolerance", tol)).sum(axis=0)
        cl = biggest_cluster(fish_counts)
    else:
        cl = None                                      # no colour: notch/blip fallback below
    fish_x = (cl[0] + cl[1]) / 2 if cl else None
    fish_cols = np.zeros_like(bar_cols)
    if cl:
        pad = 4 if band else 0                         # the icon's outline is wider than its colour
        fl, fr = max(cl[0] - pad, 0), min(cl[1] + pad, len(bar_cols) - 1)
        fish_cols[fl:fr + 1] = True

    # The fish marker is drawn ON TOP of the bar, splitting it in two - count fish
    # columns as bar when measuring edges, and bridge small gaps (arrows, outlines).
    solid = _bridge(bar_cols | fish_cols, 6 if band else 4)
    run = longest_run(solid)
    if run and not bar_cols[run[0]:run[1] + 1].any():
        run = None                                     # only fish pixels, no bar
    bar = run if run and run[1] - run[0] + 1 >= cfg["min_bar_width"] else (None, None)
    amb = None
    if bar[0] is not None and cl:
        # an edge that ends under the fish icon is unknown (bar may end anywhere under it)
        left_hidden = fl - 1 <= bar[0] <= fr + 1
        right_hidden = fl - 1 <= bar[1] <= fr + 1
        amb = "both" if (left_hidden and right_hidden) else "left" if left_hidden else "right" if right_hidden else None

    if fish_x is None and band and bar[0] is not None:
        # Colour-free fallback (different fish have different icons, so the sampled
        # colour won't always match): the fish is a dark notch through the bright bar,
        # or something that isn't track-coloured on the plain track.
        fish_x = _fish_by_shape(img, cfg, band, bar)
    return bar[0], bar[1], fish_x, amb


def _fish_by_shape(img, cfg, band, bar):
    """Finds the fish without knowing its colour.

    Candidates: dark notches through the bright bar, and non-track-coloured blobs on
    the track. The bar's own arrow icons are notches too - but the fish icon is TALL
    and sticks out above/below the track while the arrows don't, so each candidate is
    scored by how different its columns look from their neighbours OUTSIDE the track
    rows. A hint of where the fish was last frame breaks ties."""
    W = img.shape[1]
    rows = img[band[0]:band[1]].astype(np.int16)
    cands = []
    low = np.percentile(rows.max(axis=2), 25, axis=0)
    inside = low[bar[0]:bar[1] + 1] < cfg["bar_v"]
    inside[:4] = inside[-4:] = False                       # the bar's rounded ends
    for s, e in _all_runs(inside):
        if 2 <= e - s + 1 <= 60:
            cands.append((bar[0] + s, bar[0] + e))
    med = np.median(rows, axis=0)
    track_col = _track_colour(cfg)
    if track_col is None:                                  # estimate live from the dark columns
        dark = med[med.max(axis=1) < cfg["bar_v"]]
        track_col = np.median(dark, axis=0) if len(dark) else None
    span = track_span(img, dict(cfg, _track_live=list(track_col)) if track_col is not None else cfg, med)
    if track_col is not None and span:
        diff = np.abs(med - track_col).max(axis=1) > 30
        diff[max(bar[0] - 6, 0):bar[1] + 7] = False
        ends = int(0.025 * (span[1] - span[0]))
        keep = np.zeros(W, bool)
        keep[span[0] + ends:span[1] - ends + 1] = True     # only ON the track, not its end markers
        diff &= keep
        for s, e in _all_runs(_bridge(diff, 8)):           # the icon shows up in fragments
            if 3 <= e - s + 1 <= 0.08 * W:
                cands.append((s, e))
    if not cands:
        return None
    out_rows = np.r_[0:max(band[0] - 3, 0), min(band[1] + 3, img.shape[0]):img.shape[0]]
    if out_rows.size < 4:
        return None
    outside = img[out_rows].astype(np.int16).mean(axis=0)          # mean colour per column
    hint = cfg.get("_fish_hint")
    best, best_score = None, 10.0
    for s, e in cands:
        w = e - s + 1
        pad = max(10, w)
        mid = outside[s:e + 1].mean(axis=0)
        left = outside[max(s - pad - 4, 0):max(s - 4, 1)].mean(axis=0)
        right = outside[min(e + 5, W - 1):min(e + pad + 5, W)].mean(axis=0)
        score = min(np.abs(mid - left).max(), np.abs(mid - right).max())
        if hint is not None:
            score -= 0.02 * abs((s + e) / 2 - hint)
        if score > best_score:
            best, best_score = (s + e) / 2, score
    return best


def _all_runs(mask):
    if not mask.any():
        return []
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0] - 1))


def _track_colour(cfg):
    return cfg.get("_track_live") or cfg.get("track_color")


def track_span(img, cfg, med=None):
    """(start, end) columns of the reel track: the longest stretch of track-coloured
    or bar-bright columns (small gaps for the fish icon / arrows bridged), or None."""
    band = cfg.get("bar_band")
    tc = _track_colour(cfg)
    if not band or tc is None:
        return None
    rows = img[band[0]:band[1]]
    if med is None:
        med = np.median(rows.astype(np.int16), axis=0)
    # The track is a flat UI strip: perfectly uniform top-to-bottom (std ~0.5) while
    # scenery that happens to share its colour varies a lot (std ~17).
    flat = rows.max(axis=2).std(axis=0) < 6
    ok = (flat & (np.abs(med - tc).max(axis=1) < 30)) | (med.max(axis=1) >= cfg["bar_v"])
    ok = _bridge(ok, 40)
    run = longest_run(ok)
    return run if run and run[1] - run[0] + 1 >= 0.45 * img.shape[1] else None


def learn_track_colour(img, cfg, blend=1.0):
    """Learns the track's colour from flat, dark band columns (blended over time)."""
    band = cfg.get("bar_band")
    if not band:
        return
    rows = img[band[0]:band[1]]
    med = np.median(rows.astype(np.int16), axis=0)
    flat = rows.max(axis=2).std(axis=0) < 6
    dark = med[(med.max(axis=1) < cfg["bar_v"]) & flat]
    if len(dark) > 0.2 * img.shape[1]:
        new = np.median(dark, axis=0)
        old = cfg.get("_track_live")
        cfg["_track_live"] = [float(v) for v in (new if old is None else (1 - blend) * np.array(old) + blend * new)]


def track_present(img, cfg):
    """Is the reel's track still on screen? True / False, or None if we can't tell yet
    (track colour not learned) - unknown must never count as "gone"."""
    st = cfg.get("_v3")
    if cfg.get("bar_band") and isinstance(st, dict) and "trk" in st:
        return bool(st.get("present"))          # structural reader: was the reel seen this frame?
    if _track_colour(cfg) is None:
        return None
    return track_span(img, cfg) is not None


def find_shake_button(sct, cfg):
    mon = sct.monitors[1]
    w, h = mon["width"], mon["height"]
    region = [mon["left"] + w // 6, mon["top"] + h // 8, mon["left"] + 5 * w // 6, mon["top"] + 7 * h // 8]
    mask = color_mask(grab(sct, region), cfg["shake_color"], cfg["shake_tolerance"])
    ys, xs = np.nonzero(mask)
    if xs.size < 30:
        return None
    return region[0] + int(np.median(xs)), region[1] + int(np.median(ys))


# Hotbar: the equipped slot is drawn with a thin white outline
def equipped_slot(img):
    """img: bottom part of the screen (RGB). Finds a tile with a thin white outline (the
    selected hotbar slot). Returns its x-centre or None."""
    H, W = img.shape[:2]
    v = img.astype(np.int16)
    white = v.min(axis=2) > 225
    dark = v.max(axis=2) < 140
    best = None
    for x in range(3, W - 3):
        col = white[:, x]
        if col.sum() < 40:
            continue
        # longest vertical white run in this column
        d = np.diff(np.r_[0, col.astype(np.int8), 0])
        starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        k = np.argmax(ends - starts); y0, y1 = starts[k], ends[k]
        if not (45 <= y1 - y0 <= 140):
            continue
        # a thin outline: dark tile interior on one side, not a white area
        inside_l = dark[y0:y1, x - 3].mean() > 0.5
        inside_r = dark[y0:y1, x + 3].mean() > 0.5
        if not (inside_l or inside_r):
            continue
        best = best or []
        best.append((x, y0, y1, inside_r))
    if not best:
        return None
    # two thin vertical white lines of the same height, one tile-width apart = the outline
    for i, a in enumerate(best):
        for b in best[i + 1:]:
            if 45 <= b[0] - a[0] <= 140 and abs(b[1] - a[1]) < 6 and abs(b[2] - a[2]) < 6:
                equipped_slot.box = (a[0], int(a[1]), b[0], int(a[2]))
                return (a[0] + b[0]) / 2
    return None


# --------------------------------------------------------------------------- #
# Macro
# --------------------------------------------------------------------------- #
NO_NEW_CATCH = "(no new catch message - the fish probably got away)"


class Stopped(Exception):
    pass


class Macro:
    """Runs the fishing loop on a background thread."""

    def __init__(self, cfg, log=print, on_state=lambda s: None, on_catch=lambda: None):
        self.cfg = cfg
        self.log = log
        self.on_state = on_state
        self.on_catch = on_catch
        self._stop = threading.Event()
        self._thread = None
        self.on_catch_text = None   # callback(text) -> reason to stop, or None
        self.should_stop = None     # callback() -> reason to stop, or None (checked before casts)
        self.on_calibrated = None   # callback(dict) when auto-calibration finds the reel
        self.recal_needed = False
        self.fish_settled = cfg.get("fish_color") is not None
        self.fish_tries = 0
        self.timeouts = 0
        self._last_scan = 0.0
        self._diag_count, self._diag_last = 0, 0.0
        self._equip_check_due = True    # check the rod is in hand before the first cast
        self._catch_thread = None
        self._roblox = None
        self._first_cast = True
        self._line_maybe_out = True
        self._hb_tpl = None                 # what the visible hotbar looks like (learned)
        self._cast_fails = 0
        self._cast_at = 0.0
        self._memory_saved = False
        self._rod_slot_x = None             # hotbar position of the rod's outlined slot (learned)
        self._reels_done = 0
        self.bite_times = deque(maxlen=12)  # seconds from cast to reel, to spot casts that didn't take

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _check(self):
        if self._stop.is_set():
            raise Stopped

    def _sleep(self, seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self._check()
            time.sleep(0.01)

    # -- io adapter used by fisch_mechanics ---------------------------------- #
    def grab(self, region):
        return grab(self.sct, region)

    press_key = staticmethod(press_key)
    right_click = staticmethod(right_click)
    both_clicks = staticmethod(both_clicks)
    click_at = staticmethod(click_at)

    def _loop(self):
        self.sct = MSS()
        self.log("Started")
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
        # keep the PC and screen awake while fishing (overnight runs); undone when stopping
        kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        errors = deque()
        try:
            self._roblox = None                          # look Roblox up fresh every start
            self._first_cast = True
            self._line_maybe_out = True                  # it may have been stopped mid-cast
            self._hb_tpl, self._rod_slot_x, self._cast_fails = None, None, 0   # re-learn the hotbar
            self._last_reel_at = self._summary_at = time.perf_counter()
            self._catches_since_summary = 0
            self._fails = 0
            self._bring_roblox_front()
            while True:
                self._check()
                try:
                    self._cycle()
                except Stopped:
                    raise
                except Exception as e:
                    # One odd frame or Windows hiccup must not end an overnight run: log it,
                    # reset to a safe state and carry on. Only a burst of errors stops it.
                    import traceback
                    where = traceback.extract_tb(e.__traceback__)[-1]
                    self.log(f"Recovered from an error: {e!r} (line {where.lineno}) - continuing")
                    mouse_up()
                    self._line_maybe_out = self._equip_check_due = True
                    now = time.perf_counter()
                    errors.append(now)
                    while errors and now - errors[0] > 600:
                        errors.popleft()
                    if len(errors) >= 15:
                        self.log("Too many errors in 10 minutes - stopping to be safe")
                        raise Stopped
                    self._sleep(2.0)
        except Stopped:
            pass
        except Exception as e:  # keep the UI alive and tell the user
            self.log(f"Error: {e!r}")
        finally:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            INPUT_GUARD["hwnd"] = INPUT_GUARD["pid"] = None
            mouse_up()
            self.sct.close()
            self.on_state("Stopped")
            self.log("Stopped")

    def _cycle(self):
        """One cast -> bite -> reel -> catch round."""
        if self.should_stop and (reason := self.should_stop()):
            self.log(f"GOAL REACHED: {reason}")
            raise Stopped
        self.mech = mech.MechRuntime(self.cfg, self, self.log)
        self._wait_for_roblox()
        self._cursor_on_roblox()
        reg = self.cfg.get("reel_region")
        # The hotbar says where we are: shown = line in (and what's in hand), hidden = line
        # out (Fisch hides it while the line is in the water or a reel is up).
        state = self._hotbar_stable()
        if (state == "hidden" and self._line_maybe_out and reg
                and self._reel_starts(grab(self.sct, reg))):
            bite = True                                   # a reel is already up: reel it
        else:
            if state == "hidden" and self._hb_tpl is not None and not self._line_maybe_out:
                # just after a catch the hotbar takes a moment to come back (the catch
                # popup is NOT a reel - nothing can bite before we cast again)
                end = time.perf_counter() + 3.0
                while state == "hidden" and time.perf_counter() < end:
                    self._sleep(0.1)
                    state = self._hotbar()
            state = self._ensure_rod(state)
            self._line_maybe_out = False
            if state == "hidden" and self._hb_tpl is not None:
                # Line out with no bite: a normal-length click reels it in AND casts again
                self.on_state("Recasting")
                mouse_down()
                self._sleep(self.cfg["cast_hold"])
                mouse_up()
                self._sleep(0.3)
                cast_ok = self._wait_line_out(2.5) or self._cast_with_rod()
            else:
                cast_ok = self._cast_with_rod()
            if not cast_ok:
                self._cast_fails += 1
                key = self._rod_key()
                self.log("The cast didn't go out (with or without pressing the rod key) - retrying"
                         if key else "The cast didn't go out - retrying")
                self._cursor_on_roblox()
                if self._cast_fails >= 4:
                    self._fails += 1
                    self._check_stall()
                return
            self._cast_fails = 0
            bite = self._shake()
            if bite:
                self._nobite_streak = 0
        if not bite:
            self._nobite_streak = getattr(self, "_nobite_streak", 0) + 1
            key = self._rod_key()
            if key and self._nobite_streak % 2 == 0:
                # Two casts in a row with no bite: maybe no rod is in hand (a cast click then
                # does nothing). Pressing its key once flips that - if the rod WAS in hand,
                # the next cast notices the line didn't go out and presses it back.
                press_key(key)
                self._sleep(0.9)
                self.log(f"No bites twice in a row - pressed {key.upper()} in case the rod isn't in hand")
            self._fails += 1
            if self._fails >= 3:
                self._check_stall()
            return
        self._fails = 0
        if True:
            if self.mech.rhythm:
                self._rhythm()
            else:
                self._reel()
                if self.on_catch_text:
                    # what the popup band shows right now: an older catch message may still be up
                    self._catch_base = grab(self.sct, self._catch_region(self.sct))
                # Double-check the reel really closed - casting over a live reel loses
                # the fish and throws the cast/reel rhythm off. If it's still there, reel on.
                for _ in range(3):
                    self._sleep(0.12)
                    if self._hotbar_back() or not self._reel_starts(grab(self.sct, self.cfg["reel_region"])):
                        break
                else:
                    self.log("Reel was still running - back to reeling")
                    self._reel()
                self._reels_done += 1
                if self._rod_slot_x is None or self._reels_done % 5 == 0:
                    x = self._outlined_slot()        # the rod is certainly in hand right now
                    if x is not None:
                        self._rod_slot_x = x
            self.on_catch()
            self.on_state("Waiting")
            if (self.cfg.get("_v3") or {}).get("line_fish"):
                self.fish_settled = True      # fish is a dark line: nothing to learn
            if (self.cfg.get("auto_calibrate", True) and not self.fish_settled
                    and self.fish_tries < 3 and not self.mech.rhythm):
                self.fish_tries += 1          # re-sample the fish colour next reel
                self.recal_needed = True
            if self.on_catch_text:
                # read the catch popup in the background while we cast again
                if self._catch_thread is not None:
                    self._catch_thread.join(timeout=5)
                self._catch_thread = threading.Thread(target=self._catch_worker, daemon=True)
                self._catch_thread.start()
            else:
                self.log("Catch finished")
            self._last_reel_at = time.perf_counter()
            self._catches_since_summary += 1
            self._maybe_summary()
            self._sleep(self.cfg["after_catch_wait"])

    # -- overnight watchdog ------------------------------------------------------ #
    STALL_MINUTES = 15

    def _maybe_summary(self):
        now = time.perf_counter()
        if now - self._summary_at >= 1800:
            mins = (now - self._summary_at) / 60
            self.log(f"Summary: {self._catches_since_summary} catches in the last {mins:.0f} min "
                     f"({self._catches_since_summary * 60 / mins:.0f}/hour)")
            self._summary_at, self._catches_since_summary = now, 0

    def _check_stall(self):
        """Several casts in a row without a bite: find out why before trying again."""
        import fisch_catch
        mon = self.sct.monitors[1]
        W, H = mon["width"], mon["height"]
        centre = grab(self.sct, [mon["left"] + int(W * 0.3), mon["top"] + int(H * 0.3),
                                 mon["left"] + int(W * 0.7), mon["top"] + int(H * 0.7)])
        text = fisch_catch.ocr(centre).lower()
        disconnected = ("disconnected" in text or "kicked" in text or "lost connection" in text) and \
            any(w in text for w in ("reconnect", "leave", "error code"))
        if disconnected and self._roblox_front():
            self.log("Roblox shows a DISCONNECTED screen - stopping (reconnect, go back to your spot, press F8)")
            self._alert()
            raise Stopped
        idle = (time.perf_counter() - self._last_reel_at) / 60
        if idle >= self.STALL_MINUTES:
            self.log(f"No fish for {idle:.0f} minutes - stopping so it doesn't click blindly all night. "
                     f"Check that the character faces the water and no menu is open, then press F8.")
            self._alert()
            raise Stopped
        if self._fails in (3, 6, 10):
            self.log(f"{self._fails} casts without a bite - re-checking the rod, cursor and line")
        self._line_maybe_out = self._equip_check_due = True

    @staticmethod
    def _alert():
        try:
            import winsound
            for _ in range(3):
                winsound.MessageBeep(0x30)                   # exclamation
                time.sleep(0.4)
        except Exception:
            pass

    # -- Roblox window --------------------------------------------------------- #
    def _roblox_hwnd(self):
        if not (self._roblox and user32.IsWindow(self._roblox)):
            self._roblox = find_roblox()
        # Always (re)publish it: stopping clears the guard, and the window handle alone
        # surviving into the next start used to leave the guard empty -> "Paused" forever.
        INPUT_GUARD["hwnd"] = self._roblox
        INPUT_GUARD["pid"] = _pid_of(self._roblox) if self._roblox else None
        return self._roblox

    def _roblox_front(self):
        h = self._roblox_hwnd()
        if not h:
            return False
        if roblox_in_front(INPUT_GUARD["pid"]):
            fg = user32.GetForegroundWindow()
            if fg != h and user32.IsWindowVisible(fg):
                self._roblox = fg                      # Roblox re-created its window
                INPUT_GUARD["hwnd"] = fg
            return True
        return False

    def _bring_roblox_front(self):
        """Start was pressed in the macro's window or with F8 from another program:
        switch to Roblox (retrying - Windows sometimes refuses the first time)."""
        h = self._roblox_hwnd()
        if not h:
            self.log("Roblox isn't open - waiting for it")
            return
        if self._roblox_front():
            return
        for _ in range(3):
            if activate_window(h):
                self._sleep(0.4)                       # let Roblox redraw before reading the screen
                return
            self._sleep(0.2)
        self.log("Couldn't switch to Roblox by itself - click into Roblox and the macro carries on")

    def _wait_for_roblox(self):
        """Never type/click into another program: pause until Roblox is in front."""
        if self._roblox_front():
            return
        mouse_up()
        self.on_state("Paused")
        self.log("Paused - Roblox isn't the active window. Click into Roblox and it resumes by itself "
                 "(no need to press Start again)")
        while not self._roblox_front():
            self._sleep(0.3)
            # Overnight: a popup (update notice, chat app...) can steal focus while nobody is
            # at the PC. If the keyboard and mouse have been untouched for a minute, the user
            # is away - switch back to Roblox. Someone actively using another window keeps
            # the idle time low, so they're left alone.
            if user_idle_seconds() > 60 and self._roblox_hwnd():
                self.log("Something took focus while you're away - switching back to Roblox")
                activate_window(self._roblox)
                self._sleep(1.0)
        self.log("Roblox is back in front - continuing")
        self._sleep(0.3)

    def _cursor_on_roblox(self):
        """A click goes wherever the cursor is. Put it on open game world - never on the
        macro's window, nor on one of Roblox's own buttons (hotbar, quest list, menus):
        a cast click there opens the Quest Book, the shop... and fishing stops."""
        h = self._roblox_hwnd()
        if not h:
            return
        rc = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(rc))
        w, hh = rc.right - rc.left, rc.bottom - rc.top
        # middle of the view, above the character: clear of the HUD on every side
        for fx, fy in ((0.5, 0.38), (0.42, 0.38), (0.58, 0.38), (0.5, 0.3), (0.45, 0.5)):
            x, y = rc.left + int(w * fx), rc.top + int(hh * fy)
            if _root_at(x, y) == h:
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                if abs(pt.x - x) > 3 or abs(pt.y - y) > 3:
                    user32.SetCursorPos(x, y)
                return

    def _catch_worker(self):
        """Reads the catch popup (own screen grabber: runs beside the next cast)."""
        try:
            sct = MSS()
            try:
                text = self._read_catch(sct, getattr(self, "_catch_base", None))
            finally:
                sct.close()
            reason = self.on_catch_text(text) if self.on_catch_text else None
            if reason and not self._stop.is_set():
                self.log(f"GOAL REACHED: {reason}")
                self.stop()
        except Stopped:
            pass
        except Exception as e:
            self.log(f"Catch reading failed: {e!r}")

    def _catch_region(self, sct):
        region = self.cfg.get("catch_region")
        if region:
            return region
        # Fisch shows "You just caught a ..." in a band low in the middle of the screen.
        # Reading only that band is sharper (no downscaling) and never picks up other
        # windows, chat or the hotbar.
        mon = sct.monitors[1]
        W, H = mon["width"], mon["height"]
        return [mon["left"] + int(W * 0.15), mon["top"] + int(H * 0.72),
                mon["left"] + int(W * 0.85), mon["top"] + int(H * 0.86)]   # above the "Current Bait" line

    @staticmethod
    def _ocr_both(img):
        import fisch_catch
        enhanced = np.repeat(img.max(axis=2)[..., None], 3, axis=2)   # coloured names read better
        return fisch_catch.ocr(img) + "\n" + fisch_catch.ocr(enhanced)

    @staticmethod
    def _same_catch(a, b):
        """Two tidy catch lines describe the same popup (OCR differs a little each read)."""
        import difflib
        wa, wb = re.search(r"([\d.,]+) kg", a), re.search(r"([\d.,]+) kg", b)
        if wa and wb and wa.group(1) != wb.group(1):
            return False
        na, nb = a.split("  ")[0].lower(), b.split("  ")[0].lower()
        return difflib.SequenceMatcher(None, na, nb).ratio() > 0.75

    def _read_catch(self, sct=None, base=None):
        """OCRs the catch popup for a few seconds and returns the text of the NEWEST catch
        message. base: the catch band grabbed the moment the reel ended - the previous
        fish's popup can still be up then, and a message that was already there isn't
        this catch."""
        import fisch_catch
        sct = sct or self.sct
        region = self._catch_region(sct)
        old = fisch_catch.catch_line(self._ocr_both(base)) if base is not None else None
        reads, found, start = [], [], time.perf_counter()
        while True:
            self._check()
            t = self._ocr_both(grab(sct, region))
            reads.append(t)
            c = fisch_catch.catch_line(t)
            if c:
                found.append((t, c))
            waited = time.perf_counter() - start
            if waited >= self.cfg["catch_read_time"]:
                only_old = old and found and all(self._same_catch(c, old) for _, c in found)
                if not only_old or waited >= self.cfg["catch_read_time"] + 2.0:
                    break                                 # (a late new message gets 2 s more)
            self._sleep(0.3)
        if not found:
            return "\n".join(dict.fromkeys(l.strip() for t in reads for l in t.splitlines() if l.strip()))
        fresh = [(t, c) for t, c in found if not (old and self._same_catch(c, old))]
        if not fresh:
            return NO_NEW_CATCH                           # only the previous fish's message
        pick = (fresh or found)[-1][1]                    # the latest message read
        same = [t for t, c in (fresh or found) if self._same_catch(c, pick)]
        return "\n".join(dict.fromkeys(l.strip() for t in same for l in t.splitlines() if l.strip()))

    # -- diagnostics ------------------------------------------------------------ #
    def _diagnose(self, what, frame):
        """Saves what the macro saw when it lost track (max 12 per session, 1 per 2 s)."""
        now = time.perf_counter()
        if self._diag_count >= 12 or now - self._diag_last < 2.0:
            return
        self._diag_last = now
        self._diag_count += 1
        try:
            folder = os.path.join(HERE, "diagnostics")
            os.makedirs(folder, exist_ok=True)
            name = time.strftime(f"%H%M%S_{what.replace(' ', '_')}_{self._diag_count}.png")
            img = np.ascontiguousarray(frame)
            mss.tools.to_png(img.tobytes(), (img.shape[1], img.shape[0]), output=os.path.join(folder, name))
            if not what.endswith("lost"):           # "fish/bar lost" pictures are saved quietly
                self.log(f"{what} - saved diagnostics\\{name}")
        except Exception:
            pass

    def _end_reel(self, why, frame, reel_start, total, lost, fish_lost):
        dur = time.perf_counter() - reel_start
        if dur > 2.5 and total >= 30 and fish_lost < 0.2 * total and not self._memory_saved:
            mem = reel_memory(self.cfg)
            if mem and mem.get("bw"):
                mem["screen"] = self._screen_size()
                self._memory_saved = True
                self.cfg["reel_memory"] = mem
                if self.on_calibrated:
                    self.on_calibrated({"reel_memory": mem})
        ib = getattr(self, "_inbar", [0, 0])
        prec = f" - fish in bar {100 * ib[0] / ib[1]:.0f}%" if ib[1] >= 20 else ""
        self.log(f"Reel ended after {dur:.1f}s ({why}){prec}")
        if dur < 1.0:                       # even the fastest real catches take ~1 s - keep evidence
            self._diag_last = 0.0
            self._diagnose(f"short reel {why}", frame)
        self._reel_report(total, lost, fish_lost, dur)

    def _reel_report(self, total, lost, fish_lost, dur=None):
        if total < 30:
            return
        bar_pct, fish_pct = 100 * lost / total, 100 * fish_lost / total
        if bar_pct > 15 or fish_pct > 10:               # only worth a line when something looked off
            self.log(f"Reel tracking: bar unreadable {bar_pct:.0f}% of frames, fish not found {fish_pct:.0f}%")
        line_fish = (self.cfg.get("_v3") or {}).get("line_fish")
        if fish_pct > 30 and self.cfg.get("auto_calibrate", True) and not line_fish:
            # probably a fish with a different-coloured icon: re-learn its colour
            self.fish_settled, self.fish_tries, self.recal_needed = False, 0, True
            self.log("Fish was hard to see - will re-learn its colour on the next reel")
        if bar_pct > 30 and self.cfg.get("auto_calibrate", True) and (dur is None or dur > 2.0):
            self.recal_needed = True
            self.log("Bar was hard to see - will re-detect the reel on the next catch")

    # -- automatic calibration ------------------------------------------------ #
    CAL_KEYS = ("reel_region", "bar_band", "bar_v", "bar_color", "track_color", "fish_color")

    def _needs_autocal(self):
        if not self.cfg.get("auto_calibrate", True) or self.mech.rhythm:
            return False
        if not self.cfg.get("bar_band") or not self.cfg.get("reel_region"):
            return True                                  # never calibrated: find the reel
        mem = self.cfg.get("reel_memory")
        if isinstance(mem, dict) and mem.get("screen") == self._screen_size():
            # This calibration has already caught fish on this screen. The reel only moves
            # if the resolution changes - "no bite" means no water / wrong spot, and
            # re-detecting the reel then could only lock onto scenery and break it.
            self.recal_needed = False
            return False
        return self.recal_needed

    def _screen_size(self):
        mon = self.sct.monitors[1]
        return [int(mon["width"]), int(mon["height"])]

    def _try_autocal(self):
        """Looks for the reel anywhere on screen; when found, calibrates from ~1 s of frames."""
        import fisch_autocal
        now = time.perf_counter()
        if now - self._last_scan < 0.3:
            return False
        self._last_scan = now
        if self.cfg.get("bar_band") and self.cfg.get("reel_region"):
            # The reel where we already expect it? Then the calibration is fine -
            # re-detecting it could only make things worse.
            if read_reel(grab(self.sct, self.cfg["reel_region"]), self.cfg)[0] is not None:
                self.recal_needed = False
                return True
        mon = self.sct.monitors[1]
        def shot():
            return np.asarray(self.sct.grab(mon))[:, :, 2::-1]
        first = shot()
        if fisch_autocal.find_reel(first) is None:
            return False
        self.on_state("Calibrating")
        frames = [first]
        for _ in range(5):
            self._sleep(0.13)
            frames.append(shot())
        cal = dict(self.cfg)
        ok, msg = fisch_autocal.calibrate_from_frames(frames, cal, apply_reel_calibration, read_reel)
        if ok:
            # only accept it if the structural reader really sees a reel with it
            reg = cal["reel_region"]
            test = {k: v for k, v in cal.items() if k != "_v3"}
            reads = [read_reel(f[reg[1]:reg[3], reg[0]:reg[2]], test) for f in frames]
            seen = sum(r[0] is not None for r in reads)
            with_fish = sum(r[0] is not None and r[2] is not None for r in reads)
            # a real reel shows a bar AND a fish; scenery that merely looks like a bar has no fish
            ok = seen >= len(frames) // 2 and with_fish >= len(frames) // 2
        if not ok:
            self.log("Auto-calibration: reel seen but couldn't lock on - will retry")
            return False
        cal.pop("_v3", None)
        self.cfg.pop("_v3", None)
        ox, oy = mon["left"], mon["top"]
        if ox or oy:                                  # frames are monitor-relative
            r = cal["reel_region"]
            cal["reel_region"] = [r[0] + ox, r[1] + oy, r[2] + ox, r[3] + oy]
        for k in self.CAL_KEYS:
            self.cfg[k] = cal.get(k)
        self.recal_needed = False
        self.fish_settled = cal.get("fish_color") is not None
        self.log(msg)
        if self.on_calibrated:
            self.on_calibrated({k: cal.get(k) for k in self.CAL_KEYS})
        self.on_state("Reeling")
        return True

    def _minigame_visible(self):
        if self.mech.rhythm:
            return self._rhythm_frame()[1]
        if self._needs_autocal():
            return self._try_autocal()
        if self.mech.reel2:
            regions = [self.cfg["reel_region"], self.mech.reel2]
            return any(read_reel(grab(self.sct, reg), self.cfg)[0] is not None for reg in regions)
        return self._reel_starts(grab(self.sct, self.cfg["reel_region"]))

    def _reel_starts(self, img):
        """Stricter than "a bar is visible": before committing to a reel, a rod whose fish
        is a black line must also show that line inside the track. Bright scenery beside
        something dark (a window, a rock) can look like bar + track, but has no fish."""
        cfg = self.cfg
        l, r, fish, amb = read_reel_ex(img, cfg)
        if l is None:
            return False
        st = cfg.get("_v3") or {}
        if not st.get("line_fish") or not cfg.get("bar_band"):
            return True
        dy = st.get("dy", 0)
        b0, b1 = cfg["bar_band"]
        line = fisch_reel.black_line(img, (b0 + dy, b1 + dy))
        span = st.get("span")
        if line is None:
            return False
        if span and not (span[0] + 4 <= line[0] <= span[1] - 4):
            return False
        return True

    # -- rod equip ------------------------------------------------------------- #
    def _rod_text_energy(self):
        """With a rod in hand Fisch shows 'Current Bait: ...' and the rod's passive
        just above the hotbar; without one that band is empty. Measured as the share of
        sharp left-right edges (text) in the middle of that band: ~0.09 vs 0.00."""
        mon = self.sct.monitors[1]
        W, H = mon["width"], mon["height"]
        reg = [mon["left"] + int(W * 0.40), mon["top"] + int(H * 0.868),
               mon["left"] + int(W * 0.55), mon["top"] + int(H * 0.903)]
        g = grab(self.sct, reg).astype(np.float32).mean(axis=2)
        return float((np.abs(np.diff(g, axis=1)) > 50).mean())

    # -- hotbar: the ground truth for "line in / line out / what's in hand" ------ #
    def _hotbar_img(self):
        mon = self.sct.monitors[1]
        W, H = mon["width"], mon["height"]
        reg = [mon["left"] + int(W * 0.2), mon["top"] + int(H * 0.7), mon["left"] + int(W * 0.8), mon["top"] + H]
        return grab(self.sct, reg)

    def _outlined_slot(self):
        return equipped_slot(self._hotbar_img())

    def _hotbar(self, img=None):
        """What the hotbar shows:
          "rod"    - the rod's slot is selected (outline), or rod text shows
          "other"  - another item (Quest Book, Journal...) is selected
          "empty"  - hotbar visible, nothing selected
          "hidden" - hotbar gone: the line is in the water (or a reel is up)
        Fisch hides the hotbar the moment a cast goes out and shows it again the moment
        the line is back in - so this tells, from the screen, whether a cast really
        happened, whether the line is still out and when a reel is over."""
        img = self._hotbar_img() if img is None else img
        x = equipped_slot(img)
        if x is not None:
            x0, y0, x1, y1 = equipped_slot.box
            self._learn_hotbar(img, x0, y0, x1, y1)
            if self._rod_slot_x is None:
                # rod slot not learned yet: the rod's name/bait text shows only for the rod
                if self._rod_text_energy() >= 0.02:
                    self._rod_slot_x = x
                    return "rod"
                return "other"
            return "rod" if abs(x - self._rod_slot_x) < 25 else "other"
        if self._hb_match(img):
            return "rod" if self._rod_text_energy() >= 0.02 else "empty"
        return "hidden"

    def _learn_hotbar(self, img, x0, y0, x1, y1):
        """Remember what the visible hotbar's tiles look like (outside the selected one)."""
        ya, yb = max(int(y0) - 4, 0), int(y1) + 4
        rows = img[ya:yb].astype(np.float32)
        cols = (rows.max(axis=2) < 140).mean(axis=0) > 0.5          # columns covered by tiles
        cols[max(int(x0) - 6, 0):int(x1) + 7] = False                # not the highlighted slot
        if cols.sum() < 100:
            return
        g = rows[:, cols].mean(axis=2)
        mx = rows[:, cols].max(axis=2)
        bright, dark = mx > 170, mx < 90                             # labels/icons, tile body
        if bright.sum() < 150 or dark.sum() < 500:
            return
        g = g - g.mean()
        self._hb_tpl = (ya, yb, cols, g / (np.sqrt((g * g).sum()) + 1e-6), bright, dark)

    def _hb_match(self, img):
        """True if the hotbar tiles are on screen (whatever is selected). Checked by shape,
        not brightness: the same labels in the same places (pattern correlation) and the
        labels still standing out from the tile bodies. Day/night, snow or dark water
        behind the tiles change their brightness, not that pattern."""
        tpl = self._hb_tpl
        if tpl is None:
            return False
        ya, yb, cols, ref, bright, dark = tpl
        cur = img[ya:yb]
        if cur.shape[0] != ref.shape[0]:
            return False
        g = cur[:, cols].astype(np.float32).mean(axis=2)
        contrast = float(g[bright].mean() - g[dark].mean())
        if contrast < 50:
            return False
        g = g - g.mean()
        ncc = float((g * ref).sum() / (np.sqrt((g * g).sum()) + 1e-6))
        return ncc > 0.55

    def _hotbar_back(self):
        """Cheap: is the hotbar visible (= the line is in, no reel)?"""
        img = self._hotbar_img()
        return equipped_slot(img) is not None or self._hb_match(img)

    def _hotbar_stable(self, tries=4):
        """Two identical hotbar reads in a row (the cast animation flickers it)."""
        prev = self._hotbar()
        for _ in range(tries):
            self._sleep(0.08)
            cur = self._hotbar()
            if cur == prev:
                return cur
            prev = cur
        return prev

    def _rod_in_hand(self):
        return self._hotbar() == "rod"

    def _rod_key(self):
        key = str(self.cfg.get("equip_key", "1")).strip().lower()
        if not self.cfg.get("auto_equip", True) or self.mech.rhythm or key not in SCANCODES:
            return None
        return key

    def _ensure_rod(self, state):
        """Only acts on POSITIVE evidence that something else is in hand: another hotbar
        slot is outlined (Journal, Quest Book...). Then one press of the rod key swaps to
        the rod. A hotbar with no outline proves nothing (right after a catch, and in some
        lighting, the outline isn't drawn) - there the cast itself is the test, see
        _cast_with_rod: pressing the key on a guess would put a rod that IS in hand away."""
        key = self._rod_key()
        if key is None or state != "other":
            return state
        press_key(key)
        self._sleep(0.9)
        now = self._hotbar_stable()
        if now == "rod":
            self.log(f"Equipped the rod (pressed {key.upper()}) - another item was selected")
            self._sleep(0.4)                              # let the equip animation finish
        return now

    def _cast_with_rod(self):
        """Casts. If the line doesn't go out, the rod probably isn't in hand: press its key
        ONCE (it toggles) and cast again. If that fails too, press it once more so the rod
        is back exactly as it was - two single presses can never leave us out of step."""
        if self._cast():
            return True
        key = self._rod_key()
        if key is None:
            return False
        press_key(key)
        self._sleep(1.0)                                  # equip animation
        if self._cast():
            self.log(f"Equipped the rod (pressed {key.upper()})")
            return True
        press_key(key)                                    # undo: back to how it was
        self._sleep(0.8)
        return False

    def _cast(self):
        """Casts; True if the cast really went out (the hotbar disappears)."""
        self.on_state("Casting")
        self.mech.run_cast_intervals()
        mouse_down()
        try:
            self._sleep(self.cfg["cast_hold"])
        finally:
            mouse_up()
        return self._wait_line_out()

    def _wait_line_out(self, timeout=2.0):
        """After a cast click: True once the hotbar has gone (the line is in the water)."""
        end, hidden = time.perf_counter() + timeout, 0
        while time.perf_counter() < end:
            self._sleep(0.08)
            hidden = hidden + 1 if not self._hotbar_back() else 0
            if hidden >= 2:
                self._cast_at = time.perf_counter()
                self._sleep(self.cfg["after_cast_wait"])
                return True
        return False

    # -- navigation-mode safety --------------------------------------------- #
    def _screen_half(self):
        mon = self.sct.monitors[1]
        return np.asarray(self.sct.grab(mon))[::2, ::2, 2::-1].astype(np.int16)

    @staticmethod
    def _selection_box(ref, cur):
        """Roblox's UI-navigation highlight: a white outline (with a light-blue glow)
        drawn around the selected button. Returns its box (x0, y0, x1, y1) in
        half-resolution pixels, or None if no highlight is visible."""
        m = (np.abs(cur - ref).max(axis=2) > 60) & (cur.min(axis=2) > 225)
        rows, cols = m.sum(axis=1), m.sum(axis=0)
        r = np.nonzero(rows >= 20)[0]
        c = np.nonzero(cols >= 12)[0]
        if len(r) < 2 or len(c) < 2:
            return None
        x0, x1, y0, y1 = int(c.min()), int(c.max()), int(r.min()), int(r.max())
        if x1 - x0 < 10 or y1 - y0 < 8:
            return None
        return x0, y0, x1, y1

    @staticmethod
    def _safe_to_press(box, shape):
        """The shake button shows up in the middle of the screen; event/menu/shop/
        server buttons sit on the edges. Only press Enter on a central selection."""
        H, W = shape[:2]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        small = (box[2] - box[0]) < 0.4 * W and (box[3] - box[1]) < 0.4 * H
        return small and 0.2 * W <= cx <= 0.8 * W and 0.15 * H <= cy <= 0.8 * H

    def _shake(self):
        cfg = self.cfg
        nav = cfg["shake_mode"] == "navigation"
        self.on_state("Shaking")
        nav_ref, seen_highlight, warned, nav_fixed = None, False, False, False
        last_retoggle = time.perf_counter()
        if nav:
            nav_ref = self._screen_half()                # what the screen looks like without a selection
            press_key(cfg["nav_toggle_key"])
            nav_on_at = time.perf_counter()
        try:
            timeout = cfg["shake_timeout"]
            if len(self.bite_times) >= 4:
                # Bites come at a steady pace for a rod/bait: if none came in 2.5x the usual
                # time, the cast didn't take - recast instead of waiting the full timeout.
                usual = sorted(self.bite_times)[int(0.8 * (len(self.bite_times) - 1))]
                timeout = min(timeout, max(6.0, 3.0 * usual))
            deadline = time.perf_counter() + timeout
            shake_start, seen, back_n = time.perf_counter(), 0, 0
            hb_checked = shake_start + 0.4
            hist = []
            while time.perf_counter() < deadline:
                self._check()
                if not self._roblox_front():
                    paused = time.perf_counter()
                    self._wait_for_roblox()
                    deadline += time.perf_counter() - paused    # time away doesn't count
                self.mech.poll("shake")
                if self._hb_tpl is not None and time.perf_counter() - hb_checked > 0.3:
                    hb_checked = time.perf_counter()
                    back_n = back_n + 1 if self._hotbar_back() else 0
                    if back_n >= 2:                      # the line is back in: no bite can come
                        self.log("The line came back in without a bite - casting again")
                        return False
                # The previous fish's reel is still sliding off screen for a moment after
                # an instant recast - a real bite never comes this fast, so ignore it, and
                # require two sightings in a row before reeling.
                vis = time.perf_counter() - shake_start > 0.25 and self._minigame_visible()
                hist = (hist + [vis])[-3:]
                if vis:
                    seen += 1
                    if sum(hist) >= 2:                   # 2 of the last 3 looks (a reel can flicker)
                        self.timeouts = 0
                        self._first_cast = False
                        self.bite_times.append(time.perf_counter() - shake_start)
                        return True
                else:
                    seen = 0
                if nav:
                    cur = self._screen_half()
                    box = self._selection_box(nav_ref, cur)
                    if (not seen_highlight and not nav_fixed and time.perf_counter() - nav_on_at < 1.5
                            and self._selection_box(cur, nav_ref) is not None):
                        # a highlight VANISHED when we pressed the toggle: navigation had been
                        # left on (that also blocks casting) and we just turned it off
                        nav_fixed = True
                        press_key(cfg["nav_toggle_key"])
                        nav_ref, nav_on_at = cur, time.perf_counter()
                        seen_highlight = False
                        self.log("UI navigation had been left on - fixed")
                        self._sleep(cfg["shake_interval"])
                        continue
                    if box is not None:
                        seen_highlight = True
                    if box is not None and self._safe_to_press(box, nav_ref.shape):
                        press_key("enter")                   # a central button (the shake) is selected
                    elif box is None:
                        pass        # can't see what's selected: never press blind (menus, Join...)
                    else:
                        if not warned:
                            warned = True                    # selection is on a menu/event button
                            self.log("Shake: navigation is on a menu button - not pressing Enter there")
                        if time.perf_counter() - last_retoggle > 3.0:
                            # re-enable navigation so a shake button that appeared can get selected
                            last_retoggle = time.perf_counter()
                            press_key(cfg["nav_toggle_key"])
                            self._sleep(0.3)
                            nav_ref = self._screen_half()
                            press_key(cfg["nav_toggle_key"])
                            nav_on_at = time.perf_counter()
                            seen_highlight = False
                elif cfg.get("shake_color"):
                    pos = find_shake_button(self.sct, cfg)   # click only the shake button's own colour
                    if pos:
                        click_at(*pos)
                # mouse mode without a captured shake button: just wait for the reel (no input)
                self._sleep(cfg["shake_interval"])
            self._line_maybe_out = True                  # the line may still be in the water
            self._equip_check_due = True
            self.timeouts += 1
            if nav:
                self.log("Shake: the shake button never showed as selected. Navigation mode only presses "
                         "Enter on a highlighted button in the middle of the screen (never on menus).")
            self._equip_check_due = True             # no bite at all: maybe the rod isn't in hand
            self.log(f"No bite after {timeout:.0f}s - the cast probably didn't take, recasting")
            if self.timeouts >= 2 and self.cfg.get("auto_calibrate", True) and not self.recal_needed:
                self.recal_needed = True                 # only acted on if never calibrated / new screen size
                if self._needs_autocal():
                    self.log("Reel not seen twice in a row - auto-calibration will look for it again")
            return False
        finally:
            if nav:
                press_key(cfg["nav_toggle_key"])

    # -- reel bar minigame --------------------------------------------------- #
    def _reel(self):
        cfg, m = self.cfg, self.mech
        m.start_reel()
        self.on_state("Reeling")
        pressed = False        # physical mouse state
        go_right = False       # what we want the bar to do
        inverted = False       # flipped controls detected (Dreambreaker etc.)
        wrong_dir = 0.0        # seconds the bar moved against our input
        changed_at = time.perf_counter()
        last_tap = 0.0
        last_seen = time.perf_counter()
        prev_c = prev_t = None
        scan_extras = bool(m.m.get("avoid_color") or m.m.get("seek_color"))

        bars = BarTracker()
        self._inbar = [0, 0]                 # frames with the fish inside the bar / frames with both seen
        frames_total = lost_frames = fish_lost = 0
        last_fish = None
        track_gone_at = None
        blank_since = None
        hb_back = 0
        mode = cfg.get("overdrive", "auto")
        reel_start = time.perf_counter()
        # Steering (measured on real reels, see fisch_precise.py):
        #  - everyone aims at the fish's ZONE (fish + middle of its recent range)
        #  - "always" = Overdrive: physics-based planner. (The old self-learning Overdrive
        #    kept the fish in the bar far LESS than plain steering - it's gone.)
        zone = fisch_precise.ZoneAim(k={"always": 0.3, "off": 0.0}.get(mode, 0.5), window=3.0)
        v3 = cfg.get("_v3") or {}
        span = v3.get("span") or (0, cfg["reel_region"][2] - cfg["reel_region"][0])
        planner = fisch_precise.PreciseController(float(span[0]), float(span[1])) if mode == "always" else None
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 2)   # THREAD_PRIORITY_HIGHEST
        winmm.timeBeginPeriod(1)                                     # 1 ms timer precision
        if planner is not None:
            self.on_state("Overdrive")

        def set_pressed(p):
            nonlocal pressed, changed_at
            if p != pressed:
                (mouse_down if p else mouse_up)()
                pressed = p
                changed_at = time.perf_counter()

        try:
            while True:
                self._check()
                now = time.perf_counter()
                m.poll("reel")
                region = cfg["reel_region"]
                if frames_total % 10 == 0 and not self._roblox_front():
                    set_pressed(False)
                    self._wait_for_roblox()
                    self.on_state("Reeling")
                    now = time.perf_counter()
                frame = grab(self.sct, region)
                if float(frame[::4, ::8].std()) < 3.0:
                    # a blank capture (screen-capture hiccup, black frame) says nothing about
                    # the reel - don't let it count as "the reel closed" ... unless it lasts
                    # (screen off / PC locked): then leave the reel instead of waiting forever
                    blank_since = blank_since or now
                    if now - blank_since > 3.0:
                        self._end_reel("screen capture blank", frame, reel_start, frames_total, lost_frames, fish_lost)
                        return
                    last_seen = max(last_seen, now)
                    time.sleep(0.005)
                    continue
                blank_since = None
                cfg["_fish_hint"] = last_fish[1] if last_fish else None
                if frames_total == 0:
                    cfg.pop("_track_live", None)
                    st0 = cfg.get("_v3")
                    if isinstance(st0, dict):
                        st0["dy"], st0["miss"] = 0, 0      # a shift/tilt never carries over to a new reel
                l, r, fish, amb = read_reel_ex(frame, cfg)
                # Learn the track colour while the bar is clearly visible (NOT just on the
                # first frame - the reel UI may still be fading in then).
                if l is not None and frames_total % 8 == 0 and cfg.get("bar_band"):
                    before = _track_colour(cfg)
                    learn_track_colour(frame, cfg, blend=0.3)
                    if before is None and cfg.get("_track_live") and not cfg.get("track_color"):
                        cfg["track_color"] = [int(v) for v in cfg["_track_live"]]
                        if self.on_calibrated:                 # remember it for next time
                            self.on_calibrated({"track_color": cfg["track_color"]})
                # Reel over? The track disappears. Only trusted together with the bar
                # being gone (or obviously fake) - a single wrong signal must not end a reel.
                if cfg.get("bar_band") and frames_total % 8 == 0:
                    present = track_present(frame, cfg)
                    if present is not False:
                        track_gone_at = None
                    elif track_gone_at is None:
                        track_gone_at = now
                    if track_gone_at is not None and now - track_gone_at > 0.6:
                        # a "bar" that is far smaller than the real one was is just scenery
                        bar_real = l is not None and (len(bars.widths) < 3 or
                                                      (r - l) >= 0.5 * float(np.median(bars.widths)))
                        if not bar_real or now - track_gone_at > 1.5:   # a real reel always shows its track
                            self._end_reel("track gone", frame, reel_start, frames_total, lost_frames, fish_lost)
                            return
                if frames_total % 6 == 3 and now - reel_start > 0.8 and self._hb_tpl is not None:
                    # Fisch shows the hotbar again the moment the reel is over (caught or
                    # lost) - a certain end signal, even while the catch popup still
                    # looks like a reel
                    hb_back = hb_back + 1 if self._hotbar_back() else 0
                    if hb_back >= 2:
                        set_pressed(False)
                        self._end_reel("reel closed", frame, reel_start, frames_total, lost_frames, fish_lost)
                        return
                if region is cfg["reel_region"]:
                    l, r = bars.update(l, r, amb)
                second = read_reel(grab(self.sct, m.reel2), cfg) if m.reel2 else (None, None, None)
                if l is None and second[0] is not None:   # only the 2nd bar is left
                    region, (l, r, fish), second = m.reel2, second, (None, None, None)
                frames_total += 1
                if l is None:
                    lost_frames += 1
                    gone = now - last_seen
                    # The reel is over only when the bar AND the track are gone (or it's
                    # been a long time) - a brief misread must not end the reel early.
                    v3 = cfg.get("_v3")
                    known = isinstance(v3, dict) and "trk" in v3 and len(bars.widths) >= 3
                    if known and gone > 0.35 and now - reel_start > 1.5:
                        # The structural reader has been tracking this reel and the whole reel is
                        # gone (mid-reel misreads last < 0.15 s): the catch is over - recast now.
                        self._end_reel("reel closed", frame, reel_start, frames_total, lost_frames, fish_lost)
                        return
                    if gone > cfg["bar_lost_timeout"] and (gone > 4.0 or track_present(frame, cfg) is False):
                        self._end_reel("bar gone", frame, reel_start, frames_total, lost_frames, fish_lost)
                        return
                    if gone > 0.3 and track_present(frame, cfg) is not False:
                        self._diagnose("bar lost", frame)     # only mid-reel, not the reel closing
                    continue
                last_seen = now
                if fish is None and last_fish is not None and now - last_fish[0] < 0.5:
                    fish = last_fish[1]                   # hold the last known spot briefly
                elif fish is None:
                    fish_lost += 1
                    no_fish = now - (last_fish[0] if last_fish else reel_start)
                    line_rod = (cfg.get("_v3") or {}).get("line_fish")
                    # a rod whose fish is a black line shows it on EVERY frame of a real reel:
                    # gone for over a second = the reel is over (or it was never a reel)
                    if no_fish > 4.0 or (line_rod and no_fish > 1.2 and now - reel_start > 1.5):
                        # a "bar" with no fish for seconds is scenery, not a reel
                        self._end_reel("no fish line", frame, reel_start, frames_total, lost_frames, fish_lost)
                        return
                    if now - (last_fish[0] if last_fish else reel_start) > 0.3:
                        self._diagnose("fish lost", frame)
                else:
                    last_fish = (now, fish)
                c = (l + r) / 2
                dt = 0.0 if prev_t is None else max(now - prev_t, 1e-3)
                vel = 0.0 if prev_c is None else (c - prev_c) / dt
                prev_c, prev_t = c, now

                # Inverted-controls detector: if the bar keeps moving opposite to
                # what our input should do, flip our mapping.
                if cfg["auto_invert"] and now - changed_at > 0.1 and abs(vel) > 25:
                    expected = 1 if go_right else -1
                    if vel * expected < 0:
                        wrong_dir += dt
                    else:
                        wrong_dir = max(0.0, wrong_dir - dt)
                    if wrong_dir > 0.35:
                        inverted, wrong_dir = not inverted, 0.0
                        self.log(f"Controls look {'INVERTED' if inverted else 'normal'} - adapting")

                if fish is None:
                    continue

                width = max(r - l, 1)
                fish_in_bar = l <= fish <= r
                self._inbar[0] += fish_in_bar
                self._inbar[1] += 1

                # Charge meters (Cupid's Bow, Maelstrom, Apollo, Xorcist...)
                override = m.meter_override(fish_in_bar)
                if override == "release":
                    set_pressed(inverted)          # physical "not holding"
                    time.sleep(0.03)
                    continue
                if override == "tap":
                    set_pressed(inverted)
                    time.sleep(0.04)
                    set_pressed(not inverted)
                    continue

                if cfg["tap_on_fish"] and l + width * 0.25 < fish < r - width * 0.25:
                    # Fish is comfortably inside: every press/release counts.
                    if now - last_tap > 0.04:
                        set_pressed(not pressed)
                        last_tap = now
                    time.sleep(0.005)
                    continue

                hazards, seek = m.scan_extras(region) if scan_extras else (None, None)
                track_w = region[2] - region[0]
                aim = fish if (hazards or seek) else zone.target(fish, now, width / 2)
                target = m.choose_target(aim, c, width, track_w, hazards, seek)

                if planner is not None and second[0] is None:
                    want = planner.step(l, r, target, now)
                    set_pressed(want != inverted)
                    continue                             # capture paces the loop - no sleep

                # Normally: hold = bar moves right, release = bar drifts left.
                err = (target - c) - cfg["control_lead"] * vel
                if second[0] is not None and second[2] is not None:
                    # Two minigames on one button: steer for whichever fish is further out.
                    err2 = second[2] - (second[0] + second[1]) / 2
                    if abs(err2) > abs(err):
                        err = err2
                if abs(err) > cfg["deadzone"]:
                    go_right = err > 0
                set_pressed(go_right != inverted)
                time.sleep(0.005)
        finally:
            mouse_up()
            winmm.timeEndPeriod(1)
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 0)

    # -- rhythm minigame (Tranquility Rod) ----------------------------------- #
    def _rhythm_frame(self):
        """Returns (per-lane 'note on hit line' flags, any note visible)."""
        rh = self.mech.rhythm
        lanes = rh["lanes"]
        xs, ys = [p[0] for p in lanes], [p[1] for p in lanes]
        box = [min(xs) - 14, max(min(ys) - 260, 0), max(xs) + 14, max(ys) + 260]
        img = grab(self.sct, box)
        mask = color_mask(img, rh["note_color"], rh.get("tolerance", 30))
        hits = []
        for x, y in lanes:
            cx, cy = x - box[0], y - box[1]
            hits.append(mask[max(cy - 12, 0):cy + 12, max(cx - 10, 0):cx + 10].sum() >= 6)
        return hits, bool(mask.sum() >= 6)

    def _rhythm(self):
        rh = self.mech.rhythm
        keys = rh.get("keys", "dfjk")
        keys = keys.split() if " " in keys.strip() else list(keys.strip())
        self.on_state("Rhythm")
        was = [False] * 4
        last_note = start = time.perf_counter()
        while time.perf_counter() - start < 180:
            self._check()
            hits, any_note = self._rhythm_frame()
            now = time.perf_counter()
            if any_note:
                last_note = now
            elif now - last_note > 3.0:
                return
            for i, hit in enumerate(hits):
                if hit and not was[i] and i < len(keys):
                    _key(keys[i], False)
                    time.sleep(0.03)
                    _key(keys[i], True)
                was[i] = hit
            time.sleep(0.003)



# --------------------------------------------------------------------------- #
# Calibration helpers
# --------------------------------------------------------------------------- #
def capture_screen():
    """Screenshots the primary monitor, saves SHOT_PATH. Returns (rgb_img, monitor)."""
    with MSS() as sct:
        mon = sct.monitors[1]
        shot = sct.grab(mon)
        mss.tools.to_png(shot.rgb, shot.size, output=SHOT_PATH)
        img = np.asarray(shot)[:, :, 2::-1].copy()
    return img, mon


def sample(img, x, y):
    patch = img[max(y - 1, 0):y + 2, max(x - 1, 0):x + 2].reshape(-1, 3)
    return [int(v) for v in patch.mean(axis=0)]


def apply_reel_calibration(cfg, img, mon, box, bar_pt, fish_pt):
    """Updates cfg in place. Returns a human-readable self-test result."""
    ox, oy = mon["left"], mon["top"]
    cfg["bar_color"] = sample(img, *bar_pt)
    cfg["fish_color"] = sample(img, *fish_pt) if fish_pt else None   # None = notch/blip fallback
    box = list(box)

    # Brightness calibration: measure how bright the bar and the empty track are,
    # then find exactly which rows the bar occupies.
    V = img.max(axis=2).astype(int)
    bx, by = bar_pt
    near = V[max(by - 3, 0):by + 4, max(bx - 7, 0):bx + 8]
    bar_v = float(np.percentile(near, 90))
    track_v = float(np.percentile(V[by, box[0]:box[2]], 20))
    thr = (bar_v + track_v) / 2
    # Rows: use a STRICT threshold (the bar's bright core, not the glow around it) on a
    # robust per-row profile across several columns (so clicking an arrow is fine).
    strict = track_v + 0.72 * (bar_v - track_v)
    cols = [c for c in range(bx - 30, bx + 31, 5) if box[0] <= c < box[2]]
    col = np.percentile(V[:, cols], 75, axis=1)
    top = bot = by
    while top > box[1] and col[top - 1] >= strict:
        top -= 1
    while bot < box[3] - 1 and col[bot + 1] >= strict:
        bot += 1
    h = bot - top + 1
    if bar_v - track_v >= 40 and h >= 6:
        trim = max(1, h // 6)
        reg_top = max(box[1], top - h)
        reg_bot = min(box[3], bot + h + 1)
        box[1], box[3] = reg_top, reg_bot
        cfg["bar_band"] = [top + trim - reg_top, bot - trim + 1 - reg_top]
        cfg["bar_v"] = round(thr, 1)
        band_px = img[top + trim:bot - trim + 1, box[0]:box[2]].reshape(-1, 3)
        dark = band_px[band_px.max(axis=1) < thr]
        cfg["track_color"] = [int(v) for v in np.median(dark, axis=0)] if len(dark) else None
        mode = f"brightness (bar {bar_v:.0f} vs track {track_v:.0f}, rows {top}-{bot})"
    else:
        cfg.pop("bar_band", None)
        cfg.pop("bar_v", None)
        mode = "single colour (bar/track brightness too similar)"
    cfg["reel_region"] = [box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy]
    l, r, fish = read_reel(img[box[1]:box[3], box[0]:box[2]], cfg)
    ok = l is not None and fish is not None
    return ok, f"{mode}; bar {l}..{r}, fish x {fish}"


def apply_shake_calibration(cfg, img, pt):
    cfg["shake_color"] = sample(img, *pt)
    cfg["shake_mode"] = "click"
