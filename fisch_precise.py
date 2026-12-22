"""Precise reel steering, built from MEASURED Fisch bar physics (fitted on real reels:
holding pushes the bar right at ~750 px/s2, releasing lets it fall at ~350 px/s2,
input lag ~0.05 s) and tested against REAL recorded fish movement.

  * ZoneAim: fish sit still, then dart inside a fairly fixed range - aiming the bar at
    a blend of the fish and the middle of its recent range catches darts that pure
    chasing is always late for (worst reels 73% -> 86% fish-in-bar in testing).
  * PreciseController (Overdrive): simulates hold/release plans with that physics.
"""
import numpy as np

class PreciseController:
    def __init__(self, lo, hi, Ah=750.0, dh=1.1, Ar=-350.0, dr=3.0, lat=0.06, horizon=0.5, step=0.025,
                 fish_damp=4.0, margin=0.25):
        self.lo, self.hi = lo, hi
        self.Ah, self.dh, self.Ar, self.dr, self.lat = Ah, dh, Ar, dr, lat
        self.H, self.dt, self.fish_damp, self.margin = horizon, step, fish_damp, margin
        self.n = int(round(horizon / step))
        self.sent = []                       # (t, pressed) commands we gave
        self.pressed = False
        self.c = self.v = None
        self.f = self.vf = None
        self.t = None
        # plans: switch once at step k (hold->release or release->hold), k = 0..n
        ks = np.arange(self.n + 1)
        idx = np.arange(self.n)
        first_hold = (idx[None, :] < ks[:, None])          # hold until k, then release
        first_rel = ~first_hold                              # release until k, then hold
        self.plans = np.vstack([first_hold, first_rel])     # (2n+2, n) bool

    def _filter(self, c, f, t):
        if self.t is None:
            self.c, self.v, self.f, self.vf, self.t = c, 0.0, f, 0.0, t
            return 0.0
        dt = max(t - self.t, 1e-3); self.t = t
        # bar: predict with physics using the input in effect, correct with measurement
        u = self._input_at(t - self.lat)
        a = (self.Ah - self.dh * self.v) if u else (self.Ar - self.dr * self.v)
        vp = self.v + a * dt; cp = self.c + vp * dt
        res = c - cp
        self.c = cp + 0.6 * res
        self.v = vp + 0.3 * res / dt
        # fish: alpha-beta
        fp = self.f + self.vf * dt
        rf = f - fp
        self.f = fp + 0.6 * rf
        self.vf = self.vf + 0.2 * rf / dt
        return dt

    def _input_at(self, t):
        u = False
        for ts, p in self.sent:
            if ts <= t: u = p
            else: break
        return u

    def step(self, l, r, fish, t):
        half = (r - l) / 2
        c = (l + r) / 2
        self._filter(c, fish, t)
        lo, hi = self.lo + half, self.hi - half
        dt = self.dt
        # 1) roll the bar forward through the latency with inputs already sent
        cc, vv, tt = self.c, self.v, t
        while tt < t + self.lat:
            u = self._input_at(tt - self.lat)
            a = (self.Ah - self.dh * vv) if u else (self.Ar - self.dr * vv)
            vv += a * 0.005; cc += vv * 0.005; tt += 0.005
            if cc < lo: cc, vv = lo, max(vv, 0.0)
            if cc > hi: cc, vv = hi, min(vv, 0.0)
        # 2) simulate every plan over the horizon (vectorised)
        P = self.plans
        m = P.shape[0]
        C = np.full(m, cc); V = np.full(m, vv)
        cost = np.zeros(m)
        fx, fv = self.f + self.vf * self.lat, self.vf
        for k in range(self.n):
            hold = P[:, k]
            A = np.where(hold, self.Ah - self.dh * V, self.Ar - self.dr * V)
            V = V + A * dt; C = C + V * dt
            low, high = C < lo, C > hi
            C = np.where(low, lo, np.where(high, hi, C)); V = np.where(low, np.maximum(V, 0), np.where(high, np.minimum(V, 0), V))
            fv = fv * np.exp(-self.fish_damp * dt); fx = fx + fv * dt
            fxc = min(max(fx, self.lo), self.hi)
            d = np.abs(C - fxc)
            w = 1.0 / (1 + 0.15 * k)                       # near future matters most
            cost += w * (d / half) ** 2 + w * 25.0 * (d > (1 - self.margin) * half)
        best = int(np.argmin(cost))
        want = bool(P[best, 0])
        if want != self.pressed:
            self.pressed = want
            self.sent.append((t, want))
        return want


from collections import deque
class ZoneAim:
    """Aim at a blend of the fish and the middle of where the fish has recently been."""
    def __init__(self, k=0.5, window=2.0):
        self.k, self.window, self.hist = k, window, deque()
    def target(self, f, t, half):
        self.hist.append((t, f))
        while self.hist and t - self.hist[0][0] > self.window: self.hist.popleft()
        xs = [x for _, x in self.hist]
        lo, hi = min(xs), max(xs)
        mid = (lo + hi) / 2
        tgt = f + self.k * (mid - f)
        # never let the fish itself fall outside the bar because of the blend
        return min(max(tgt, f - 0.7 * half), f + 0.7 * half)
