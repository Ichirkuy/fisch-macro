"""
Rod-specific mechanics for Fisch Macro.

Building blocks (all stored per rod in profile["mech"]):
  cues       - "when THIS color shows up in THIS box, do X" (press Shift, right-click,
               both clicks, click a point, or steer the bar AWAY from the fish)
  intervals  - "do X every N seconds" (during the reel, or before each cast)
  meter      - read a charge/static meter's fill and release / tap / spend at a threshold
  avoid      - colored hazards near the reel bar the bar must dodge (meteors, slashes,
               the dark fish)
  seek       - colored markers the bar should cover instead of / as well as the fish
  reel2      - a second reel bar sharing the same mouse button (two-fish rods)
  rhythm     - 4-lane falling-note minigame (Tranquility Rod)

RECIPES say which blocks each rod needs and walk the user through calibrating them.
"""

import copy
import time

import numpy as np

# --------------------------------------------------------------------------- #
# Recipes
# --------------------------------------------------------------------------- #
# A step: what to have on screen when pressing F7 ("say"), what to pick on the
# frozen screenshot ("picks"), and where to store it ("store", "idx").

RECIPES = {
    "Black Fairy": {
        "summary": "Presses Shift when the Soul Judgement indicator reaches the centre.",
        "mech": {"cues": [{"action": "shift", "cooldown": 3.0}]},
        "steps": [{"say": "a Soul Judgement indicator", "store": "cue", "idx": 0, "picks": [
            ("rect", "Drag a small box over the CENTRE target spot"),
            ("point", "Click the moving indicator")]}],
    },
    "Record Breaker": {
        "summary": "Presses Shift when the timing marker reaches the sweet spot.",
        "mech": {"cues": [{"action": "shift", "cooldown": 2.0}]},
        "steps": [{"say": "the timing check", "store": "cue", "idx": 0, "picks": [
            ("rect", "Drag a small box over the HIT / sweet spot"),
            ("point", "Click the moving timing marker")]}],
    },
    "Oppressor": {
        "summary": "Moves the bar onto the projectile's landing marker and presses Shift to parry.",
        "mech": {"cues": [{"action": "shift", "cooldown": 1.0}], "seek_mode": "instead", "seek_hold": 0.5},
        "steps": [{"say": "an incoming projectile and its landing marker", "store": "seek_cue", "idx": 0, "picks": [
            ("point", "Click the LANDING marker"),
            ("rect", "Drag a thin box just above the bar where the projectile is when you should parry"),
            ("point", "Click the projectile")]}],
    },
    "Dutchman's Rod": {
        "summary": "Presses Shift every 7 s during the reel to launch stored fish.",
        "mech": {"intervals": [{"action": "shift", "every": 7.0, "first": 2.5, "phase": "reel"}]},
        "steps": [],
    },
    "Steampunk Rod": {
        "summary": "Presses left+right click together before each cast to release the Kinetic Meter.",
        "mech": {"intervals": [{"action": "both_clicks", "every": 0.0, "first": 0.0, "phase": "cast"}]},
        "steps": [],
    },
    "Xorcist": {
        "summary": "Right-clicks whenever the Static bar is at least 25% full.",
        "mech": {"meter": {"mode": "spend", "threshold": 0.25, "action": "rclick", "cooldown": 0.4}},
        "steps": [{"say": "the Static bar partly filled", "store": "meter", "picks": [
            ("rect", "Drag a box around the WHOLE Static bar (empty part too)"),
            ("point", "Click the FILLED part of the bar")]}],
    },
    "Cupid's Bow": {
        "summary": "Releases the click when the charge meter is above 80% with the fish in the bar.",
        "mech": {"meter": {"mode": "release_above", "threshold": 0.8}},
        "steps": [{"say": "the charge meter partly filled", "store": "meter", "picks": [
            ("rect", "Drag a box around the WHOLE charge meter"),
            ("point", "Click the FILLED part of the meter")]}],
    },
    "Maelstrom": {
        "summary": "Releases the click when the charge meter is above 80% with the fish in the bar.",
        "mech": {"meter": {"mode": "release_above", "threshold": 0.8}},
        "steps": [{"say": "the charge meter partly filled", "store": "meter", "picks": [
            ("rect", "Drag a box around the WHOLE charge meter"),
            ("point", "Click the FILLED part of the meter")]}],
    },
    "Apollo's Sunshot": {
        "summary": "Taps when the charge meter is full and the bar is over the fish.",
        "mech": {"meter": {"mode": "tap_when_full", "threshold": 0.97}},
        "steps": [{"say": "the charge meter partly filled", "store": "meter", "picks": [
            ("rect", "Drag a box around the WHOLE charge meter"),
            ("point", "Click the FILLED part of the meter")]}],
    },
    "Acidgrinder": {
        "summary": "Charge builds while the macro holds; nothing extra to set up.",
        "mech": {}, "steps": [],
    },
    "Sand Castle Caster": {
        "summary": "Charge builds while the macro holds; nothing extra to set up.",
        "mech": {}, "steps": [],
    },
    "Snowman Rod": {
        "summary": "Charge builds while the macro holds; nothing extra to set up.",
        "mech": {}, "steps": [],
    },
    "Meteoric Rod": {
        "summary": "Dodges falling meteors with the bar while staying near the fish.",
        "mech": {"avoid_pad": 80},
        "steps": [{"say": "a meteor (or its warning) on the minigame", "store": "avoid", "picks": [
            ("point", "Click the meteor / its warning marker")]}],
    },
    "MiguRod": {
        "summary": "Dodges Chimera's Wrath slashes with the bar.",
        "mech": {"avoid_pad": 60},
        "steps": [{"say": "the slash warnings", "store": "avoid", "picks": [
            ("point", "Click a slash warning")]}],
    },
    "Remembrance": {
        "summary": "Keeps the WHITE fish in the bar and the DARK fish out.",
        "mech": {"avoid_pad": 0},
        "steps": [{"say": "the minigame with both fish", "store": "avoid", "picks": [
            ("point", "Click the DARK fish (calibrate the reel bar on the WHITE fish)")]}],
    },
    "Halibut Harpoon": {
        "summary": "Keeps both the fish and the '!' landing zone inside the bar. Never presses Q.",
        "mech": {"seek_mode": "with_fish", "seek_hold": 0.3},
        "steps": [{"say": "a '!' landing marker", "store": "seek", "picks": [
            ("point", "Click the '!' landing marker")]}],
    },
    "Noiseform": {
        "summary": "Moves the bar onto the flashed correct zone before the beam strikes.",
        "mech": {"seek_mode": "instead", "seek_hold": 2.5, "avoid_pad": 30},
        "steps": [{"say": "a flashing CORRECT zone", "store": "seek", "picks": [
            ("point", "Click the flashing correct zone")]}],
    },
    "Nutcracker Caster": {
        "summary": "Moves the bar off the fish while the nutcracker winds up.",
        "mech": {"cues": [{"action": "avoid_fish", "hold": 1.7, "cooldown": 0.0}]},
        "steps": [{"say": "the nutcracker wind-up", "store": "cue", "idx": 0, "picks": [
            ("rect", "Drag a box over where the wind-up indicator appears"),
            ("point", "Click the wind-up indicator")]}],
    },
    "Ancient Idol Rod": {
        "summary": "During Idol's Curse (reversed progress) keeps the fish OUT of the bar; adapts to inverted states.",
        "mech": {"cues": [{"action": "avoid_fish", "hold": 0.3, "cooldown": 0.0}]},
        "profile": {"auto_invert": True},
        "steps": [{"say": "the Idol's Curse state (purple)", "store": "cue", "idx": 0, "picks": [
            ("rect", "Drag a box over the part of the minigame that turns purple"),
            ("point", "Click the purple curse colour")]}],
    },
    "Bellona's Waraxe": {
        "summary": "Watches both reel bars and steers for the fish that is furthest out.",
        "mech": {},
        "steps": [{"say": "BOTH reel minigames", "store": "reel2", "picks": [
            ("rect", "Drag a box around the SECOND reel track (the one you did NOT calibrate)")]}],
    },
    "Floatie Rod": {
        "summary": "Uses a tall detection box so the bar is followed as it rises and falls.",
        "mech": {},
        "steps": [{"say": "the reel minigame", "store": "reel_region", "picks": [
            ("rect", "Drag a TALL box covering the track's full vertical travel (top to bottom)")]}],
    },
    "Splitbranch Twig": {
        "summary": "Clicks your chosen fish when the pick-a-fish popup appears.",
        "mech": {"cues": [{"action": "click_point", "cooldown": 3.0, "phase": "any"}]},
        "steps": [{"say": "the pick-a-fish popup", "store": "cue_click", "idx": 0, "picks": [
            ("rect", "Drag a box over part of the popup"),
            ("point", "Click a solid colour of the popup"),
            ("point", "Click the fish option the macro should pick")]}],
    },
    "Tranquility Rod": {
        "summary": "Plays the 4-lane rhythm game: taps each lane's key when a note hits the line.",
        "mech": {"rhythm": {"keys": "dfjk", "tolerance": 30}},
        "steps": [{"say": "the rhythm game with a note on screen", "store": "rhythm", "picks": [
            ("point", "Click lane 1 (leftmost) on the HIT line"),
            ("point", "Click lane 2 on the HIT line"),
            ("point", "Click lane 3 on the HIT line"),
            ("point", "Click lane 4 on the HIT line"),
            ("point", "Click a NOTE")]}],
    },
    "Poseidon's Lance": {
        "summary": "Keeps the fish tightly centred for impale slashes. Never presses Q.",
        "mech": {}, "profile": {"deadzone": 0}, "steps": [],
    },
    "Lemonade Serenade": {
        "summary": "The shrinking bar is measured live; nothing extra to set up.",
        "mech": {}, "steps": [],
    },
    "Santa's Wishkeeper": {
        "summary": "The shrinking bar is measured live; nothing extra to set up.",
        "mech": {}, "steps": [],
    },
}


