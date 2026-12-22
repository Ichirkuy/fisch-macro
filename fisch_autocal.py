"""
Automatic reel calibration - finds Fisch's reel minigame on screen with no clicks.

What it looks for (from Fisch's real UI):
  * the CONTROL BAR: a long, very bright horizontal rectangle (rainbow gradient, but
    always near-max brightness) whose left/right edges line up over many rows;
  * the TRACK: a darker, uniform strip continuing the bar's rows on either side, the
    whole thing roughly centred horizontally on the screen;
  * the FISH: the icon drawn over it - a dark notch cutting through the bright bar, or
    an odd-coloured blob on the plain track. Its colour is sampled from there.

The result feeds the same calibration routine the manual clicks use.
"""

import numpy as np


def _runs(mask):
    """(start, end) of every True run in a 1-D bool array."""
    if not mask.any():
        return []
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0] - 1
    return list(zip(starts, ends))


def _merge(runs, gap):
    out = []
    for s, e in runs:
        if out and s - out[-1][1] - 1 <= gap:
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _bar_candidates(V, y0, y1, min_w, bright, gap):
    """Rectangles of bright pixels whose row-runs share the same left/right edges.
    Small gaps (the fish icon cutting through the bar) are bridged."""
    rows = []
    for y in range(y0, y1):
        runs = [r for r in _merge(_runs(V[y] >= bright), gap) if r[1] - r[0] + 1 >= min_w]
        rows.append((y, runs))
    cands = []
    open_groups = []   # [top, bottom, l, r]
    for y, runs in rows:
        nxt = []
        for g in open_groups:
            match = [r for r in runs if abs(r[0] - g[2]) <= 8 and abs(r[1] - g[3]) <= 8]
            if match:
                g[1] = y
                nxt.append(g)
                runs = [r for r in runs if r not in match[:1]]
            else:
                cands.append(tuple(g))
        for r in runs:
            nxt.append([y, y, int(r[0]), int(r[1])])
        open_groups = nxt
    cands.extend(tuple(g) for g in open_groups)
    # merge vertically stacked pieces of the same bar (bright top half + slightly
    # dimmer bottom half come out as separate groups)
    cands.sort()
    merged = []
    for c in cands:
        for i, m in enumerate(merged):
            if abs(c[2] - m[2]) <= 10 and abs(c[3] - m[3]) <= 10 and c[0] - m[1] <= 14:
                merged[i] = (m[0], max(m[1], c[1]), min(m[2], c[2]), max(m[3], c[3]))
                break
        else:
            merged.append(c)
    return merged


