"""Ocean theme for the Fisch Macro window: palette + the painted header banner."""

import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Deep-sea palette: abyss background, water-blue panels, aqua accents, seafoam text,
# coral for danger, sand/sun for warnings, bioluminescent purple for Overdrive.
PALETTE = {
    "bg": "#03121f", "surface": "#062338", "surface2": "#0a2f4b", "hover": "#0f3e60",
    "border": "#13557a", "accent": "#0bb5cf", "accent_hover": "#0892a8", "text": "#e3f6ff",
    "muted": "#83aac4", "green": "#2dd4bf", "yellow": "#fcd34d", "red": "#fb7185",
    "red_hover": "#f43f5e", "blue": "#38bdf8", "blue_hover": "#0ea5e9", "pink": "#f9a8d4",
    "purple": "#a78bfa", "orange": "#fdba74",
}

TOP = (24, 120, 168)      # sunlit surface water
MID = (8, 62, 104)
DEEP = (3, 18, 31)        # = PALETTE["bg"]


def _font(bold, size):
    for name in (("segoeuib.ttf", "seguisb.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _fish(draw, x, y, s, color, flip=False):
    """Small fish silhouette (body ellipse + tail triangle)."""
    d = -1 if flip else 1
    draw.ellipse([x - 9 * s, y - 4 * s, x + 9 * s, y + 4 * s], fill=color)
    tail = [(x - d * 8 * s, y), (x - d * 15 * s, y - 5 * s), (x - d * 15 * s, y + 5 * s)]
    draw.polygon(tail, fill=color)


def make_banner(width, height, logo_path=None, scale=2, seed=7, live=False):
    """Paints the header: water gradient with light rays, wave crests on top, bubbles,
    fish silhouettes, the logo and the title. Returns a PIL image (width*scale x height*scale)."""
    W, H = width * scale, height * scale
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H))
    px = img.load()
    for y in range(H):
        t = y / (H - 1)
        col = _lerp(TOP, MID, t / 0.55) if t < 0.55 else _lerp(MID, DEEP, (t - 0.55) / 0.45)
        for x in range(W):
            px[x, y] = col

    # light rays from the surface
    rays = Image.new("L", (W, H), 0)
    rd = ImageDraw.Draw(rays)
    for i in range(5):
        x0 = W * (0.15 + 0.18 * i) + rnd.uniform(-20, 20) * scale
        w0 = rnd.uniform(14, 26) * scale
        rd.polygon([(x0, 0), (x0 + w0, 0), (x0 + w0 * 2.6 - 40 * scale, H), (x0 - 40 * scale, H)], fill=34)
    rays = rays.filter(ImageFilter.GaussianBlur(10 * scale))
    img = Image.composite(Image.new("RGB", (W, H), (150, 225, 245)), img, rays)

    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    # wave crests along the top (three layers)
    for layer, (amp, base, alpha) in enumerate(((5, 10, 70), (4, 16, 50), (3, 22, 30))):
        pts = [(0, 0)]
        for x in range(0, W + 8, 6):
            pts.append((x, (base + amp * math.sin(x / (34 * scale) + layer * 1.7)) * scale))
        pts.append((W, 0))
        od.polygon(pts, fill=(200, 240, 255, alpha))
    # fish swimming in the deeper water (right side, behind the status pill area)
    for (fx, fy, fs, flip) in () if live else ((0.62, 0.62, 1.1, False), (0.74, 0.78, 0.8, True), (0.86, 0.58, 0.9, False),
                               (0.55, 0.85, 0.6, True)):
        _fish(od, W * fx, H * fy, fs * scale, (2, 14, 26, 150), flip)
    # bubbles rising (drawn live by BannerAnimation when animated)
    for _ in range(0 if live else 16):
        bx = rnd.uniform(0.42, 0.98) * W
        by = rnd.uniform(0.25, 0.95) * H
        r = rnd.uniform(1.5, 4.5) * scale
        od.ellipse([bx - r, by - r, bx + r, by + r], outline=(210, 245, 255, 150), width=max(1, scale // 2 + 1))
        od.ellipse([bx - r * 0.45, by - r * 0.55, bx - r * 0.05, by - r * 0.15], fill=(255, 255, 255, 120))
    # sea floor sand at the very bottom
    floor = [(0, H)]
    for x in range(0, W + 8, 8):
        floor.append((x, H - (4 + 2.5 * math.sin(x / (22 * scale)) + 1.5 * math.sin(x / (9 * scale))) * scale))
    floor.append((W, H))
    od.polygon(floor, fill=(10, 45, 70, 255))
    img = Image.alpha_composite(img.convert("RGBA"), over)

    d = ImageDraw.Draw(img)
    x = 14 * scale
    if logo_path and os.path.exists(logo_path):
        logo = Image.open(logo_path).convert("RGBA").resize((46 * scale, 46 * scale), Image.LANCZOS)
        ly = (H - logo.height) // 2 + 2 * scale
        shadow = Image.new("RGBA", logo.size, (0, 0, 0, 0))
        shadow.putalpha(logo.getchannel("A").point(lambda a: a // 2))
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4 * scale)), (x + 2 * scale, ly + 3 * scale))
        img.alpha_composite(logo, (x, ly))
        x += logo.width + 12 * scale
    title, sub = _font(True, 22 * scale), _font(False, 11 * scale)
    ty = H // 2 - 22 * scale
    d.text((x + 1 * scale, ty + 2 * scale), "Fisch Macro", font=title, fill=(0, 20, 35, 170))
    d.text((x, ty), "Fisch Macro", font=title, fill=(240, 252, 255))
    d.text((x + 1, ty + 31 * scale), "Auto fishing for Roblox Fisch", font=sub, fill=(170, 225, 245))
    return img.convert("RGB")


def banner_colour_at(img, fx, fy):
    """Hex colour of the banner at a relative point (to blend widgets placed on it)."""
    r, g, b = img.getpixel((int(fx * (img.width - 1)), int(fy * (img.height - 1))))[:3]
    return f"#{r:02x}{g:02x}{b:02x}"


def make_wave_divider(width, height=12, scale=2, colour=(11, 181, 207)):
    """A thin wavy line used between sections."""
    W, H = width * scale, height * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for k, alpha in ((0, 160), (1, 60)):
        pts = [(x, H / 2 + (H / 3) * math.sin(x / (14 * scale) + k * 2.0)) for x in range(0, W + 2, 2)]
        d.line(pts, fill=colour + (alpha,), width=2 * scale if k == 0 else scale)
    return img


class BannerAnimation:
    """The header as a tk Canvas: the painted scene as a still background, with bubbles
    and fish as canvas items moved ~20x a second (cheap - nothing is re-rendered)."""

    FISH = ((0.62, 0.62, 1.1, 1, 9.0), (0.74, 0.78, 0.8, -1, 6.0), (0.86, 0.58, 0.9, 1, 7.5),
            (0.52, 0.86, 0.6, -1, 5.0))

    def __init__(self, master, width, height, scaling, logo_path, bg, radius=16):
        import tkinter as tk
        from PIL import ImageTk
        self.s = scaling
        self.W, self.H = int(width * scaling), int(height * scaling)
        base = make_banner(width, height, logo_path=logo_path, live=True).resize((self.W, self.H), Image.LANCZOS)
        mask = Image.new("L", base.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, self.W - 1, self.H - 1], radius=int(radius * scaling), fill=255)
        rounded = Image.new("RGB", base.size, bg)
        rounded.paste(base, (0, 0), mask)
        self.base = base
        self.photo = ImageTk.PhotoImage(rounded)
        self.canvas = tk.Canvas(master, width=self.W, height=self.H, highlightthickness=0, bd=0, bg=bg)
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.rnd = random.Random(3)
        self.fish = []
        for fx, fy, fs, d, speed in self.FISH:
            items = self._fish_items(fs * scaling, d)
            self.fish.append({"items": items, "x": fx * self.W, "y": fy * self.H, "d": d, "speed": speed * scaling,
                              "size": fs * scaling})
            self._place_fish(self.fish[-1])
        self.bubbles = [self._new_bubble(initial=True) for _ in range(14)]
        self.t = 0.0
        self.running = False

    def _fish_items(self, s, d):
        c = self.canvas
        body = c.create_oval(0, 0, 1, 1, fill="#05203a", outline="")
        tail = c.create_polygon(0, 0, 0, 0, 0, 0, fill="#05203a", outline="")
        return body, tail

    def _place_fish(self, f):
        x, y, s, d = f["x"], f["y"], f["size"], f["d"]
        body, tail = f["items"]
        self.canvas.coords(body, x - 9 * s, y - 4 * s, x + 9 * s, y + 4 * s)
        self.canvas.coords(tail, x - d * 8 * s, y, x - d * 15 * s, y - 5 * s, x - d * 15 * s, y + 5 * s)

    def _new_bubble(self, initial=False):
        r = self.rnd.uniform(1.5, 4.2) * self.s
        x = self.rnd.uniform(0.42, 0.98) * self.W
        y = self.rnd.uniform(0.3, 1.0) * self.H if initial else self.H + r
        o = self.canvas.create_oval(x - r, y - r, x + r, y + r, outline="#cfefff", width=max(1, int(self.s)))
        hl = self.canvas.create_oval(x - r * 0.45, y - r * 0.55, x - r * 0.05, y - r * 0.15, fill="#ffffff", outline="")
        return {"o": o, "hl": hl, "x": x, "y": y, "r": r, "vy": self.rnd.uniform(14, 30) * self.s,
                "ph": self.rnd.uniform(0, 6.28), "amp": self.rnd.uniform(1.5, 4.0) * self.s}

    def start(self, root):
        self.root, self.running = root, True
        self._tick()

    def stop(self):
        self.running = False

    def _tick(self):
        if not self.running:
            return
        dt = 0.05
        self.t += dt
        top = 14 * self.s                                   # bubbles pop at the wave line
        for i, b in enumerate(self.bubbles):
            b["y"] -= b["vy"] * dt
            x = b["x"] + math.sin(self.t * 2.2 + b["ph"]) * b["amp"]
            if b["y"] < top:
                self.canvas.delete(b["o"]); self.canvas.delete(b["hl"])
                self.bubbles[i] = self._new_bubble()
                continue
            r = b["r"]
            self.canvas.coords(b["o"], x - r, b["y"] - r, x + r, b["y"] + r)
            self.canvas.coords(b["hl"], x - r * 0.45, b["y"] - r * 0.55, x - r * 0.05, b["y"] - r * 0.15)
        for f in self.fish:
            f["x"] += f["d"] * f["speed"] * dt
            f["y"] += math.sin(self.t * 1.3 + f["speed"]) * 0.15 * self.s
            lo, hi = 0.5 * self.W, 0.96 * self.W          # stay clear of the title; turn around at the ends
            if (f["d"] > 0 and f["x"] > hi) or (f["d"] < 0 and f["x"] < lo):
                f["d"] = -f["d"]
            self._place_fish(f)
        self.root.after(50, self._tick)