def recipe_template(rod_name):
    r = RECIPES.get(rod_name)
    return copy.deepcopy(r["mech"]) if r else {}


def needs_setup(profile, rod_name):
    """True if the rod has calibration steps that haven't been done."""
    r = RECIPES.get(rod_name)
    return bool(r and r["steps"] and not profile.get("mech", {}).get("_ready"))


def _sample(img, x, y):
    patch = img[max(y - 1, 0):y + 2, max(x - 1, 0):x + 2].reshape(-1, 3)
    return [int(v) for v in patch.mean(axis=0)]


def apply_step(profile, rod_name, step, img, mon, picks):
    """Stores one calibration step's picks into profile['mech'] (or profile)."""
    mech = profile.setdefault("mech", recipe_template(rod_name))
    ox, oy = mon["left"], mon["top"]

    def rect(b):
        return [b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy]

    def pt(p):
        return [p[0] + ox, p[1] + oy]

    kind = step["store"]
    if kind in ("cue", "cue_click"):
        cue = mech.setdefault("cues", [{}])[step["idx"]]
        cue["region"], cue["color"] = rect(picks[0]), _sample(img, *picks[1])
        if kind == "cue_click":
            cue["point"] = pt(picks[2])
    elif kind == "seek_cue":
        mech["seek_color"] = _sample(img, *picks[0])
        cue = mech.setdefault("cues", [{}])[step["idx"]]
        cue["region"], cue["color"] = rect(picks[1]), _sample(img, *picks[2])
    elif kind == "meter":
        mech.setdefault("meter", {}).update(region=rect(picks[0]), color=_sample(img, *picks[1]))
    elif kind == "avoid":
        mech["avoid_color"] = _sample(img, *picks[0])
    elif kind == "seek":
        mech["seek_color"] = _sample(img, *picks[0])
    elif kind == "reel2":
        mech["reel_region2"] = rect(picks[0])
    elif kind == "reel_region":
        profile["reel_region"] = rect(picks[0])
    elif kind == "rhythm":
        rh = mech.setdefault("rhythm", {"keys": "dfjk", "tolerance": 30})
        rh["lanes"] = [pt(p) for p in picks[:4]]
        rh["note_color"] = _sample(img, *picks[4])