def _track_extent(img, V, top, bot, l, r, W):
    """Walks outward from the bar along its rows while the colour matches the track."""
    h = bot - top + 1
    rows = img[top + h // 4:bot - h // 4 + 1].astype(np.int16)   # middle rows: skip borders/glow
    col_med = np.median(rows, axis=0)                          # median colour per column
    col_v = col_med.max(axis=1)
    sides = []
    for start, step in ((l - 14, -1), (r + 14, 1)):
        start = max(0, min(W - 1, start))
        ref = col_med[start]
        run = col_med[start].astype(float)          # running colour: follows slow changes
        n, x, misses = 0, start, 0
        while 0 <= x < W:
            jump = np.abs(col_med[x] - run).max()
            if jump > 34 or col_v[x] > col_v[start] + 60:
                misses += 1                         # tolerate a few odd columns (icons)
                if misses > 6:
                    break
            else:
                misses = 0
                run = 0.9 * run + 0.1 * col_med[x]
            x += step
            n += 1
        sides.append((max(n - misses, 0), ref))
    return sides, col_med


def find_reel(img):
    """Returns {"box", "bar_pt", "fish_pt", "score"} in image pixels, or None."""
    H, W = img.shape[:2]
    V = img.max(axis=2)
    min_w = max(int(0.05 * W), 40)
    best = None
    for bright in (235, 210):
        for top, bot, l, r in _bar_candidates(V, int(0.35 * H), int(0.98 * H), min_w, bright, int(0.03 * W)):
            h = bot - top + 1
            bw = r - l + 1
            if not (0.008 * H <= h <= 0.08 * H) or bw > 0.75 * W or bw < 4 * h:
                continue                     # the bar is a wide, flat rectangle
            if (top + bot) / 2 < 0.5 * H:
                continue                     # Fisch draws the reel in the lower half
            (nl, refl), (nr, refr), = _track_extent(img, V, top, bot, l, r, W)[0]
            bar_v = float(np.median(V[top:bot + 1, l:r + 1]))
            # the track: dark and long on at least one side (bar can sit on a wall)
            dark_l = nl >= 0.03 * W and refl.max() < bar_v - 50
            dark_r = nr >= 0.03 * W and refr.max() < bar_v - 50
            if not (dark_l or dark_r):
                continue
            tl = l - 14 - (nl if dark_l else 0)
            tr = r + 14 + (nr if dark_r else 0)
            centre_off = abs((tl + tr) / 2 - W / 2) / W
            if centre_off > 0.15 or (tr - tl) < max(0.2 * W, 1.25 * bw):
                continue                     # real reel tracks are long and centred
            # the track is a thin strip: just above/below it the screen looks different
            side_cols = np.r_[max(int(tl), 0):max(l - 10, 0), min(r + 10, W):min(int(tr), W)]
            strip = 0.0
            if side_cols.size >= 10:
                inside = np.median(V[top:bot + 1][:, side_cols])
                above = np.median(V[max(top - h // 2 - 4, 0):max(top - 4, 1)][:, side_cols])
                below = np.median(V[min(bot + 4, H - 1):min(bot + h // 2 + 4, H)][:, side_cols])
                strip = min(abs(float(above) - inside), abs(float(below) - inside))
            if strip < 12:
                continue
            score = ((tr - tl) / W + h / H * 2 - centre_off * 2 + (0.3 if dark_l and dark_r else 0)
                     + min(strip, 60) / 100 + (top + bot) / 2 / H * 0.3)
            if best is None or score > best["score"]:
                best = {"score": score, "bar": (top, bot, l, r), "track": (int(tl), int(tr)), "bar_v": bar_v}
        if best:
            break
    if best is None:
        return None
    top, bot, l, r = best["bar"]
    tl, tr = best["track"]
    h = bot - top + 1
    box = (max(tl - 8, 0), max(top - 2 * h, 0), min(tr + 8, W), min(bot + 2 * h, H))
    # a point on the bar's bright core, away from the arrow icons near its ends
    core_rows = np.nonzero(np.median(V[top:bot + 1, l:r + 1], axis=1) >= best["bar_v"] - 5)[0]
    by = top + int(core_rows[len(core_rows) // 2]) if core_rows.size else (top + bot) // 2
    bx = l + (r - l) // 4
    fish_pt = find_fish(img, (top, bot), (tl, tr), (l, r), best["bar_v"])
    return {"box": box, "bar_pt": (bx, by), "fish_pt": fish_pt, "score": best["score"],
            "bar": (l, r), "track": (tl, tr)}


def find_fish(img, rows, track, bar, bar_v):
    """Locates the fish icon on the track and returns a point on its body (or None)."""
    top, bot = rows
    tl, tr = track
    l, r = bar
    h = bot - top + 1
    band = img[top + h // 5:bot - h // 5 + 1, tl:tr].astype(np.int16)
    V = band.max(axis=2)
    medV = np.median(V, axis=0)
    track_cols = [c for c in range(band.shape[1]) if not (l - tl - 4 <= c <= r - tl + 4)]
    if not track_cols:
        return None
    track_col = np.median(band[:, track_cols].reshape(-1, 3), axis=0)
    diff = np.abs(np.median(band, axis=0) - track_col).max(axis=1)
    odd = np.zeros(band.shape[1], bool)
    inbar = np.zeros(band.shape[1], bool)
    inbar[max(l - tl, 0):max(r - tl + 1, 0)] = True
    thr = (bar_v + float(np.median(V[:, track_cols]))) / 2
    lowV = np.percentile(V, 25, axis=0)
    odd[inbar] = lowV[inbar] < thr                 # dark notch through the bright bar (>=25% of rows)
    odd[~inbar] = diff[~inbar] > 45                 # odd colour on the plain track
    # the bar's own rounded ends look "odd" for a few pixels - ignore runs touching them
    cands = []
    for s, e in _runs(odd):
        w = e - s + 1
        ends = 0.025 * (tr - tl)                    # skip the track's end markers
        if 3 <= w <= 0.08 * (tr - tl) and not (abs(s - (l - tl)) <= 3 or abs(e - (r - tl)) <= 3) \
                and s > ends and e < (tr - tl) - ends:
            cands.append((w, s, e))
    if not cands:
        return None
    # The fish icon is TALL - it sticks out above and below the track. The bar's own
    # arrow icons (and other notches) stay inside it. Score each candidate by how much
    # its columns differ from neighbouring columns in the rows just outside the track.
    H, W = img.shape[:2]
    outside = np.r_[max(top - h, 0):max(top - 3, 0), min(bot + 3, H):min(bot + h, H)]
    best, best_score = None, 0.0
    for w, s, e in cands:
        a, b = tl + s, tl + e + 1
        mid = img[outside][:, a:b].astype(np.int16).mean(axis=1)
        pad = max(12, w)
        left = img[outside][:, max(a - pad - 6, 0):max(a - 6, 1)].astype(np.int16).mean(axis=1)
        right = img[outside][:, min(b + 6, W - 1):min(b + pad + 6, W)].astype(np.int16).mean(axis=1)
        score = min(np.abs(mid - left).mean(), np.abs(mid - right).mean())
        if score > best_score:
            best, best_score = (s, e), score
    if best is None or best_score < 12:
        return None
    s, e = best
    xs = slice(tl + s, tl + e + 1)
    # sample the icon's body colour: saturated, not near-white, not track-like
    region = img[max(top - h, 0):bot + h + 1, xs].astype(np.int16)
    px = region.reshape(-1, 3)
    sat = px.max(axis=1) - px.min(axis=1)
    keep = (sat > 50) & (px.min(axis=1) < 190) & (np.abs(px - track_col).max(axis=1) > 45)
    if keep.sum() < 10:
        return None
    body = np.median(px[keep], axis=0)
    d = np.abs(region - body).max(axis=2)
    ys, xs_ = np.nonzero(d <= 20)
    if ys.size == 0:
        return None
    i = len(ys) // 2
    return (int(tl + s + xs_[i]), int(max(top - h, 0) + ys[i]))

# --------------------------------------------------------------------------- #
# Multi-frame auto-calibration
# --------------------------------------------------------------------------- #
def calibrate_from_frames(frames, cfg, apply_calibration, read_reel):
    """frames: list of full-screen RGB images taken ~0.15 s apart during a reel.

    Picks the bar/track from the frames' consensus, then picks the fish colour that
    behaves like the fish across ALL frames: found in most of them, and moving
    independently of the bar (scenery stays put; the bar's arrow icons move exactly
    with the bar). Returns (ok, message)."""
    results = [(f, find_reel(f)) for f in frames]
    results = [(f, r) for f, r in results if r is not None]
    if len(results) < max(2, len(frames) // 2):
        return False, "reel not found"
    # consensus track: median of the detected track ends
    tls = sorted(r["track"][0] for _, r in results)
    trs = sorted(r["track"][1] for _, r in results)
    tl, tr = tls[len(tls) // 2], trs[len(trs) // 2]
    ref_img, ref = min(results, key=lambda fr: abs(fr[1]["track"][0] - tl) + abs(fr[1]["track"][1] - tr))
    box = (min(r["box"][0] for _, r in results), ref["box"][1], max(r["box"][2] for _, r in results), ref["box"][3])

    candidates = [tuple(int(v) for v in img[p[1], p[0]]) for img, r in results
                  if (p := r["fish_pt"]) is not None]
    best_colour, best_hits = None, 0
    for colour in candidates:
        test = dict(cfg)
        ok, _ = apply_calibration(test, ref_img, {"left": 0, "top": 0}, box, ref["bar_pt"], None)
        test["fish_color"] = list(colour)
        reg = test["reel_region"]
        xs, offs = [], []
        for img, _ in results:
            l, r_, fx = read_reel(img[reg[1]:reg[3], reg[0]:reg[2]], test)
            if fx is not None and l is not None:
                xs.append(fx)
                offs.append(fx - (l + r_) / 2)
        if len(xs) < max(2, int(0.6 * len(results))):
            continue
        static = np.std(xs) < 3 and len(results) > 2
        rides_bar = np.std(offs) < 3 and len(results) > 2
        if static or rides_bar:
            continue                        # scenery, or the bar's own arrow icon
        if len(xs) > best_hits:
            best_colour, best_hits = colour, len(xs)

    _, info = apply_calibration(cfg, ref_img, {"left": 0, "top": 0}, box, ref["bar_pt"], None)
    reg = cfg["reel_region"]
    ok = "bar_band" in cfg and read_reel(ref_img[reg[1]:reg[3], reg[0]:reg[2]], cfg)[0] is not None
    if best_colour is not None:
        cfg["fish_color"] = list(best_colour)
        fish_msg = f"fish colour {list(best_colour)} (seen in {best_hits}/{len(results)} frames)"
    else:
        cfg["fish_color"] = None
        fish_msg = "fish colour not settled - using shape detection"
    return ok, f"auto-calibrated: {info}; {fish_msg}"
