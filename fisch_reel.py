"""Reel reader v3: works from the reel's STRUCTURE, not its colours.

The track rows are split into flat horizontal segments; the bar is the bright
group that sits on dark track segments, the track span is learned from the
dark|bar|dark pattern, and a fish drawn as a solid dark line is found directly.
Tested on 2,600 real frames (icy map with a pale bar) and the rainbow reel."""
import numpy as np


def runs(mask):
    if not mask.any():
        return []
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0] - 1))


def black_line(img, band, prev=None):
    """Fish drawn as a solid dark vertical line through the reel (taller than the track)."""
    h = img.shape[0]
    y0, y1 = max(band[0] - 10, 0), min(band[1] + 10, h)
    sub = img[y0:y1]
    R, G, B = sub[..., 0].astype(np.int16), sub[..., 1].astype(np.int16), sub[..., 2].astype(np.int16)
    k = (sub.max(axis=2) < 32) | ((R < 22) & (G > B + 8))      # black, or where the green fishing line covers it
    blk = k.mean(axis=0)
    out_ = np.maximum(k[:10].mean(axis=0), k[-10:].mean(axis=0))   # sticks out above/below the track
    cand = [(s, e) for s, e in runs((blk > 0.3) & (out_ > 0.5)) if 3 <= e - s + 1 <= 30]
    if not cand:
        return None
    if prev is not None and len(cand) > 1:
        cand.sort(key=lambda c: abs((c[0] + c[1]) / 2 - prev))
    s, e = cand[0]
    return (s + e) / 2, (s, e)


def segments(img, band, wild=None, jump=14.0, flat_sd=16.0):
    """Splits the track rows into flat, evenly-coloured horizontal segments."""
    b0, b1 = band
    if b1 - b0 > 8:
        b0, b1 = b0 + 2, b1 - 2
    rows = img[b0:b1].astype(np.float32).mean(axis=2)
    col = rows.mean(axis=0)
    # flat = evenly coloured top-to-bottom. A thin diagonal fishing line only touches a
    # few rows of each column, so also accept columns where nearly all rows match the median.
    med = np.median(rows, axis=0)
    flat = (rows.std(axis=0) < flat_sd) | ((np.abs(rows - med) > 20).mean(axis=0) < 0.15)
    if wild is not None:
        flat = flat & ~wild
    W = col.size
    hd = np.r_[0.0, np.median(np.abs(np.diff(rows, axis=1)), axis=0)]   # profile change vs previous column
    segs = []
    s = None
    for x in range(W):
        if not flat[x]:
            if s is not None:
                segs.append((s, x - 1)); s = None
            continue
        if s is None:
            s = x
        elif hd[x] > jump:
            segs.append((s, x - 1)); s = x
    if s is not None:
        segs.append((s, W - 1))
    out = [(a, b, float(col[a:b + 1].mean())) for a, b in segs if b - a + 1 >= 4]
    return out, col, flat


def see_through(img, band, col):
    """The track is a SEE-THROUGH dark strip: over dark water it looks ~35, over bright snow
    ~65 - one absolute darkness can't describe it. What stays true is that each track
    column is clearly darker than the scenery right above and below the strip.
    Returns a per-column bool mask (bar columns are False: the bar is taller than the track,
    so it is bright above/below as well)."""
    b0, b1 = band
    H = img.shape[0]
    above = img[max(b0 - 9, 0):max(b0 - 3, 0)]
    below = img[min(b1 + 3, H):min(b1 + 9, H)]
    parts = [p.astype(np.float32).mean(axis=2) for p in (above, below) if p.shape[0] > 0]
    if not parts:
        return np.zeros(col.size, bool)
    outside = np.minimum.reduce([p.mean(axis=0) for p in parts]) if len(parts) == 2 else parts[0].mean(axis=0)
    return (col < 0.78 * outside) & (outside - col > 12)