# --------------------------------------------------------------------------- #
# Runtime
# --------------------------------------------------------------------------- #
def _mask(img, rgb, tol):
    diff = np.abs(img.astype(np.int16) - np.array(rgb, dtype=np.int16))
    return np.all(diff <= tol, axis=2)


class MechRuntime:
    """Evaluated by the Macro each frame. `io` supplies grab/press/click helpers."""

    def __init__(self, cfg, io, log):
        self.cfg, self.io, self.log = cfg, io, log
        self.m = cfg.get("mech") or {}
        self.tol = cfg.get("color_tolerance", 20)
        self.cues = [c for c in self.m.get("cues", []) if c.get("region") and c.get("color")]
        self.intervals = self.m.get("intervals", [])
        meter = self.m.get("meter") or {}
        self.meter = meter if meter.get("region") and meter.get("color") else None
        self.rhythm = self.m.get("rhythm") if (self.m.get("rhythm") or {}).get("lanes") else None
        self.reel2 = self.m.get("reel_region2")
        self.avoid_until = 0.0
        self.seek_x, self.seek_until = None, 0.0
        self.last_cue = {}
        self.last_interval = {}
        self.last_meter = 0.0
        self.reel_started = time.perf_counter()

    @property
    def active(self):
        return bool(self.cues or self.intervals or self.meter or self.rhythm or self.reel2
                    or self.m.get("avoid_color") or self.m.get("seek_color"))

    def start_reel(self):
        now = time.perf_counter()
        self.reel_started = now
        self.avoid_until, self.seek_x, self.seek_until = 0.0, None, 0.0
        self.last_interval = {i: now - iv.get("every", 0) + iv.get("first", 0)
                              for i, iv in enumerate(self.intervals)}

    # ---- actions ------------------------------------------------------- #
    def _do(self, action, cue=None):
        if action == "shift":
            self.io.press_key("shift")
        elif action == "rclick":
            self.io.right_click()
        elif action == "both_clicks":
            self.io.both_clicks()
        elif action == "click_point" and cue and cue.get("point"):
            self.io.click_at(*cue["point"])
        elif action == "avoid_fish":
            self.avoid_until = time.perf_counter() + cue.get("hold", 0.5)

    def run_cast_intervals(self):
        for iv in self.intervals:
            if iv.get("phase") == "cast":
                self._do(iv["action"])

    def poll(self, phase):
        """Checks cues and timed actions. phase: 'reel' or 'shake'."""
        now = time.perf_counter()
        for i, cue in enumerate(self.cues):
            if phase != "reel" and cue.get("phase") != "any":
                continue
            if now - self.last_cue.get(i, 0) < cue.get("cooldown", 1.0):
                continue
            img = self.io.grab(cue["region"])
            if _mask(img, cue["color"], cue.get("tolerance", self.tol)).sum() >= cue.get("min_px", 4):
                self.last_cue[i] = now
                self._do(cue["action"], cue)
        if phase == "reel":
            for i, iv in enumerate(self.intervals):
                if iv.get("phase", "reel") == "reel" and iv.get("every") and \
                        now - self.last_interval.get(i, now) >= iv["every"]:
                    self.last_interval[i] = now
                    self._do(iv["action"])

    def meter_fill(self):
        if not self.meter:
            return None
        img = self.io.grab(self.meter["region"])
        mask = _mask(img, self.meter["color"], self.meter.get("tolerance", self.tol))
        h, w = mask.shape
        return float(mask.any(axis=0).sum() / w) if w >= h else float(mask.any(axis=1).sum() / h)

    def meter_override(self, fish_in_bar):
        """Returns None (no override), 'release', or 'tap'."""
        fill = self.meter_fill()
        if fill is None:
            return None
        mode, thr = self.meter.get("mode"), self.meter.get("threshold", 0.8)
        now = time.perf_counter()
        if mode == "spend" and fill >= thr and now - self.last_meter > self.meter.get("cooldown", 0.5):
            self.last_meter = now
            self._do(self.meter.get("action", "rclick"))
        elif mode == "release_above" and fill >= thr and fish_in_bar:
            return "release"
        elif mode == "tap_when_full" and fill >= thr and fish_in_bar and now - self.last_meter > 0.6:
            self.last_meter = now
            return "tap"
        return None

    def avoiding_fish(self):
        return time.perf_counter() < self.avoid_until

    def scan_extras(self, region):
        """Hazard columns and seek marker x, relative to region's left edge."""
        hazards = None
        pad = self.m.get("avoid_pad", 40)
        l, t, r, b = region
        if self.m.get("avoid_color") or self.m.get("seek_color"):
            img = self.io.grab([l, max(t - pad, 0), r, b + 10])
            if self.m.get("avoid_color"):
                cols = np.nonzero(_mask(img, self.m["avoid_color"], self.tol).sum(axis=0) >= 2)[0]
                hazards = cols if cols.size else None
            if self.m.get("seek_color"):
                cols = np.nonzero(_mask(img, self.m["seek_color"], self.tol).sum(axis=0) >= 2)[0]
                now = time.perf_counter()
                if cols.size:
                    self.seek_x, self.seek_until = float(np.median(cols)), now + self.m.get("seek_hold", 0.5)
                elif now > self.seek_until:
                    self.seek_x = None
        return hazards, self.seek_x

    def choose_target(self, fish, c, width, track_w, hazards, seek):
        """Where the bar centre should go this frame."""
        target = fish
        if seek is not None:
            target = seek if self.m.get("seek_mode") == "instead" else (fish + seek) / 2
        blocked = [] if hazards is None else list(hazards)
        if self.avoiding_fish():
            blocked += [fish - 3, fish, fish + 3]
            target = c  # don't wander, just get clear of the fish
        if not blocked:
            return target
        half = width / 2
        blocked = np.array(blocked, dtype=float)
        best, best_cost = target, None
        for cand in np.arange(half, max(track_w - half, half + 1), 2.0):
            hit = np.any((blocked > cand - half - 4) & (blocked < cand + half + 4))
            cost = abs(cand - target) + (10000 if hit else 0)
            if best_cost is None or cost < best_cost:
                best, best_cost = cand, cost
        return best
