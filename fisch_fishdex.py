"""Fish finder data: where every fish lives, from fischipedia (fish_locations.json)."""

import difflib
import json
import os
import urllib.parse

RARITY_COLOURS = {
    "common": "#b8c7d6", "uncommon": "#4ade80", "unusual": "#a3e635", "rare": "#38bdf8",
    "legendary": "#fb923c", "mythical": "#f472b6", "exotic": "#c084fc", "secret": "#2dd4bf",
    "relic": "#fcd34d", "fragment": "#fcd34d", "gemstone": "#67e8f9", "apex": "#f87171",
    "limited": "#fde047", "special": "#fca5a5", "extinct": "#a8a29e", "divine secret": "#fde68a",
}


class FishDex:
    def __init__(self, *folders):
        self.fish, self.retrieved = {}, None
        for d in folders:
            path = os.path.join(d, "fish_locations.json")
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    self.fish, self.retrieved = data.get("fish", {}), data.get("retrieved")
                    break
                except (OSError, ValueError):
                    pass
        self.names = sorted(self.fish)
        self._lower = {n.lower(): n for n in self.names}
        self.mutations = []

    def set_mutations(self, names):
        # longest first so "Sparkling" doesn't eat part of a two-word mutation
        self.mutations = sorted({m.lower() for m in names if m}, key=len, reverse=True)

    def lookup(self, query):
        """-> (fish name, info, mutation stripped or None) or None.
        Handles caught-fish names with mutations in front ("Holly Three-eyed Fish") and typos."""
        q = " ".join(query.split()).strip()
        if not q:
            return None
        if q.lower() in self._lower:
            n = self._lower[q.lower()]
            return n, self.fish[n], None
        # strip mutation words from the front, one at a time (they can stack)
        rest, stripped = q, []
        changed = True
        while changed:
            changed = False
            low = rest.lower()
            for m in self.mutations:
                if low.startswith(m + " "):
                    stripped.append(rest[:len(m)])
                    rest = rest[len(m):].strip()
                    changed = True
                    if rest.lower() in self._lower:
                        n = self._lower[rest.lower()]
                        return n, self.fish[n], " ".join(stripped)
                    break
        close = difflib.get_close_matches(rest.lower(), list(self._lower), n=1, cutoff=0.8)
        if close:
            n = self._lower[close[0]]
            return n, self.fish[n], " ".join(stripped) or None
        return None

    @staticmethod
    def wiki(title):
        return "https://fischipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))

    @staticmethod
    def rarity_colour(rarity):
        return RARITY_COLOURS.get((rarity or "").lower(), "#e3f6ff")

    @staticmethod
    def where(info):
        """Human-friendly lines describing where / when to catch it."""
        def nice(v):
            return v.replace(";", ", ") if v else None
        rows = []
        isl = info.get("bestiary")
        spots = [s.replace("/", " \u203a ") for s in info.get("spots", [])]
        rows.append(("Island / area", isl or "?"))
        if spots:
            rows.append(("Fishing spots", "\n".join(spots[:6]) + (f"\n+{len(spots) - 6} more" if len(spots) > 6 else "")))
        if info.get("location"):
            rows.append(("Water", info["location"]))
        when = [x for x in (nice(info.get("time")), nice(info.get("weather")), nice(info.get("season"))) if x]
        if when:
            rows.append(("Best time", "  \u00b7  ".join(when)))
        if info.get("bait"):
            rows.append(("Best bait", nice(info["bait"])))
        if info.get("event"):
            rows.append(("Event", nice(info["event"])))
        if info.get("source"):
            rows.append(("Caught with", nice(info["source"])))
        def num(x):
            try:
                f = float(str(x).replace(",", ""))
                return f"{f:,.0f}" if f >= 100 else f"{f:g}"
            except (TypeError, ValueError):
                return x
        w, v = num(info.get("base_weight")), num(info.get("base_value"))
        if w or v:
            rows.append(("Weight / value", f"~{w} kg  \u00b7  {v} C$ base" if w and v else (w or v)))
        return rows