def find_pattern(segs, W, col=None, see=None):
    """Finds  [dark track] [bright bar ...] [dark track]  in the segments (one dark
    side is enough when the bar touches a wall).  Pieces split by icons are grouped.
    Returns (span or None, track_level, bar_level, (bar_l, bar_r)) or None."""
    big = [s for s in segs if s[1] - s[0] + 1 >= 4]
    sized = [s[2] for s in big if s[1] - s[0] + 1 >= 8]
    if len(big) < 2 or not sized:
        return None
    top = max(sized)

    def group(i, step, pred, ref=None):
        """Walks from segment i in one direction while segments match pred and
        gaps stay small. Returns (first, last) indices or None."""
        if not (0 <= i < len(big)) or not pred(big[i], ref):
            return None
        ref = big[i][2] if ref is None else ref
        j = i
        while 0 <= j + step < len(big):
            nxt, cur = big[j + step], big[j]
            gap = nxt[0] - cur[1] if step > 0 else cur[0] - nxt[1]
            if gap > 120 or not pred(nxt, ref):
                break
            if col is not None and pred is bright:
                a_, b_ = (cur[1], nxt[0]) if step > 0 else (nxt[1], cur[0])
                if abs(float(col[b_]) - float(col[a_])) > 30:   # brightness must continue across an icon
                    break
            j += step
        return (min(i, j), max(i, j))

    bright = lambda sg, ref: sg[2] >= top - 75 and sg[1] - sg[0] + 1 >= 4
    def seethru(sg):
        return see is not None and see[sg[0]:sg[1] + 1].mean() > 0.6

    def dark(sg, ref):
        if sg[2] >= top - 50:
            return False
        if seethru(sg):
            return True                                  # see-through strip: any darkness is fine
        return sg[2] < top - 70 and (ref is None or abs(sg[2] - ref) < 25)
    best = None
    i = 0
    while i < len(big):
        g = group(i, 1, bright)
        if g is None:
            i += 1
            continue
        j, k = g
        l, r = big[j][0], big[k][1]
        if l <= 2 or r >= W - 3:
            i = k + 1                                    # touches the capture edge: scenery, not the bar
            continue
        lg = group(j - 1, -1, dark) if j > 0 and l - big[j - 1][1] <= 14 else None
        rg = group(k + 1, 1, dark) if k + 1 < len(big) and big[k + 1][0] - r <= 14 else None
        ext = lambda gg: big[gg[1]][1] - big[gg[0]][0] + 1
        lt = lg is not None and ext(lg) >= 8
        rt = rg is not None and ext(rg) >= 8
        both_see = lt and rt and seethru(big[lg[1]]) and seethru(big[rg[0]])
        if lt and rt and not both_see and abs(big[lg[1]][2] - big[rg[0]][2]) > 30:
            lt = rt = False
        dark_total = (ext(lg) if lt else 0) + (ext(rg) if rt else 0)
        if (lt or rt) and dark_total >= 0.06 * W:
            span = (big[lg[0]][0], big[rg[1]][1]) if (lt and rt) else None
            lv = [big[x][2] for gg, ok in ((lg, lt), (rg, rt)) if ok for x in range(gg[0], gg[1] + 1)]
            cand = (span, float(np.median(lv)), float(np.mean([big[x][2] for x in range(j, k + 1)])),
                    (l, r), (lt + rt, dark_total))
            if best is None or cand[4] > best[4]:
                best = cand
        i = k + 1
    return best and best[:4]


