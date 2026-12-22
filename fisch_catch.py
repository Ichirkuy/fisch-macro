"""
Catch reading + "fish until" goals for Fisch Macro.

After every catch the macro screenshots the catch-popup area, reads it with the
OCR engine built into Windows, and checks the text against your goals
(fish name, mutation, relic/item, minimum weight, or any text).
"""

import asyncio
import csv
import os
import re
import time
from difflib import SequenceMatcher

import numpy as np

try:
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    OCR_AVAILABLE = True
except Exception:  # pragma: no cover - only on systems without WinRT
    OCR_AVAILABLE = False

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        _engine = OcrEngine.try_create_from_user_profile_languages()
    return _engine


def _upscale(rgb, factor):
    return np.repeat(np.repeat(rgb, factor, axis=0), factor, axis=1)


async def _ocr_async(rgb):
    h, w = rgb.shape[:2]
    bgra = np.empty((h, w, 4), np.uint8)
    bgra[:, :, 0], bgra[:, :, 1], bgra[:, :, 2], bgra[:, :, 3] = rgb[:, :, 2], rgb[:, :, 1], rgb[:, :, 0], 255
    writer = DataWriter()
    writer.write_bytes(bgra.tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
    result = await _get_engine().recognize_async(bmp)
    return "\n".join(line.text for line in result.lines)


def ocr(rgb):
    """Reads text from an RGB numpy image. Small crops are upscaled for accuracy."""
    if not OCR_AVAILABLE or rgb.size == 0:
        return ""
    h, w = rgb.shape[:2]
    factor = 3 if h < 120 else (2 if h < 400 else 1)
    rgb = _upscale(rgb, factor) if factor > 1 else rgb
    max_dim = OcrEngine.max_image_dimension
    if max(rgb.shape[:2]) > max_dim:          # shrink very large captures
        step = int(np.ceil(max(rgb.shape[:2]) / max_dim))
        rgb = rgb[::step, ::step]
    return asyncio.run(_ocr_async(np.ascontiguousarray(rgb)))


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
def norm(text):
    return re.sub(r"[^a-z0-9.\s]", "", text.lower().replace("\n", " ")).strip()


def fuzzy_contains(haystack, needle, threshold=0.82):
    """True if needle appears in haystack, tolerating small OCR mistakes."""
    hs, nd = norm(haystack), norm(needle)
    if not nd:
        return True
    if nd in hs or nd.replace(" ", "") in hs.replace(" ", ""):
        return True
    words, n = hs.split(), max(len(nd.split()), 1)
    for size in (n, n + 1):
        for i in range(max(len(words) - size + 1, 1)):
            chunk = " ".join(words[i:i + size])
            if SequenceMatcher(None, chunk, nd).ratio() >= threshold:
                return True
    return False


def parse_weight(text):
    """Largest 'NN.N kg' number in the text, or None."""
    vals = []
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*k\s*g", text.lower()):
        try:
            vals.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return max(vals) if vals else None


def goal_label(g):
    if g.get("kind") == "catches":
        return f"Stop after {g.get('count', 1)} catches"
    if g.get("kind") == "minutes":
        return f"Stop after {g.get('count', 1)} minutes"
    parts = [p for p in (g.get("mutation"), g.get("fish")) if p]
    label = " ".join(parts) if parts else (f'text "{g["text"]}"' if g.get("text") else "any catch")
    if g.get("text") and parts:
        label += f' + "{g["text"]}"'
    if g.get("min_kg"):
        label += f" >= {g['min_kg']:g} kg"
    if g.get("count", 1) > 1:
        label += f"  x{g['count']}"
    return label


def match_goal(g, text):
    """Does this catch text satisfy a catch goal?"""
    if g.get("kind") in ("catches", "minutes"):
        return False
    for key in ("fish", "mutation", "text"):
        if g.get(key) and not fuzzy_contains(text, g[key]):
            return False
    if g.get("min_kg"):
        w = parse_weight(text)
        if w is None or w < g["min_kg"]:
            return False
    return True


class GoalTracker:
    """Counts matches per goal; says when the macro should stop."""

    def __init__(self, goals):
        self.goals = [g for g in goals if g.get("enabled", True)]
        self.hits = [0] * len(self.goals)
        self.catches = 0
        self.started = time.time()

    def on_catch(self, text):
        """Returns the goal dict that was completed by this catch, or None."""
        if text.startswith("(no new catch message"):
            return None                                  # nothing was caught
        self.catches += 1
        done = None
        for i, g in enumerate(self.goals):
            if g.get("kind") == "catches":
                if self.catches >= g.get("count", 1):
                    done = done or g
            elif match_goal(g, text):
                self.hits[i] += 1
                if self.hits[i] >= g.get("count", 1):
                    done = done or g
        return done

    def time_up(self):
        for g in self.goals:
            if g.get("kind") == "minutes" and time.time() - self.started >= g.get("count", 1) * 60:
                return g
        return None

    def progress_values(self):
        """[(done, total)] per enabled goal, for progress bars."""
        out = []
        for i, g in enumerate(self.goals):
            total = g.get("count", 1)
            if g.get("kind") == "catches":
                out.append((self.catches, total))
            elif g.get("kind") == "minutes":
                out.append((int((time.time() - self.started) / 60), total))
            else:
                out.append((self.hits[i], total))
        return out

    def progress(self):
        out = []
        for i, g in enumerate(self.goals):
            if g.get("kind") == "catches":
                out.append(f"{goal_label(g)}: {self.catches}/{g.get('count', 1)}")
            elif g.get("kind") == "minutes":
                out.append(f"{goal_label(g)}: {int((time.time() - self.started) / 60)}/{g.get('count', 1)} min")
            else:
                out.append(f"{goal_label(g)}: {self.hits[i]}/{g.get('count', 1)}")
        return out


def load_catch_data(*folders):
    """Mutation / relic / fish name lists for the goal pickers (catch_data.json)."""
    import json
    for d in folders:
        path = os.path.join(d, "catch_data.json")
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
    return {}


# --------------------------------------------------------------------------- #
# Catch log
# --------------------------------------------------------------------------- #
_CAUGHT = re.compile(r"caught\s+an?\s+([A-Za-z][^|]*?)\s+(?:at\s+)?(\d[\d,\.]*(?:\s\d+)?)\s*k\s*g[!.,\sIl]*"
                     r"(\(\s*\d[\d,]*\s*/\s*\d[\d,]*\s*\))?", re.IGNORECASE)


def catch_line(text):
    """The 'You just caught a <fish> at <w>kg! (n/m)' message from OCR text, tidied:
    '<fish>  <w> kg  (n/m)'. OCR often splits the popup into pieces, so neighbouring
    lines are stitched together; the most complete read wins. None if not found."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    pieces = []
    for i in range(len(lines)):
        for n in (1, 2, 3):
            if i + n <= len(lines):
                pieces.append(" ".join(lines[i:i + n]))
    best = None
    for raw in pieces:
        parts = re.split(r"caught\s+an?\s+", raw, flags=re.IGNORECASE)
        if len(parts) > 2:
            raw = "caught a " + parts[-1]          # stacked popups: the newest catch is the last one
        m = _CAUGHT.search(raw)
        if not m:
            continue
        name = re.sub(r"\s+", " ", m.group(1)).strip(" .,!")
        name = re.sub(r"^(?:you\s+just\s+caught\s+an?\s+)+", "", name, flags=re.IGNORECASE)   # stacked popups
        name = re.split(r"current\s*bait|you\s+just\s+caught", name, flags=re.IGNORECASE)[0].strip(" .,:!")
        if not name:
            continue
        if not re.search(r"[A-Za-z]{3}", name) or len(name) > 60:
            continue
        weight = re.sub(r"\s+", ".", m.group(2).strip()).rstrip(".,")    # OCR reads "2.8" as "2 8"
        count = (m.group(3) or "").replace(" ", "")
        name = snap_name(name)
        cand = f"{name}  {weight} kg" + (f"  {count}" if count else "")
        clean = sum(c.isalpha() or c in " -'" for c in name) / len(name)
        score = clean * 10 + (3 if count else 0) + min(len(name), 30) / 10
        if best is None or score > best[0]:
            best = (score, cand)
    return best[1] if best else None


_NAMES = {"fish": None, "mut": None}


def _known_names():
    if _NAMES["fish"] is None:
        import sys
        here = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
        data = load_catch_data(here, getattr(sys, "_MEIPASS", here))
        _NAMES["fish"] = {re.sub(r"[^a-z]", "", n.lower()): n for n in data.get("fish_names", []) if n}
        _NAMES["mut"] = {re.sub(r"[^a-z]", "", m["name"].lower()): m["name"]
                         for m in data.get("mutations", []) if m.get("name")}
    return _NAMES["fish"], _NAMES["mut"]


def snap_name(raw):
    """OCR'd '<mutations> <fish>' -> the real names ("LevitasSantawalrus" -> "Levitas Santa
    Walrus"). The fish is matched against the END of the text, then known mutations are
    peeled off the front. Returns the input unchanged if nothing matches well."""
    fish, muts = _known_names()
    s = re.sub(r"[^a-z]", "", raw.lower())
    if len(s) < 3 or not fish:
        return raw
    best = None                                      # (score, fish key, chars used)
    for key in fish:
        n = len(key)
        if n > len(s) + 2 or n < 3:
            continue
        for d in (0, -1, 1, -2, 2):                  # OCR may drop/add a letter or two
            m = n + d
            if m < 3 or m > len(s):
                continue
            tail = s[-m:]
            sm = SequenceMatcher(None, tail, key)
            if sm.real_quick_ratio() < 0.8 or sm.quick_ratio() < 0.8:
                continue
            r = sm.ratio()
            # prefer the LONGER real fish name ("Evergreen Eel" over "Eel"); for one fish,
            # the cut that matches best (so mutation letters in front aren't swallowed)
            if r >= 0.84 and (best is None or (len(key), r) > (len(best[1]), best[0])):
                best = (r, key, m)
    if not best:
        return raw
    _, key, used = best
    prefix, words = s[:len(s) - used], []
    while len(prefix) >= 3:                          # peel known mutations off the front
        for k in sorted(muts, key=len, reverse=True):
            if len(k) >= 3 and (prefix.startswith(k) or SequenceMatcher(None, prefix[:len(k)], k).ratio() >= 0.85):
                words.append(muts[k]); prefix = prefix[len(k):]
                break
        else:
            break
    return " ".join(words + [fish[key]])


def first_line(text):
    """What to show for a catch: the tidy catch message, or a short note."""
    if text.startswith("(no new catch message"):
        return text
    return catch_line(text) or "(couldn't read the catch message)"


def append_log(folder, text, matched=None):
    path = os.path.join(folder, "catch_log.csv")
    new = not os.path.exists(path)
    try:
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "text", "weight_kg", "goal_hit"])
            line = catch_line(text)
            shown = line or text.replace("\n", " | ")[:300]
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), shown,
                        parse_weight(line or text) or "", goal_label(matched) if matched else ""])
    except OSError:
        pass