def _read_core(img, cfg, st, band):
    """st: per-reel dict (keeps span / levels between frames).  -> (l, r, fish, amb)"""
    W = img.shape[1]
    bl = black_line(img, band, st.get("fish"))
    wild = np.zeros(W, bool)
    if bl:
        wild[max(bl[1][0] - 4, 0):bl[1][1] + 5] = True
    segs, col, flat = segments(img, band, wild)
    see = see_through(img, band, col)
    pat = find_pattern(segs, W, col, see)
    if pat:
        span, lvl, blvl, _ = pat
        st["trk"] = lvl if "trk" not in st else 0.8 * st["trk"] + 0.2 * lvl
        st["bar"] = blvl if "bar" not in st else 0.8 * st["bar"] + 0.2 * blvl
        old = st.get("span")
        if span and old and len(st.get("spans", [])) >= 5:
            if abs(span[0] - old[0]) > 20 or abs(span[1] - old[1]) > 20:
                span = None                              # disagrees with what we know: ignore
        if span and span[1] - span[0] >= 0.4 * W:
            st.setdefault("spans", []).append(span)
            st["spans"] = st["spans"][-15:]
            sp = np.median(np.array(st["spans"]), axis=0)
            st["span"] = (int(sp[0]), int(sp[1]))
    if "trk" not in st:
        return None, None, (bl[0] if bl else None), None
    if pat and not st.get("span"):
        # track ends not known yet (first frames): the pattern itself is the reading
        pl, pr = pat[3]
        st["present"] = True
        return pl, pr, (bl[0] if bl else None), None
    L, B = st["trk"], st["bar"]
    span = st.get("span") or (0, W - 1)
    s0, s1 = span
    c = col[s0:s1 + 1]
    f = flat[s0:s1 + 1] & ~wild[s0:s1 + 1]
    thr = L + 0.45 * (B - L)
    bright = f & (c >= thr)
    # track = the learned darkness OR a see-through dark strip (darker than the scenery above
    # and below it) - the latter keeps working when the track crosses water AND snow
    dark = f & ((np.abs(c - L) < max(25.0, 0.25 * (B - L))) | (see[s0:s1 + 1] & (c < thr)))
    # Present = some dark track is visible. (An all-bright track only counts for a bar
    # known to fill nearly all of it - otherwise it's snow / sky behind a closed reel.)
    bw0 = st.get("bw")
    st["present"] = bool(dark.mean() >= 0.15 or (bw0 and bw0 >= 0.75 * (s1 - s0) and bright.mean() >= 0.85))
    if not st["present"]:
        return None, None, (bl[0] if bl else None), None
    unknown = ~(bright | dark)
    # bar = bright columns joined through unknown (icons, fish, line) gaps up to 120 px
    best = None
    for a, b in runs(bright | unknown):
        seg = bright[a:b + 1]
        if not seg.any():
            continue
        idx = np.nonzero(seg)[0]
        # split where unknown gaps between bright pieces exceed 60px
        pieces, ps = [], idx[0]
        for p, q in zip(idx[:-1], idx[1:]):
            if q - p > 120:
                pieces.append((ps, p)); ps = q
        pieces.append((ps, idx[-1]))
        for p, q in pieces:
            n = int(seg[p:q + 1].sum())
            if best is None or n > best[2]:
                best = (a + p, a + q, n)
    if best is None or best[2] < cfg.get("min_bar_width", 5):
        return None, None, (bl[0] if bl else None), None
    l, r = best[0] + s0, best[1] + s0
    # a real bar sits ON the dark track: it touches a long dark stretch (or a track end)
    # Beside the bar there must be dark track (icons may cover part of it), or a wall.
    def beside(a, b):
        a, b = max(a, 0), min(b, len(dark))
        if b - a < 20:
            return True                                  # at the track's end
        return dark[a:b].mean() >= 0.35 and bright[a:b].mean() < 0.2
    lt = (l - s0 <= 6) or beside(l - s0 - 80, l - s0 - 4)
    rt = (s1 - r <= 6) or beside(r - s0 + 5, r - s0 + 81)
    if not (lt and rt):
        return None, None, (bl[0] if bl else None), None
    # a real bar doesn't suddenly shrink to a fraction of its width (shrinking rods do it gradually)
    bw = st.get("bw")
    if bw and not (0.55 * bw <= (r - l) <= 1.4 * bw):
        return None, None, (bl[0] if bl else None), None
    amb = None
    if bl is None and unknown.any():
        lh = l - s0 > 0 and unknown[max(l - s0 - 3, 0):l - s0].any()
        rh = r - s0 < len(unknown) - 1 and unknown[r - s0 + 1:r - s0 + 4].any()
        amb = "both" if (lh and rh) else "left" if lh else "right" if rh else None
    if amb is None and bl is None or (bl is not None and not (abs(l - bl[1][1]) <= 6 or abs(r - bl[1][0]) <= 6)):
        st["bw"] = (r - l) if not bw else 0.9 * bw + 0.1 * (r - l)
    if bl:
        st["fish"] = bl[0]
        # bar edge hidden under the line?
        if abs(l - bl[1][1]) <= 6:
            amb = "left"
        elif abs(r - bl[1][0]) <= 6:
            amb = "right"
    return l, r, (bl[0] if bl else None), amb


def _ok_mask(img, st):
    """Pixels inside the track span that look like track or bar."""
    L, B = st["trk"], st["bar"]
    s0, s1 = st["span"]
    v = img[:, s0:s1 + 1].astype(np.float32).mean(axis=2)
    return (np.abs(v - L) < max(25.0, 0.25 * (B - L))) | (v >= L + 0.45 * (B - L))


def relocate_band(img, st, h, ok=None):
    """The reel UI sometimes slides up/down a little: find the rows where every
    column of the track span is track-dark or bar-bright."""
    if "trk" not in st or "span" not in st:
        return None
    if ok is None:
        ok = _ok_mask(img, st)
    good = ok.mean(axis=1) > 0.9
    best = None
    for a, b in runs(good):
        n = b - a + 1
        if 0.6 * h <= n <= 1.6 * h and (best is None or abs(n - h) < abs(best[1] - best[0] + 1 - h)):
            best = (a, b + 1)
    return best


def fit_track(img, span, h, step=6):
    """Finds the track as what it always is - a dark strip about h rows tall - in each
    column of its span, and fits a straight line through the strip's centres. Works when
    the reel UI is shifted or tilted (it wobbles when the rod stabs the fish and when the
    catch lands). -> (slope, centre row at the image's middle column, columns used) or None."""
    H, W = img.shape[:2]
    s0, s1 = int(span[0]), int(span[1])
    xs = np.arange(max(s0 + 3, 0), min(s1 - 2, W), step)
    if len(xs) < 12:
        return None
    mx = img[:, xs].max(axis=2).astype(np.int16)                  # rows x sampled columns
    thr = np.minimum(0.72 * np.median(mx, axis=0), 150)            # darker than its surroundings
    dark = mx < thr[None, :]
    pad = np.zeros((1, len(xs)), bool)
    d = np.diff(np.vstack([pad, dark, pad]).astype(np.int8), axis=0)
    px, pc = [], []
    for j in range(len(xs)):
        st_ = np.flatnonzero(d[:, j] == 1)
        if len(st_) == 0:
            continue
        en = np.flatnonzero(d[:, j] == -1)
        ln = en - st_
        k = int(np.argmax(ln))
        if 0.7 * h <= ln[k] <= 1.45 * h and st_[k] > 0 and en[k] < H:
            px.append(xs[j]); pc.append((st_[k] + en[k] - 1) / 2.0)
    if len(px) < 10:
        return None
    px, pc = np.asarray(px, float), np.asarray(pc, float)
    mid = W / 2.0
    n = len(px)
    a_, b_ = np.arange(n // 2), np.arange(n - n // 2, n)            # robust slope: far-apart pairs
    slope = float(np.median((pc[b_] - pc[a_]) / np.maximum(px[b_] - px[a_], 1.0)))
    c0 = float(np.median(pc - slope * (px - mid)))
    inl = np.abs(pc - (c0 + slope * (px - mid))) < 4.0
    if inl.sum() < 10 or np.ptp(px[inl]) < 0.25 * (s1 - s0):
        return None
    A = np.vstack([px[inl] - mid, np.ones(int(inl.sum()))]).T
    slope, c0 = np.linalg.lstsq(A, pc[inl], rcond=None)[0]
    return float(slope), float(c0), int(inl.sum())


def read_reel_v3(img, cfg, st):
    """st: per-reel dict (keeps span / levels / vertical offset between frames).
    -> (l, r, fish, amb)"""
    b0, b1 = cfg["bar_band"]
    h = b1 - b0
    dy = st.get("dy", 0)
    res = _read_core(img, cfg, st, (b0 + dy, b1 + dy))
    if res[0] is not None:
        st["miss"] = 0
        return res
    st["miss"] = st.get("miss", 0) + 1
    if "span" in st:
        # Lost: the reel UI may have slid up/down or tilted. Find the track strip itself
        # and read along it. (Never re-anchor on "bright rows": snow looks like the bar.)
        f = fit_track(img, st["span"], h)
        if f is not None:
            slope, c0, _ = f
            nb0 = int(round(c0 - (h - 1) / 2.0))
            if abs(slope) * img.shape[1] / 2 >= 1.5:
                im2 = deskew(img, slope)
            elif nb0 - b0 != dy:
                im2 = img
            else:
                im2 = None                                   # that's exactly what just failed
            if im2 is not None and -h < nb0 < img.shape[0]:
                trial = dict(st)
                r2 = _read_core(im2, cfg, trial, (nb0, nb0 + h))
                bw = st.get("bw")
                if r2[0] is not None and (not bw or 0.75 * bw <= r2[1] - r2[0] <= 1.3 * bw):
                    st.update(trial)
                    st["miss"] = 0
                    st["tilt"] = (slope, nb0 - b0)
                    if im2 is img:
                        st["dy"] = nb0 - b0                  # plain shift: start there next frame
                    return r2
    if dy and st["miss"] >= 6:
        st["dy"] = 0                                         # give the normal rows another chance
    return res


def deskew(img, slope, centre=None):
    """Shifts each column up/down by slope*(x - centre): undoes a small tilt."""
    H, W = img.shape[:2]
    c = W / 2 if centre is None else centre
    shift = np.round(slope * (np.arange(W) - c)).astype(np.int32)
    rows = np.clip(np.arange(H)[:, None] + shift[None, :], 0, H - 1)
    return img[rows, np.arange(W)[None, :]]
