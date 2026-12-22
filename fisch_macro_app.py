"""Fisch Macro - desktop app."""

import os
import queue
import sys
import time
import tkinter as tk

import customtkinter as ctk

import fisch_catch as fc
import fisch_macro as fm
import fisch_fishdex
import fisch_hop
import fisch_theme
from PIL import Image, ImageDraw

ctk.set_appearance_mode("dark")

# ---------------------------------------------------------------- theme ----
C = dict(fisch_theme.PALETTE)   # ocean theme
FONT = "Segoe UI"
STATE_COLORS = {
    "Stopped": C["muted"], "Casting": C["blue"], "Shaking": C["yellow"], "Reeling": C["green"],
    "Waiting": C["purple"], "Calibrating": C["orange"], "Rhythm": C["pink"], "Overdrive": "#c4b5fd", "Paused": C["yellow"],
}
SUPPORT_BADGES = {  # level -> (badge text, colour)
    "full": ("FULL SUPPORT", C["green"]), "special": ("FULL SUPPORT", C["green"]),
    "setup": ("SETUP NEEDED", C["blue"]), "partial": ("PARTIAL", C["yellow"]),
    "unsupported": ("NOT SUPPORTED", C["red"]),
}
SLIDERS = [  # key, label, min, max, step, format
    ("cast_hold", "Cast hold", 0.2, 2.0, 0.05, "{:.2f}s"),
    ("control_lead", "Reel look-ahead", 0.0, 0.4, 0.01, "{:.2f}s"),
    ("color_tolerance", "Color tolerance", 5, 60, 1, "{:.0f}"),
    ("after_catch_wait", "Wait after catch", 0.0, 6.0, 0.1, "{:.1f}s"),
    ("shake_timeout", "Shake timeout", 5, 60, 1, "{:.0f}s"),
    ("deadzone", "Reel deadzone", 0, 8, 1, "{:.0f}px"),
]
SHAKE_MODES = {"Mouse (safe)": "click", "Navigation (\\ + Enter)": "navigation"}
OVERDRIVE_MODES = {"Off": "off", "Auto": "auto", "Always": "always"}
GOAL_KINDS = {"A catch": "catch", "Catch count": "catches", "Time limit": "minutes"}
NO_ROD = "(No rod - global settings)"


def asset(name):
    for d in (fm.HERE, fm.BUNDLE_DIR):
        p = os.path.join(d, "assets", name)
        if os.path.exists(p):
            return p
    return None


def short(text, n):
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "..."


def fmt_stat(v, pct=True):
    if v is None:
        return "?"
    if isinstance(v, str):
        return v
    return f"{v:+g}%" if pct else f"{v:+g}"


# ------------------------------------------------------------ widgets ----
def card(parent, title=None, subtitle=None):
    """Rounded surface card; returns the inner content frame."""
    outer = ctk.CTkFrame(parent, fg_color=C["surface"], corner_radius=14, border_width=1,
                         border_color=C["border"])
    outer.pack(fill="x", pady=(0, 10), padx=2)
    inner = ctk.CTkFrame(outer, fg_color="transparent")
    inner.pack(fill="x", padx=14, pady=12)
    if title:
        ctk.CTkLabel(inner, text=title.upper(), text_color=C["muted"],
                     font=(FONT, 11, "bold"), anchor="w").pack(fill="x")
    if subtitle:
        ctk.CTkLabel(inner, text=subtitle, text_color=C["muted"], font=(FONT, 11), anchor="w",
                     justify="left", wraplength=400).pack(fill="x", pady=(0, 4))
    return inner


def button(parent, text, command, kind="secondary", **kw):
    colors = {
        "primary": (C["accent"], C["accent_hover"], "white", 0),
        "info": (C["blue"], C["blue_hover"], "#04111f", 0),
        "danger": (C["red"], C["red_hover"], "white", 0),
        "secondary": (C["surface2"], C["hover"], C["text"], 1),
    }[kind]
    return ctk.CTkButton(parent, text=text, command=command, fg_color=colors[0], hover_color=colors[1],
                         text_color=colors[2], border_width=colors[3], border_color=C["border"],
                         corner_radius=10, height=kw.pop("height", 34), font=kw.pop("font", (FONT, 12, "bold")),
                         **kw)


def chip(parent, text="", color=None):
    return ctk.CTkLabel(parent, text=text, fg_color=C["surface2"], corner_radius=8, height=24,
                        text_color=color or C["text"], font=(FONT, 11, "bold"), padx=8)


def entry(parent, **kw):
    return ctk.CTkEntry(parent, fg_color=C["surface2"], border_color=C["border"], corner_radius=10,
                        height=kw.pop("height", 34), text_color=C["text"], font=(FONT, 12), **kw)


def switch(parent, text, variable, command):
    return ctk.CTkSwitch(parent, text=text, variable=variable, command=command, progress_color=C["accent"],
                         button_color="#d9f4ff", button_hover_color="white", fg_color=C["hover"],
                         text_color=C["text"], font=(FONT, 12))


class SearchPicker(ctk.CTkEntry):
    """Entry with a live-filtered dropdown (handles thousands of names)."""

    def __init__(self, master, values, command=None, **kw):
        super().__init__(master, fg_color=C["surface2"], border_color=C["border"], corner_radius=10,
                         height=34, text_color=C["text"], font=(FONT, 12), **kw)
        self.values, self.command, self.pop, self.lb = values, command, None, None
        self.bind("<KeyRelease>", self._key)
        self.bind("<FocusIn>", lambda e: (self.select_all(), self._show()))
        self.bind("<FocusOut>", lambda e: self.after(180, self._hide))
        self.bind("<Return>", lambda e: self._choose())
        self.bind("<Down>", lambda e: self._move(1))
        self.bind("<Up>", lambda e: self._move(-1))
        self.bind("<Escape>", lambda e: self._hide())

    def select_all(self):
        self._entry.select_range(0, "end")

    def set(self, text):
        self.delete(0, "end")
        self.insert(0, text)

    def _matches(self):
        q = self.get().strip().lower()
        if not q or q in ("(any)", NO_ROD.lower()) or self.get() in self.values:
            return self.values[:300]
        starts = [v for v in self.values if v.lower().startswith(q)]
        return (starts + [v for v in self.values if q in v.lower() and v not in starts])[:300]

    def _show(self):
        items = self._matches()
        if not items:
            return self._hide()
        if self.pop is None:
            self.pop = tk.Toplevel(self)
            self.pop.overrideredirect(True)
            self.pop.attributes("-topmost", True)
            frame = tk.Frame(self.pop, bg=C["border"], padx=1, pady=1)
            frame.pack(fill="both", expand=True)
            self.lb = tk.Listbox(frame, bg=C["surface2"], fg=C["text"], selectbackground=C["accent"],
                                 selectforeground="white", relief="flat", highlightthickness=0,
                                 activestyle="none", font=(FONT, 10), borderwidth=0)
            sb = tk.Scrollbar(frame, command=self.lb.yview)
            self.lb.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            self.lb.pack(side="left", fill="both", expand=True)
            self.lb.bind("<ButtonRelease-1>", lambda e: self._choose())
        self.lb.delete(0, "end")
        for v in items:
            self.lb.insert("end", "  " + v)
        self.lb.selection_set(0)
        rows = min(len(items), 10)
        self.update_idletasks()
        x, y, w = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 2, self.winfo_width()
        self.lb.configure(height=rows)
        self.pop.geometry(f"{w}x{self.lb.winfo_reqheight() + 2}+{x}+{y}")
        self.pop.deiconify()

    def _hide(self):
        if self.pop is not None:
            self.pop.withdraw()

    def _key(self, e):
        if e.keysym not in ("Return", "Up", "Down", "Escape", "Tab"):
            self._show()

    def _move(self, d):
        if self.pop is None or not self.pop.winfo_viewable():
            return self._show()
        sel = self.lb.curselection()
        i = max(0, min((sel[0] if sel else 0) + d, self.lb.size() - 1))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(i)
        self.lb.see(i)

    def _choose(self):
        value = None
        if self.lb is not None and self.pop.winfo_viewable() and self.lb.curselection():
            value = self.lb.get(self.lb.curselection()[0]).strip()
        elif self._matches():
            value = self._matches()[0]
        self._hide()
        if value:
            self.set(value)
            if self.command:
                self.command(value)


# ---------------------------------------------------------------- app ----
class App:
    def __init__(self, root):
        self.root = root
        self.cfg = fm.load_config()
        self.cfg.setdefault("profiles", {})
        self.cfg.setdefault("active_rod", None)
        self.cfg.setdefault("goals", [])
        self.cfg.setdefault("log_catches", True)
        self.cfg.setdefault("goal_alerts", {"sound": True, "front": True, "screenshot": True})
        self.rods = fm.load_rods()
        if self.cfg.get("bar_band"):
            # brightness calibration in use: old per-rod colour overrides only get in the way
            stale = False
            for prof in self.cfg["profiles"].values():
                stale |= prof.pop("bar_color", None) is not None
                stale |= prof.pop("fish_color", None) is not None
            if stale:
                fm.save_config(self.cfg)
        self.slider_vars, self.flag_vars = {}, {}
        self.events = queue.Queue()
        self.hotkeys = fm.HotkeyWatcher()
        self.pending_capture = None  # "reel" / "shake" / "catch" / "mech" while waiting for F7
        self.wizard = None           # {"rod", "steps", "i"} while the mechanics wizard runs
        self.tracker = None
        self.catches = 0
        self.started_at = None
        self.save_job = None
        self.macro = fm.Macro(
            fm.effective_config(self.cfg),
            log=lambda m: self.events.put(("log", m)),
            on_state=lambda s: self.events.put(("state", s)),
            on_catch=lambda: self.events.put(("catch", None)),
        )
        self.macro.on_calibrated = lambda cal: self.events.put(("calibrated", cal))

        root.title("Fisch Macro")
        root.configure(fg_color=C["bg"])
        ico = asset("icon.ico")
        if ico:
            try:
                root.iconbitmap(ico)
                root.after(250, lambda: root.iconbitmap(ico))  # CTk resets the icon once on start
            except tk.TclError:
                pass
        scale = ctk.ScalingTracker.get_window_scaling(root) or 1.0
        height = min(940, int(root.winfo_screenheight() * 0.9 / scale))
        root.geometry(f"500x{height}")
        root.minsize(460, 600)
        root.attributes("-topmost", True)

        self._build()
        self._refresh_calibration()
        self._load_rod_into_ui()
        self._log_to_file("---- app started ----")
        self._opened_at = time.time()
        self._newer_warned = False
        if getattr(sys, "frozen", False):
            built = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(sys.executable)))
            self._log_to_file(f"build {built}")
        self.log("Ready. Press Start or F8 (the rod is equipped automatically if needed).")
        self._tick()

    # ================================================================ UI ==
    def _build(self):
        root = self.root

        # Header: painted ocean banner with the live status pill on top ----
        bw, bh = 468, 104
        scaling = ctk.ScalingTracker.get_window_scaling(root) or 1.0
        self.banner = fisch_theme.BannerAnimation(root, bw, bh, scaling, asset("icon_256.png"), C["bg"])
        self.banner.canvas.pack(padx=int(16 * scaling), pady=(int(14 * scaling), int(10 * scaling)))
        self.banner.start(root)
        pill_bg = fisch_theme.banner_colour_at(self.banner.base, 0.94, 0.27)
        pill = ctk.CTkFrame(self.banner.canvas, fg_color=C["bg"], corner_radius=14, border_width=1,
                            border_color=C["border"], bg_color=pill_bg)
        pill.place(relx=1.0, x=-12, y=14, anchor="ne")
        self.dot = tk.Canvas(pill, width=12, height=12, bg=C["bg"], highlightthickness=0)
        self.dot_id = self.dot.create_oval(1, 1, 11, 11, fill=STATE_COLORS["Stopped"], outline="")
        self.dot.pack(side="left", padx=(12, 6), pady=7)
        self.state_lbl = ctk.CTkLabel(pill, text="Stopped", font=(FONT, 12, "bold"), text_color=C["text"],
                                      height=20)
        self.state_lbl.pack(side="left", padx=(0, 14))

        # Hero: start button + stats --------------------------------------
        hero_outer = ctk.CTkFrame(root, fg_color=C["surface"], corner_radius=16, border_width=1,
                                  border_color=C["border"])
        hero_outer.pack(fill="x", padx=16, pady=(0, 10))
        hero = ctk.CTkFrame(hero_outer, fg_color="transparent")
        hero.pack(fill="x", padx=14, pady=14)
        self._btn_down_at = 0.0
        self.start_btn = ctk.CTkButton(hero, text="\u25B6   Start fishing", command=self._button_toggle, height=50,
                                       corner_radius=12, font=(FONT, 16, "bold"), fg_color=C["accent"],
                                       hover_color=C["accent_hover"], text_color="white")
        self.start_btn.pack(fill="x")
        self.start_btn.bind("<Button-1>", lambda e: setattr(self, "_btn_down_at", time.time()), add="+")
        hint = ctk.CTkFrame(hero, fg_color="transparent")
        hint.pack(fill="x", pady=(8, 10))
        ctk.CTkLabel(hint, text="F8  start / stop     F7  capture while calibrating", font=(FONT, 11),
                     text_color=C["muted"], height=18).pack(side="left")
        self.top_var = tk.BooleanVar(value=True)
        ctk.CTkSwitch(hint, text="On top", variable=self.top_var, width=40, switch_width=32, switch_height=16,
                      progress_color=C["accent"], fg_color=C["hover"], font=(FONT, 11), text_color=C["muted"],
                      command=lambda: self.root.attributes("-topmost", self.top_var.get())).pack(side="right")
        tiles = ctk.CTkFrame(hero, fg_color="transparent")
        tiles.pack(fill="x")
        for col, (name, attr, start) in enumerate((("Catches", "catch_lbl", "0"),
                                                   ("Runtime", "time_lbl", "0:00:00"),
                                                   ("Per hour", "rate_lbl", "-"))):
            tiles.columnconfigure(col, weight=1, uniform="tiles")
            t = ctk.CTkFrame(tiles, fg_color=C["surface2"], corner_radius=12)
            t.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 4, 0 if col == 2 else 4))
            lbl = ctk.CTkLabel(t, text=start, font=(FONT, 20, "bold"), text_color=C["text"], height=26)
            lbl.pack(anchor="w", padx=12, pady=(8, 0))
            ctk.CTkLabel(t, text=name, font=(FONT, 11), text_color=C["muted"], height=16
                         ).pack(anchor="w", padx=12, pady=(0, 8))
            setattr(self, attr, lbl)
        self.last_catch_lbl = ctk.CTkLabel(hero, text="Last catch:  -", font=(FONT, 11), text_color=C["muted"],
                                           anchor="w", justify="left", wraplength=430, height=18)
        self.last_catch_lbl.pack(fill="x", pady=(10, 0))
        self.last_catch_lbl.configure(cursor="hand2")
        self.last_catch_lbl.bind("<Button-1>", lambda e: self._show_fish(self.last_fish) if self.last_fish else None)

        wave = fisch_theme.make_wave_divider(300)
        self.wave_img = ctk.CTkImage(light_image=wave, dark_image=wave, size=(300, 12))
        ctk.CTkLabel(root, image=self.wave_img, text="", height=12).pack(pady=(0, 6))

        # Status line (packed at the bottom before the tabs so it always shows)
        self.status_frame = ctk.CTkFrame(root, fg_color=C["surface"], corner_radius=10)
        self.status_frame.pack(side="bottom", fill="x", padx=16, pady=(6, 12))
        self.status_line = ctk.CTkLabel(self.status_frame, text="", font=(FONT, 11), text_color=C["yellow"],
                                        anchor="w", justify="left", wraplength=440)
        self.status_line.pack(fill="x", padx=12, pady=6)
        self.status_line.bind("<Button-1>", lambda e: self.tabs.set("Log"))

        # Tabs ------------------------------------------------------------
        self.tabs = ctk.CTkTabview(root, fg_color=C["bg"], corner_radius=12,
                                   segmented_button_fg_color=C["surface"],
                                   segmented_button_selected_color=C["accent"],
                                   segmented_button_selected_hover_color=C["accent_hover"],
                                   segmented_button_unselected_color=C["surface"],
                                   segmented_button_unselected_hover_color=C["hover"],
                                   text_color=C["text"])
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 0))
        tab_frames = {}
        for name in ("Fishing", "Server hop", "Find fish", "Goals", "Log"):
            self.tabs.add(name)
            if name != "Log":
                sf = ctk.CTkScrollableFrame(self.tabs.tab(name), fg_color="transparent",
                                            scrollbar_button_color=C["surface2"],
                                            scrollbar_button_hover_color=C["hover"])
                sf.pack(fill="both", expand=True)
                tab_frames[name] = sf
        self.tab_scroll = tab_frames
        self.tabs._segmented_button.configure(font=(FONT, 12, "bold"))
        self._build_fishing(tab_frames["Fishing"])
        self._build_goals(tab_frames["Goals"])
        self._build_finder(tab_frames["Find fish"])
        self._build_hop(tab_frames["Server hop"])
        self.log_box = ctk.CTkTextbox(self.tabs.tab("Log"), fg_color=C["surface"], text_color=C["muted"],
                                      font=("Consolas", 12), corner_radius=12, border_width=1,
                                      border_color=C["border"], wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(state="disabled")

    # ---------------------------------------------------------- Fishing tab --
    def _build_fishing(self, tab):
        # Overdrive
        od_outer = ctk.CTkFrame(tab, fg_color=C["surface"], corner_radius=14, border_width=2,
                                border_color="#7c3aed")       # bioluminescent jellyfish glow
        od_outer.pack(fill="x", pady=(0, 10), padx=2)
        od = ctk.CTkFrame(od_outer, fg_color="transparent")
        od.pack(fill="x", padx=14, pady=12)
        head = ctk.CTkFrame(od, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text="\u26A1 OVERDRIVE", font=(FONT, 15, "bold"), text_color="#c4b5fd"
                     ).pack(side="left")
        ctk.CTkLabel(head, text="precision mode for the hardest fish", font=(FONT, 11),
                     text_color=C["muted"]).pack(side="left", padx=8)
        self.od_var = tk.StringVar(value="Auto")
        ctk.CTkSegmentedButton(od, values=list(OVERDRIVE_MODES), variable=self.od_var,
                               command=lambda v: self.set_value("overdrive", OVERDRIVE_MODES[v]),
                               fg_color=C["surface2"], selected_color="#7c3aed", selected_hover_color="#6d28d9",
                               unselected_color=C["surface2"], unselected_hover_color=C["hover"],
                               font=(FONT, 12, "bold"), height=32, corner_radius=10).pack(fill="x", pady=(8, 6))
        ctk.CTkLabel(od, text="Steering is tuned on the bar physics measured from real reels and aims at the "
                              "fish's zone, so sudden darts stay inside the bar. Auto = this precise steering "
                              "(recommended). Always = a physics planner that simulates hold/release plans every "
                              "frame - try it for the hardest fish. Off = plain chase steering.",
                     font=(FONT, 11), text_color=C["muted"], anchor="w", justify="left", wraplength=380
                     ).pack(fill="x")

        # Rod
        rod = card(tab, "Rod")
        self.all_rod_names = [NO_ROD] + sorted(self.rods, key=str.lower)
        self.rod_picker = SearchPicker(rod, self.all_rod_names, command=self._rod_selected)
        self.rod_picker.pack(fill="x", pady=(6, 8))
        self.rod_picker.set(self.cfg["active_rod"] or NO_ROD)
        self.chip_row = ctk.CTkFrame(rod, fg_color="transparent")
        self.chip_row.pack(fill="x")
        self.chips = {}
        for col, (key, color) in enumerate((("Lure", C["blue"]), ("Luck", C["green"]), ("Control", C["purple"]),
                                            ("Resil.", C["orange"]), ("Max", C["pink"]))):
            self.chip_row.columnconfigure(col, weight=1, uniform="chips")
            c = chip(self.chip_row, "", color)
            c.configure(font=(FONT, 10, "bold"), padx=2)
            c.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 2, 0 if col == 4 else 2))
            self.chips[key] = c
        badge_row = ctk.CTkFrame(rod, fg_color="transparent")
        badge_row.pack(fill="x", pady=(8, 0))
        self.badge = ctk.CTkLabel(badge_row, text="", corner_radius=8, height=22, font=(FONT, 10, "bold"),
                                  text_color="#04111f", padx=8)
        self.badge.pack(side="left", anchor="n")
        self.support_lbl = ctk.CTkLabel(rod, text="", font=(FONT, 11), text_color=C["text"], anchor="w",
                                        justify="left", wraplength=380)
        self.support_lbl.pack(fill="x", pady=(4, 0))
        self.ability_lbl = ctk.CTkLabel(rod, text="", font=(FONT, 11), text_color=C["muted"], anchor="w",
                                        justify="left", wraplength=380)
        self.ability_lbl.pack(fill="x", pady=(2, 8))
        rb = ctk.CTkFrame(rod, fg_color="transparent")
        rb.pack(fill="x")
        for col, (text, cmd) in enumerate((("Suggested settings", self._apply_suggested),
                                           ("Reset to global", self._reset_rod), ("Wiki page", self._open_wiki))):
            rb.columnconfigure(col, weight=1, uniform="rb")
            button(rb, text, cmd).grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 3, 0 if col == 2 else 3))
        self.mech_row = ctk.CTkFrame(rod, fg_color="transparent")
        self.mech_btn = button(self.mech_row, "\u2699  Set up special mechanics", self.begin_mech_setup, "info")
        self.mech_btn.pack(side="left", fill="x", expand=True)
        self.keys_frame = ctk.CTkFrame(self.mech_row, fg_color="transparent")
        ctk.CTkLabel(self.keys_frame, text="Lane keys", font=(FONT, 11), text_color=C["muted"]
                     ).pack(side="left", padx=(10, 6))
        self.keys_var = tk.StringVar()
        ke = entry(self.keys_frame, textvariable=self.keys_var, width=110)
        ke.pack(side="left")
        ke.bind("<FocusOut>", lambda e: self._keys_changed())
        ke.bind("<Return>", lambda e: self._keys_changed())

        # Calibration
        cal = card(tab, "Calibration")
        self.auto_cal_var = tk.BooleanVar(value=self.cfg.get("auto_calibrate", True))
        switch(cal, "Auto-calibrate (finds the reel by itself - no clicks)", self.auto_cal_var,
               lambda: self._set_auto_cal()).pack(anchor="w", pady=(6, 2))
        ctk.CTkLabel(cal, text="Just press Start: the first time the reel shows up, the macro locks onto the bar, "
                               "track and fish on its own, and re-finds them if the reel moves.",
                     font=(FONT, 11), text_color=C["muted"], anchor="w", justify="left", wraplength=380
                     ).pack(fill="x")
        self.cal_rows = {}
        for key, text, cmd in (("reel", "Reel bar", lambda: self.begin_capture("reel")),
                               ("shake", "Shake button", lambda: self.begin_capture("shake"))):
            row = ctk.CTkFrame(cal, fg_color=C["surface2"], corner_radius=10)
            row.pack(fill="x", pady=(6, 0))
            status = ctk.CTkLabel(row, text="", font=(FONT, 12, "bold"), anchor="w")
            status.pack(side="left", padx=12, pady=8)
            sub = ctk.CTkLabel(row, text="", font=(FONT, 11), text_color=C["muted"], anchor="w")
            sub.pack(side="left")
            button(row, "Manual", cmd, height=28, width=80).pack(side="right", padx=8)
            self.cal_rows[key] = (status, sub, text)

        # Settings
        st = card(tab, "Settings")
        self.settings_scope = ctk.CTkLabel(st, text="", font=(FONT, 11), text_color=C["muted"], anchor="w")
        self.settings_scope.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(st, text="Shake mode", font=(FONT, 12), text_color=C["text"], anchor="w").pack(fill="x")
        self.mode_var = tk.StringVar(value="Mouse (safe)")
        ctk.CTkSegmentedButton(st, values=list(SHAKE_MODES), variable=self.mode_var, command=self._mode_changed,
                               fg_color=C["surface2"], selected_color=C["accent"],
                               selected_hover_color=C["accent_hover"], unselected_color=C["surface2"],
                               unselected_hover_color=C["hover"], font=(FONT, 12), height=32,
                               corner_radius=10).pack(fill="x", pady=(4, 10))
        grid = ctk.CTkFrame(st, fg_color="transparent")
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        for i, (key, label, lo, hi, step, fmt) in enumerate(SLIDERS):
            ctk.CTkLabel(grid, text=label, font=(FONT, 12), text_color=C["text"], anchor="w", width=120
                         ).grid(row=i, column=0, sticky="w", pady=4)
            var = tk.DoubleVar(value=self.cfg[key])
            val = chip(grid, fmt.format(self.cfg[key]), C["accent"])
            val.configure(width=64)
            val.grid(row=i, column=2, sticky="e")
            self.slider_vars[key] = (var, val, fmt)
            ctk.CTkSlider(grid, from_=lo, to=hi, variable=var, height=16, button_color=C["accent"],
                          button_hover_color=C["accent_hover"], progress_color=C["accent"], fg_color=C["hover"],
                          command=lambda v, k=key, s=step, f=fmt, l=val, var=var: self._slider(k, var, s, f, l)
                          ).grid(row=i, column=1, sticky="ew", padx=10)
        flags = ctk.CTkFrame(st, fg_color="transparent")
        flags.pack(fill="x", pady=(10, 0))
        for key, text in (("auto_invert", "Auto-detect inverted controls"),
                          ("tap_on_fish", "Rapid-tap when fish is in bar")):
            var = tk.BooleanVar(value=bool(self.cfg[key]))
            self.flag_vars[key] = var
            switch(flags, text, var, lambda k=key, v=var: self.set_value(k, v.get())).pack(anchor="w", pady=2)
        eq = ctk.CTkFrame(st, fg_color="transparent")
        eq.pack(fill="x", pady=(6, 0))
        self.equip_var = tk.BooleanVar(value=bool(self.cfg.get("auto_equip", True)))
        switch(eq, "Auto-equip rod from hotbar slot", self.equip_var,
               lambda: self.set_value("auto_equip", self.equip_var.get())).pack(side="left")
        self.equip_key_var = tk.StringVar(value=str(self.cfg.get("equip_key", "1")))
        ctk.CTkOptionMenu(eq, values=[str(i) for i in range(1, 10)], variable=self.equip_key_var, width=60,
                          height=28, fg_color=C["surface2"], button_color=C["surface2"],
                          button_hover_color=C["hover"], font=(FONT, 12),
                          command=lambda v: self.set_value("equip_key", v)).pack(side="right")

    # -------------------------------------------------------- Server hop tab --
    def _build_hop(self, tab):
        self.hopper = None
        self.cfg.setdefault("hop_events", [])
        self.cfg.setdefault("hop_custom", "")
        self.cfg.setdefault("hop_look_seconds", 8)
        self.cfg.setdefault("hop_max", 50)
        self.cfg.setdefault("hop_place", "current")
        top = card(tab, "Server hop", "Joins public servers one after another until one has the event you "
                                      "pick, then stops there and beeps. It never joins the same server "
                                      "twice (servers are remembered for 6 hours). Ornament Rush is read "
                                      "from the quest list (keep it open); weather and modifiers from the "
                                      "status icons, which it hovers - it takes the mouse for a few seconds.")
        self.hop_btn = button(top, "\u21C4   Start hopping", self._toggle_hop, kind="primary", height=40,
                              font=(FONT, 14, "bold"))
        self.hop_btn.pack(fill="x", pady=(8, 4))
        self.hop_status = ctk.CTkLabel(top, text="Pick an event below.", font=(FONT, 12), text_color=C["muted"],
                                       anchor="w", justify="left", wraplength=400)
        self.hop_status.pack(fill="x")

        self.hop_vars = {}
        chosen = set(self.cfg["hop_events"])
        for group, names in fisch_hop.EVENTS.items():
            box = card(tab, group)
            grid = ctk.CTkFrame(box, fg_color="transparent")
            grid.pack(fill="x", pady=(4, 0))
            grid.columnconfigure((0, 1), weight=1, uniform="ev")
            for i, name in enumerate(names):
                var = tk.BooleanVar(value=name in chosen)
                self.hop_vars[name] = var
                ctk.CTkCheckBox(grid, text=name, variable=var, command=self._hop_events_changed,
                                font=(FONT, 12), text_color=C["text"], fg_color=C["accent"],
                                hover_color=C["accent_hover"], border_color=C["border"], corner_radius=6,
                                checkbox_width=18, checkbox_height=18).grid(row=i // 2, column=i % 2,
                                                                          sticky="w", pady=3)
        other = card(tab, "Something else", "Type the name as the game shows it (several: separate with commas).")
        self.hop_custom = entry(other, placeholder_text="e.g. Night of the Fireflies")
        self.hop_custom.pack(fill="x", pady=(6, 0))
        if self.cfg["hop_custom"]:
            self.hop_custom.insert(0, self.cfg["hop_custom"])
        self.hop_custom.bind("<KeyRelease>", lambda e: self._hop_events_changed())

        opts = card(tab, "Options")
        row = ctk.CTkFrame(opts, fg_color="transparent")
        row.pack(fill="x", pady=(4, 0))
        row.columnconfigure((0, 1), weight=1, uniform="ho")
        for col, (label, key) in enumerate((("Seconds to wait for hunt news", "hop_look_seconds"),
                                            ("Stop after this many servers", "hop_max"))):
            f = ctk.CTkFrame(row, fg_color="transparent")
            f.grid(row=0, column=col, sticky="ew", padx=(0, 6) if col == 0 else (6, 0))
            ctk.CTkLabel(f, text=label, font=(FONT, 11), text_color=C["muted"], anchor="w").pack(fill="x")
            e = entry(f)
            e.insert(0, str(self.cfg[key]))
            e.pack(fill="x")
            e.bind("<KeyRelease>", lambda ev, k=key, w=e: self._hop_number(k, w))
        self.hop_main_var = tk.BooleanVar(value=self.cfg["hop_place"] == "fisch")
        switch(opts, "Always hop in the main Fisch world (off: the place you're in now)", self.hop_main_var,
               lambda: self._set_cfg("hop_place", "fisch" if self.hop_main_var.get() else "current")
               ).pack(anchor="w", pady=(10, 0))

    def _hop_wanted(self):
        picked = [n for n, v in self.hop_vars.items() if v.get()]
        extra = [t.strip() for t in self.hop_custom.get().split(",") if t.strip()]
        return picked + extra

    def _hop_events_changed(self):
        self.cfg["hop_events"] = [n for n, v in self.hop_vars.items() if v.get()]
        self.cfg["hop_custom"] = self.hop_custom.get()
        self._save_soon()
        wanted = self._hop_wanted()
        if not (self.hopper and self.hopper.running):
            self.hop_status.configure(text=("Looking for: " + ", ".join(wanted)) if wanted else "Pick an event below.")

    def _hop_number(self, key, widget):
        try:
            v = int(float(widget.get()))
        except ValueError:
            return
        self._set_cfg(key, max(3 if key == "hop_look_seconds" else 1, min(v, 120 if key == "hop_look_seconds" else 1000)))

    def _toggle_hop(self):
        if self.hopper and self.hopper.running:
            self.log("Stop requested (server hop)")
            self.hopper.stop()
            return
        wanted = self._hop_wanted()
        if not wanted:
            self.hop_status.configure(text="Pick at least one event first.")
            return
        if self.macro.running:
            self.log("Stopping fishing to hop servers.")
            self.macro.stop()
        cfg = dict(self.cfg, hop_events=wanted)
        self.hopper = fisch_hop.Hopper(cfg, log=lambda m: self.events.put(("log", m)),
                                       on_status=lambda t: self.events.put(("hop_status", t)),
                                       on_found=lambda ev, job: self.events.put(("hop_found", ev)))
        self.hopper.start()
        self.hop_btn.configure(text="\u25A0   Stop hopping", fg_color=C["red"], hover_color=C["red_hover"])
        self.hop_status.configure(text="Starting...")

    # --------------------------------------------------------- Find fish tab --
    def _build_finder(self, tab):
        self.dex = fisch_fishdex.FishDex(fm.HERE, fm.BUNDLE_DIR)
        data = fc.load_catch_data(fm.HERE, fm.BUNDLE_DIR)
        self.dex.set_mutations([m["name"] for m in data.get("mutations", []) if m.get("name")])
        self.last_fish = None
        top = card(tab, "Where do I find...", "Type any fish (mutations like \"Holly\" or \"Sparkling\" are fine) "
                                              "- it shows the island, the exact fishing spots and the best time and bait.")
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        self.fish_picker = SearchPicker(row, self.dex.names, command=self._show_fish)
        self.fish_picker.pack(side="left", fill="x", expand=True)
        self.fish_picker.bind("<Return>", lambda e: self._show_fish(self.fish_picker.get()), add="+")
        button(row, "Last catch", lambda: self._show_fish(self.last_fish) if self.last_fish else
               self._finder_message("No catch read yet - catch a fish first."), width=96).pack(side="left", padx=(8, 0))

        res_outer = ctk.CTkFrame(tab, fg_color=C["surface"], corner_radius=14, border_width=1,
                                 border_color=C["border"])
        res_outer.pack(fill="x", pady=(0, 10), padx=2)
        self.finder_card = ctk.CTkFrame(res_outer, fg_color="transparent")
        self.finder_card.pack(fill="x", padx=14, pady=12)
        src = f"Data: fischipedia.org ({len(self.dex.names)} fish" + \
              (f", {self.dex.retrieved})" if self.dex.retrieved else ")")
        ctk.CTkLabel(tab, text=src, font=(FONT, 10), text_color=C["muted"], anchor="w").pack(fill="x", padx=4)
        self._finder_message("Pick a fish above to see where it lives.")

    def _finder_message(self, text):
        for w in self.finder_card.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.finder_card, text=text, font=(FONT, 12), text_color=C["muted"], anchor="w",
                     justify="left", wraplength=400).pack(fill="x")

    def _show_fish(self, query):
        import webbrowser
        self.tabs.set("Find fish")
        hit = self.dex.lookup(query or "")
        if not hit:
            self._finder_message(f"Couldn't find \"{query}\" - check the spelling, or try just the fish's name.")
            return
        name, info, mutation = hit
        self.fish_picker.set(name)
        for w in self.finder_card.winfo_children():
            w.destroy()
        head = ctk.CTkFrame(self.finder_card, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text=name, font=(FONT, 18, "bold"), text_color=C["text"], anchor="w").pack(side="left")
        rarity = info.get("rarity", "")
        if rarity:
            chip(head, rarity.upper(), self.dex.rarity_colour(rarity)).pack(side="left", padx=(10, 0))
        if mutation:
            ctk.CTkLabel(self.finder_card, text=f"\"{mutation}\" is a mutation - showing the base fish.",
                         font=(FONT, 11), text_color=C["muted"], anchor="w").pack(fill="x", pady=(2, 0))
        grid = ctk.CTkFrame(self.finder_card, fg_color=C["surface2"], corner_radius=12)
        grid.pack(fill="x", pady=(10, 8))
        grid.columnconfigure(1, weight=1)
        for i, (label, value) in enumerate(self.dex.where(info)):
            ctk.CTkLabel(grid, text=label, font=(FONT, 11, "bold"), text_color=C["muted"], anchor="nw",
                         width=110).grid(row=i, column=0, sticky="nw", padx=(12, 6), pady=4)
            ctk.CTkLabel(grid, text=value, font=(FONT, 12, "bold" if i == 0 else "normal"),
                         text_color=C["accent"] if i == 0 else C["text"], anchor="nw", justify="left",
                         wraplength=280).grid(row=i, column=1, sticky="nw", padx=(0, 12), pady=4)
        btns = ctk.CTkFrame(self.finder_card, fg_color="transparent")
        btns.pack(fill="x")
        btns.columnconfigure((0, 1), weight=1, uniform="fb")
        button(btns, "Fish wiki page", lambda: webbrowser.open(info.get("wiki") or self.dex.wiki(name)),
               kind="primary").grid(row=0, column=0, sticky="ew", padx=(0, 4))
        area = info.get("bestiary")
        b = button(btns, f"Where is {short(area, 18)}?" if area else "Area", lambda: webbrowser.open(self.dex.wiki(area)))
        b.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        if not area or area in ("Regionless", "Admin-Exclusive"):
            b.configure(state="disabled")

    # ------------------------------------------------------------ Goals tab --
    def _build_goals(self, tab):
        data = fc.load_catch_data(fm.HERE, fm.BUNDLE_DIR)
        self.mutation_names = ["(any)"] + sorted({m["name"] for m in data.get("mutations", []) if m.get("name")})
        names = set(data.get("fish_names", []))
        names |= {r["name"] for r in data.get("relics", []) if r.get("name")}
        names |= {i["name"] if isinstance(i, dict) else i for i in data.get("notable_items", [])}
        self.item_names = ["(any)"] + sorted(n for n in names if n)

        gl = card(tab, "Fish until...", "The macro stops as soon as ANY enabled goal is reached.")
        self.goal_rows = ctk.CTkFrame(gl, fg_color="transparent")
        self.goal_rows.pack(fill="x", pady=(4, 0))

        add = card(tab, "Add a goal")
        self.goal_kind = tk.StringVar(value="A catch")
        ctk.CTkSegmentedButton(add, values=list(GOAL_KINDS), variable=self.goal_kind,
                               command=lambda v: self._goal_kind_changed(), fg_color=C["surface2"],
                               selected_color=C["accent"], selected_hover_color=C["accent_hover"],
                               unselected_color=C["surface2"], unselected_hover_color=C["hover"],
                               font=(FONT, 12), height=32, corner_radius=10).pack(fill="x", pady=(6, 8))
        g = ctk.CTkFrame(add, fg_color="transparent")
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        self.g_fish = SearchPicker(g, self.item_names)
        self.g_mut = SearchPicker(g, self.mutation_names)
        self.g_kg, self.g_text = entry(g), entry(g)
        self.g_count = entry(g, width=90)
        self.g_fish.set("(any)")
        self.g_mut.set("(any)")
        self.g_count.insert(0, "1")
        self.goal_fields = [self.g_fish, self.g_mut, self.g_kg, self.g_text]
        self.count_lbl = ctk.CTkLabel(g, text="How many", font=(FONT, 12), text_color=C["text"], anchor="w")
        for i, (label, w) in enumerate((("Fish / item", self.g_fish), ("Mutation", self.g_mut),
                                        ("Min weight (kg)", self.g_kg), ("Text contains", self.g_text),
                                        (None, self.g_count))):
            lbl = self.count_lbl if label is None else ctk.CTkLabel(g, text=label, font=(FONT, 12),
                                                                     text_color=C["text"], anchor="w")
            lbl.grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
            w.grid(row=i, column=1, sticky="ew" if label else "w", pady=3)
        ctk.CTkLabel(add, text="Leave a field on (any) / empty to match anything.\n"
                               "e.g.  Shiny + Megalodon  \u00b7  Enchant Relic \u00d73  \u00b7  Sturgeon \u2265 500 kg",
                     font=(FONT, 11), text_color=C["muted"], anchor="w", justify="left").pack(fill="x", pady=(8, 8))
        button(add, "+  Add goal", self._add_goal, "primary", height=38).pack(fill="x")

        rd = card(tab, "Catch reading")
        self.catch_area_row = ctk.CTkFrame(rd, fg_color=C["surface2"], corner_radius=10)
        self.catch_area_row.pack(fill="x", pady=(6, 8))
        self.catch_area_lbl = ctk.CTkLabel(self.catch_area_row, text="", font=(FONT, 11), anchor="w",
                                           justify="left", wraplength=360)
        self.catch_area_lbl.pack(fill="x", padx=12, pady=8)
        rb = ctk.CTkFrame(rd, fg_color="transparent")
        rb.pack(fill="x")
        rb.columnconfigure((0, 1), weight=1, uniform="rd")
        button(rb, "Set catch text area", lambda: self.begin_capture("catch")).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        button(rb, "Test read (3 s delay)", self._test_read).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.log_catches_var = tk.BooleanVar(value=self.cfg["log_catches"])
        switch(rd, "Log every catch to catch_log.csv", self.log_catches_var,
               lambda: self._set_cfg("log_catches", self.log_catches_var.get())).pack(anchor="w", pady=(10, 0))

        al = card(tab, "When a goal is reached")
        self.alert_vars = {}
        for key, text in (("sound", "Play an alert sound"), ("front", "Bring this window to the front"),
                          ("screenshot", "Save a screenshot")):
            var = tk.BooleanVar(value=self.cfg["goal_alerts"].get(key, True))
            self.alert_vars[key] = var
            switch(al, text, var, self._alerts_changed).pack(anchor="w", pady=2)
        self._goal_kind_changed()
        self._refresh_goals()
        self._refresh_catch_area()

    # ============================================================ goals ==
    def _set_cfg(self, key, value):
        self.cfg[key] = value
        self._save_soon()

    def _alerts_changed(self):
        self._set_cfg("goal_alerts", {k: v.get() for k, v in self.alert_vars.items()})

    def _goal_kind_changed(self):
        kind = GOAL_KINDS[self.goal_kind.get()]
        state = "normal" if kind == "catch" else "disabled"
        for w in self.goal_fields:
            w.configure(state=state, text_color=C["text"] if state == "normal" else C["muted"])
        self.count_lbl.configure(text={"catch": "How many", "catches": "Catches", "minutes": "Minutes"}[kind])

    def _refresh_goals(self, progress=None):
        for w in self.goal_rows.winfo_children():
            w.destroy()
        if not self.cfg["goals"]:
            ctk.CTkLabel(self.goal_rows, text="No goals yet - the macro fishes until you stop it.",
                         font=(FONT, 12), text_color=C["muted"], anchor="w").pack(fill="x", pady=4)
            return
        enabled = [g for g in self.cfg["goals"] if g.get("enabled", True)]
        prog = dict(zip(map(id, enabled), progress)) if progress else {}
        icons = {"catch": "\u25C6", "catches": "#", "minutes": "\u25F7"}
        for i, g in enumerate(self.cfg["goals"]):
            on = g.get("enabled", True)
            row = ctk.CTkFrame(self.goal_rows, fg_color=C["surface2"], corner_radius=10)
            row.pack(fill="x", pady=3)
            top = ctk.CTkFrame(row, fg_color="transparent")
            top.pack(fill="x", padx=10, pady=(8, 4 if id(g) in prog else 8))
            var = tk.BooleanVar(value=on)
            ctk.CTkSwitch(top, text="", variable=var, width=36, switch_width=34, switch_height=17,
                          progress_color=C["accent"], fg_color=C["hover"],
                          command=lambda i=i: self._toggle_goal(i)).pack(side="left")
            ctk.CTkLabel(top, text=f"{icons.get(g.get('kind'), '')}  {fc.goal_label(g)}", font=(FONT, 12, "bold"),
                         text_color=C["text"] if on else C["muted"], anchor="w").pack(side="left", fill="x", expand=True)
            ctk.CTkButton(top, text="\u2715", width=28, height=28, corner_radius=8, fg_color="transparent",
                          hover_color=C["hover"], text_color=C["muted"], font=(FONT, 12),
                          command=lambda i=i: self._remove_goal(i)).pack(side="right")
            if id(g) in prog:
                done, total = prog[id(g)]
                ctk.CTkLabel(top, text=f"{min(done, total)}/{total}", font=(FONT, 11, "bold"),
                             text_color=C["accent"]).pack(side="right", padx=6)
                bar = ctk.CTkProgressBar(row, height=6, corner_radius=3, progress_color=C["accent"],
                                         fg_color=C["hover"])
                bar.pack(fill="x", padx=12, pady=(0, 10))
                bar.set(min(done / max(total, 1), 1.0))

    def _refresh_catch_area(self):
        if not fc.OCR_AVAILABLE:
            txt, col = "\u2715  Windows text reading (OCR) isn't available, so catch goals can't work.", C["red"]
        elif self.cfg.get("catch_region"):
            txt, col = "\u2713  Catch text area set - only that area is read after each catch.", C["green"]
        else:
            txt, col = ("!  Catch text area not set. Catch a fish, then set it (keep chat and hotbar out of "
                        "the box).", C["yellow"])
        self.catch_area_lbl.configure(text=txt, text_color=col)

    def _add_goal(self):
        kind = GOAL_KINDS[self.goal_kind.get()]
        try:
            count = max(1, int(self.g_count.get().strip() or 1))
        except ValueError:
            self.log("'How many' must be a whole number.")
            return
        goal = {"kind": kind, "count": count, "enabled": True}
        if kind == "catch":
            fish, mut = self.g_fish.get().strip(), self.g_mut.get().strip()
            goal["fish"] = "" if fish == "(any)" else fish
            goal["mutation"] = "" if mut == "(any)" else mut
            goal["text"] = self.g_text.get().strip()
            kg = self.g_kg.get().strip()
            if kg:
                try:
                    goal["min_kg"] = float(kg.replace(",", ""))
                except ValueError:
                    self.log("Min weight must be a number.")
                    return
            if not (goal["fish"] or goal["mutation"] or goal["text"] or goal.get("min_kg")):
                self.log("That goal would match ANY catch - pick a fish, mutation, weight or text.")
                return
        self.cfg["goals"].append(goal)
        self._save_soon()
        self._refresh_goals()
        self.log(f"Goal added: {fc.goal_label(goal)}")

    def _remove_goal(self, i):
        if 0 <= i < len(self.cfg["goals"]):
            self.cfg["goals"].pop(i)
            self._save_soon()
            self._refresh_goals()

    def _toggle_goal(self, i):
        if 0 <= i < len(self.cfg["goals"]):
            g = self.cfg["goals"][i]
            g["enabled"] = not g.get("enabled", True)
            self._save_soon()
            self._refresh_goals()

    def _test_read(self):
        if not fc.OCR_AVAILABLE:
            self.log("OCR isn't available on this PC.")
            return
        self.log("Reading the catch area in 3 seconds - switch to Roblox...")

        def read():
            with fm.MSS() as sct:
                region = self.cfg.get("catch_region")
                if not region:
                    mon = sct.monitors[1]
                    region = [mon["left"], mon["top"], mon["left"] + mon["width"], mon["top"] + mon["height"]]
                text = fc.ocr(fm.grab(sct, region))
            self.log("Read: " + (text.replace("\n", " | ") if text else "(no text found)"))
        self.root.after(3000, read)

    def _prepare_goals(self):
        """Wires goal tracking into the macro before it starts."""
        goals = [g for g in self.cfg["goals"] if g.get("enabled", True)]
        self.tracker = fc.GoalTracker(goals)
        catch_goals = any(g.get("kind") == "catch" for g in goals)
        if catch_goals and not fc.OCR_AVAILABLE:
            self.log("Warning: OCR unavailable - catch goals will never trigger.")
        read = fc.OCR_AVAILABLE and (catch_goals or self.cfg["log_catches"])
        self.macro.on_catch_text = self._on_catch_text if read else None
        self.macro.should_stop = self._time_goal if goals else None
        if goals:
            self._refresh_goals(self.tracker.progress_values())

    # called from the macro thread
    def _on_catch_text(self, text):
        done = self.tracker.on_catch(text)
        if self.cfg["log_catches"]:
            fc.append_log(fm.HERE, text, done)
        self.events.put(("catch_text", text))
        self.events.put(("goals", self.tracker.progress_values()))
        if done:
            label = fc.goal_label(done)
            if self.cfg["goal_alerts"].get("screenshot", True):
                self._save_goal_screenshot()
            self.events.put(("goal_hit", label))
            return label
        return None

    def _time_goal(self):
        g = self.tracker.time_up() if self.tracker else None
        if g:
            self.events.put(("goal_hit", fc.goal_label(g)))
            return fc.goal_label(g)
        return None

    def _save_goal_screenshot(self):
        folder = os.path.join(fm.HERE, "goal_screenshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("goal_%Y%m%d_%H%M%S.png"))
        with fm.MSS() as sct:
            shot = sct.grab(sct.monitors[1])
            fm.mss.tools.to_png(shot.rgb, shot.size, output=path)
        self.events.put(("log", f"Screenshot saved: goal_screenshots\\{os.path.basename(path)}"))

    def _goal_alert(self, label):
        alerts = self.cfg["goal_alerts"]
        self.log(f"GOAL REACHED: {label}")
        self.status_line.configure(text_color=C["green"])
        if alerts.get("sound", True):
            import winsound
            for i in range(4):
                self.root.after(i * 700, lambda: winsound.PlaySound(
                    "SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC))
        if alerts.get("front", True):
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self.root.lift()
            self.root.after(300, lambda: self.root.attributes("-topmost", self.top_var.get()))
        self.tabs.set("Goals")

    # ========================================================== actions ==
    def log(self, msg):
        self._log_to_file(msg)
        self.status_line.configure(text=msg, text_color=C["yellow"])
        self.log_box.configure(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S  ") + msg + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 1500:   # don't grow forever overnight
            self.log_box.delete("1.0", "500.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _log_to_file(self, msg):
        """Session log next to the app (macro_log.txt) - handy for diagnosing problems."""
        path = os.path.join(fm.HERE, "macro_log.txt")
        try:
            if os.path.exists(path) and os.path.getsize(path) > 3_000_000:    # ~a whole night per file
                os.replace(path, path + ".old")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")
        except OSError:
            pass

    def set_state(self, state):
        self.state_lbl.configure(text=state)
        self.dot.itemconfig(self.dot_id, fill=STATE_COLORS.get(state, C["muted"]))

    def _set_start_button(self, running):
        if running:
            self.start_btn.configure(text="\u25A0   Stop", fg_color=C["red"], hover_color=C["red_hover"])
        else:
            self.start_btn.configure(text="\u25B6   Start fishing", fg_color=C["accent"],
                                     hover_color=C["accent_hover"])

    def _keep_clear_of_reel(self, eff):
        """The macro reads the screen: if this window sits where the reel, the catch message
        or the hotbar appear, its dark panels and edges get mistaken for the reel / fish.
        Move it to free space (right side, top) before starting."""
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        try:
            hwnd = int(self.root.wm_frame(), 16)
        except (ValueError, tk.TclError):
            return
        rc = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rc))
        w, h = rc.right - rc.left, rc.bottom - rc.top
        SW, SH = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        busy = [(int(SW * 0.15), int(SH * 0.70), int(SW * 0.85), SH)]          # catch message + hotbar
        reg = eff.get("reel_region")
        if reg:
            busy.append((reg[0] - 20, reg[1] - 40, reg[2] + 20, reg[3] + 20))

        def overlap(x, y):
            return sum(max(0, min(x + w, b[2]) - max(x, b[0])) * max(0, min(y + h, b[3]) - max(y, b[1]))
                       for b in busy)
        if overlap(rc.left, rc.top) == 0:
            return
        spots = [(SW - w - 8, 8), (8, 8), (SW - w - 8, max(8, SH - h - 60))]
        x, y = min(spots, key=lambda p: overlap(*p))
        if overlap(x, y) >= overlap(rc.left, rc.top):
            self.log("Note: this window covers part of the reel area - move it aside if fishing misbehaves.")
            return
        u.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)   # NOSIZE|NOZORDER|NOACTIVATE
        self.log("Moved this window out of the reel area (it was covering part of it).")

    def _button_toggle(self):
        # CTk buttons fire on mouse RELEASE: only count it if the button was really
        # pressed just before (a release injected by the macro must not toggle it).
        if time.time() - self._btn_down_at > 1.5:
            return
        self._btn_down_at = 0.0
        self.toggle(source="Start/Stop button")

    def toggle(self, source="F8"):
        if self.hopper and self.hopper.running:
            self.log(f"Stop requested ({source}) - server hop")
            self.hopper.stop()
            return
        if self.macro.running:
            self.log(f"Stop requested ({source})")
            self.macro.stop()
            return
        eff = self.eff()
        rhythm_rod = bool((eff.get("mech") or {}).get("rhythm", {}).get("lanes"))
        calibrated = eff["reel_region"] and (eff.get("bar_band") or eff["bar_color"])
        if not rhythm_rod and not calibrated:
            if eff.get("auto_calibrate", True):
                self.log("Auto-calibrate is on - the reel will be detected the first time it appears.")
            else:
                self.log("Calibrate the reel bar first, or turn Auto-calibrate on (Fishing tab -> Calibration).")
                self.tabs.set("Fishing")
                return
        if eff["shake_mode"] == "click" and not eff["shake_color"]:
            self.log("Shake: mouse mode with no shake button captured - the macro just waits for the reel "
                     "(fine for rods with no shake button). If a shake button shows up, capture it under Calibration.")
        rod = self.active_rod()
        if rod and fm.mech.needs_setup(self.cfg["profiles"].get(rod, {}), rod):
            self.log(f"Note: {rod}'s special mechanics aren't set up - running it as a normal rod.")
        catch_goals = any(g.get("kind") == "catch" and g.get("enabled", True) for g in self.cfg["goals"])
        if catch_goals and not self.cfg.get("catch_region"):
            self.log("You have catch goals but no catch text area. Catch a fish, then Goals tab -> "
                     "'Set catch text area' (otherwise hotbar/chat text could trigger a goal).")
            self.tabs.set("Goals")
            return
        self.macro.cfg = eff
        self._keep_clear_of_reel(eff)
        self._prepare_goals()
        self.started_at = time.time()
        self.catches = 0
        self.catch_lbl.configure(text="0")
        self.macro.start()
        self._set_start_button(True)

    # ===================================================== rod profiles ==
    def active_rod(self):
        return self.cfg.get("active_rod")

    def eff(self):
        return fm.effective_config(self.cfg)

    def set_value(self, key, value):
        """Writes a setting to the active rod's profile, or globally if no rod."""
        rod = self.active_rod()
        if rod and key in fm.PROFILE_KEYS:
            self.cfg["profiles"].setdefault(rod, {})[key] = value
        else:
            self.cfg[key] = value
        self.macro.cfg = self.eff()  # takes effect from the next cast/reel
        self._save_soon()

    def _rod_selected(self, name):
        if name not in self.all_rod_names:
            return
        self.rod_picker.set(name)
        new_rod = None if name == NO_ROD else name
        first_time = new_rod and new_rod not in self.cfg["profiles"]
        self.cfg["active_rod"] = new_rod
        if first_time:
            self.cfg["profiles"][new_rod] = fm.suggest_profile(self.rods.get(new_rod, {}))
            self.log(f"New profile for {new_rod} created from its stats.")
        self._load_rod_into_ui()
        self.macro.cfg = self.eff()
        self._save_soon()
        self.root.focus_set()

    def _apply_suggested(self):
        rod = self.active_rod()
        if not rod:
            self.log("Pick a rod first.")
            return
        prof = self.cfg["profiles"].setdefault(rod, {})
        prof.update(fm.suggest_profile(self.rods.get(rod, {})))
        self._load_rod_into_ui()
        self.macro.cfg = self.eff()
        self._save_soon()
        self.log(f"Applied suggested settings for {rod}.")

    def _open_wiki(self):
        import webbrowser
        r = self.rods.get(self.active_rod() or "", {})
        if r.get("wiki"):
            webbrowser.open(r["wiki"])

    def _reset_rod(self):
        rod = self.active_rod()
        if not rod:
            return
        self.cfg["profiles"][rod] = {}
        self._load_rod_into_ui()
        self.macro.cfg = self.eff()
        self._save_soon()
        self.log(f"{rod} now uses the global settings.")

    def _load_rod_into_ui(self):
        rod = self.active_rod()
        eff = self.eff()
        for key, (var, lbl, fmt) in self.slider_vars.items():
            var.set(eff[key])
            lbl.configure(text=fmt.format(eff[key]))
        self.mode_var.set(next(k for k, v in SHAKE_MODES.items() if v == eff["shake_mode"]))
        self.od_var.set(next((k for k, v in OVERDRIVE_MODES.items() if v == eff.get("overdrive", "auto")), "Auto"))
        for key, var in self.flag_vars.items():
            var.set(bool(eff[key]))
        if not rod:
            self.mech_row.pack_forget()
            self.chip_row.pack_forget()
            self.badge.configure(text="GLOBAL", fg_color=C["muted"])
            self.support_lbl.pack_configure(pady=(4, 8))
            self.support_lbl.configure(text=f"{len(self.rods)} rods in the database. Pick the rod you have "
                                            "equipped to get settings tuned for it.")
            self.ability_lbl.pack_forget()
            self.settings_scope.configure(text="Editing: global settings (used by rods without their own)")
            return
        self.settings_scope.configure(text=f"Editing: {rod} profile")
        r = self.rods.get(rod, {})
        self.chip_row.pack(fill="x", after=self.rod_picker)
        mx = r.get("max_kg")
        for key, text in (("Lure", f"Lure {fmt_stat(r.get('lure_speed'))}"),
                          ("Luck", f"Luck {fmt_stat(r.get('luck'))}"),
                          ("Control", f"Ctl {fmt_stat(r.get('control'), pct=False)}"),
                          ("Resil.", f"Res {fmt_stat(r.get('resilience'))}"),
                          ("Max", f"{'\u221E' if mx == 'inf' else (mx if mx is not None else '?')} kg")):
            self.chips[key].configure(text=text)
        level, reasons = fm.rod_support(dict(r, name=rod))
        prof = self.cfg["profiles"].get(rod, {})
        if level == "special" and fm.mech.needs_setup(prof, rod):
            level = "setup"
        text, color = SUPPORT_BADGES[level]
        self.badge.configure(text=text, fg_color=color)
        detail = "; ".join(reasons)
        if level == "setup":
            detail = "One-time setup needed - press 'Set up special mechanics'.  " + detail
        self.support_lbl.configure(text=detail or "Works with the standard reel macro.")
        bits = []
        if r.get("passive"):
            bits.append(f"Ability: {short(r['passive'], 150)}")
        if r.get("macro_notes") and rod not in fm.mech.RECIPES:
            bits.append(f"Minigame: {short(r['macro_notes'], 150)}")
        self.ability_lbl.configure(text="\n".join(bits))
        self.ability_lbl.pack(fill="x", pady=(2, 8), after=self.support_lbl)
        recipe = fm.mech.RECIPES.get(rod)
        if recipe and recipe["steps"]:
            self.mech_row.pack(fill="x", pady=(8, 0))
            self.mech_btn.configure(text="\u2699  Redo special mechanics setup" if level == "special"
                                    else "\u2699  Set up special mechanics")
            rhythm = (prof.get("mech") or {}).get("rhythm")
            if rhythm is not None or "rhythm" in recipe["mech"]:
                self.keys_var.set((rhythm or recipe["mech"]["rhythm"]).get("keys", "dfjk"))
                self.keys_frame.pack(side="left")
            else:
                self.keys_frame.pack_forget()
        else:
            self.mech_row.pack_forget()

    def _slider(self, key, var, step, fmt, lbl):
        v = round(round(var.get() / step) * step, 3)
        if isinstance(fm.DEFAULTS[key], int):
            v = int(v)
        lbl.configure(text=fmt.format(v))
        self.set_value(key, v)

    def _mode_changed(self, value=None):
        self.set_value("shake_mode", SHAKE_MODES[self.mode_var.get()])

    def _save_soon(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(400, lambda: fm.save_config(self.cfg))

    def _set_auto_cal(self):
        self._set_cfg("auto_calibrate", self.auto_cal_var.get())
        self.macro.cfg = self.eff()
        self._refresh_calibration()

    def _refresh_calibration(self):
        auto = self.cfg.get("auto_calibrate", True)
        reel_ok = bool(self.cfg.get("reel_region") and self.cfg.get("bar_band"))
        done = {"reel": reel_ok, "shake": bool(self.cfg["shake_color"])}
        subs = {"reel": ("auto-detected" if auto else "calibrated",
                         "will auto-detect on the first reel" if auto else "required"),
                "shake": ("mouse mode clicks it", "optional - only if your rod shows a shake button")}
        for key, (status, sub, text) in self.cal_rows.items():
            ok = done[key]
            waiting = key == "reel" and auto and not ok
            status.configure(text=f"{'\u2713' if ok else ('\u25CC' if waiting else '\u25CB')}  {text}",
                             text_color=C["green"] if ok else (C["blue"] if waiting else
                                                               C["yellow"] if key == "reel" else C["muted"]))
            sub.configure(text=subs[key][0 if ok else 1])

    def _apply_autocal(self, cal):
        """Stores what the macro's auto-calibration found."""
        for k, v in cal.items():
            self.cfg[k] = v
        for prof in self.cfg["profiles"].values():   # stale per-rod colours would override it
            prof.pop("bar_color", None)
            prof.pop("fish_color", None)
        fm.save_config(self.cfg)
        self._refresh_calibration()

    # ====================================================== calibration ==
    def begin_capture(self, kind):
        if self.macro.running:
            self.log("Stop the macro before calibrating.")
            return
        self.pending_capture = kind
        self.set_state("Calibrating")
        if kind == "mech":
            w = self.wizard
            what = w["steps"][w["i"]]["say"]
            prefix = f"[{w['rod']} setup {w['i'] + 1}/{len(w['steps'])}] "
        else:
            what = {"reel": "the reel minigame (bar + fish)", "shake": "a SHAKE button",
                    "catch": "the catch popup (catch a fish first)"}[kind]
            prefix = ""
        self.log(f"{prefix}Switch to Roblox, get {what} on screen, then press F7.")

    def begin_mech_setup(self):
        rod = self.active_rod()
        recipe = fm.mech.RECIPES.get(rod or "")
        if not recipe or not recipe["steps"]:
            return
        prof = self.cfg["profiles"].setdefault(rod, {})
        old = prof.get("mech") or {}
        prof["mech"] = fm.mech.recipe_template(rod)
        if old.get("rhythm", {}).get("keys"):
            prof["mech"].setdefault("rhythm", {})["keys"] = old["rhythm"]["keys"]
        self.wizard = {"rod": rod, "steps": recipe["steps"], "i": 0}
        self.log(f"Setting up {rod}: {recipe['summary']}")
        self.begin_capture("mech")

    def _mech_capture(self, img, mon):
        w = self.wizard
        step = w["steps"][w["i"]]
        n = len(step["picks"])
        picks = [(k, f"{i + 1}/{n}  {p}") for i, (k, p) in enumerate(step["picks"])]
        res = PickOverlay(self.root, picks).result
        if not res:
            self.wizard = None
            self.set_state("Stopped")
            self.log("Mechanics setup cancelled.")
            return
        prof = self.cfg["profiles"].setdefault(w["rod"], {})
        fm.mech.apply_step(prof, w["rod"], step, img, mon, res)
        w["i"] += 1
        if w["i"] < len(w["steps"]):
            self.begin_capture("mech")
            return
        prof["mech"]["_ready"] = True
        self.wizard = None
        self.set_state("Stopped")
        self.macro.cfg = self.eff()
        fm.save_config(self.cfg)
        self._load_rod_into_ui()
        self.log(f"{w['rod']} special mechanics ready.")

    def _keys_changed(self):
        rod = self.active_rod()
        if not rod:
            return
        keys = self.keys_var.get().strip().lower()
        parts = keys.split() if " " in keys else list(keys)
        bad = [k for k in parts if k not in fm.SCANCODES]
        if len(parts) != 4 or bad:
            self.log("Lane keys must be 4 keys, e.g. 'dfjk', 'asdf' or 'left up down right'.")
            return
        mech = self.cfg["profiles"].setdefault(rod, {}).setdefault("mech", fm.mech.recipe_template(rod))
        mech.setdefault("rhythm", {"tolerance": 30})["keys"] = keys
        self.macro.cfg = self.eff()
        self._save_soon()
        self.log(f"Lane keys for {rod}: {keys}")

    def _capture(self, kind):
        self.pending_capture = None
        img, mon = fm.capture_screen()
        if kind == "mech":
            return self._mech_capture(img, mon)
        if kind == "catch":
            res = PickOverlay(self.root, [("rect", "Drag a box around the catch popup text "
                                                   "(fish name, mutation, weight) - leave chat OUT")]).result
            self.set_state("Stopped")
            if not res:
                self.log("Calibration cancelled.")
                return
            b = res[0]
            self.cfg["catch_region"] = [b[0] + mon["left"], b[1] + mon["top"], b[2] + mon["left"], b[3] + mon["top"]]
            fm.save_config(self.cfg)
            self._refresh_catch_area()
            text = fc.ocr(img[b[1]:b[3], b[0]:b[2]]) if fc.OCR_AVAILABLE else ""
            self.log("Catch area set. It reads: " + (text.replace("\n", " | ") if text else "(no text found)"))
            return
        if kind == "reel":
            steps = [("rect", "1/3  Drag a box around the whole reel track, end to end (a little extra is fine)"),
                     ("point", "2/3  Click the BRIGHT part of YOUR bar (the rainbow bar you control)"),
                     ("point", "3/3  Click the solid body of the FISH icon (not its outline)")]
        else:
            steps = [("point", "Click on a solid-colored part of the SHAKE button")]
        res = PickOverlay(self.root, steps).result
        self.set_state("Stopped")
        if not res:
            self.log("Calibration cancelled.")
            return
        if kind == "reel":
            ok, info = fm.apply_reel_calibration(self.cfg, img, mon, *res)
            rod = self.active_rod()
            if rod:  # this rod's bar may look different from others
                prof = self.cfg["profiles"].setdefault(rod, {})
                prof["bar_color"], prof["fish_color"] = self.cfg["bar_color"], self.cfg["fish_color"]
            self.macro.cfg = self.eff()
            self.log(f"Reel calibrated{' for ' + rod if rod else ''} ({info}).")
            if not ok:
                self.log("Warning: detection failed on that screenshot. Retry or raise Color tolerance.")
        else:
            fm.apply_shake_calibration(self.cfg, img, res[0])
            self.mode_var.set("Mouse (safe)")
            self.set_value("shake_mode", "click")
            self.log(f"Shake button colour saved - mouse mode will click it when it shows up.")
        fm.save_config(self.cfg)
        self._refresh_calibration()

    # ============================================================= loop ==
    def _check_newer_build(self):
        """Tells the user when a newer FischMacro.exe was put in the folder while this one runs
        (otherwise it's easy to keep using an old copy)."""
        if self._newer_warned or not getattr(sys, "frozen", False):
            return
        exe = os.path.join(fm.HERE, "FischMacro.exe")
        try:
            newer = os.path.getmtime(exe) > self._opened_at + 5
        except OSError:
            return
        if newer:
            self._newer_warned = True
            self.log("A NEWER VERSION of FischMacro.exe is in this folder - close this window and open it.")

    def _tick(self):
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 300 == 0:
            self._check_newer_build()
        if self.hotkeys.pressed(fm.VK_F8) and not self.pending_capture:
            self.toggle()
        if self.pending_capture and self.hotkeys.pressed(fm.VK_F7):
            self._capture(self.pending_capture)

        while not self.events.empty():
            kind, val = self.events.get()
            if kind == "log":
                self.log(val)
            elif kind == "state":
                self.set_state(val)
                if val == "Stopped":
                    self._set_start_button(False)
                    self.started_at = None
            elif kind == "hop_status":
                self.hop_status.configure(text=val)
                if val == "Stopped" or val.startswith("Found"):
                    self.hop_btn.configure(text="\u21C4   Start hopping", fg_color=C["accent"],
                                           hover_color=C["accent_hover"])
            elif kind == "hop_found":
                self.hop_status.configure(text=f"Found {val}! You're in that server now.")
                self.set_state(f"Found {val}")
            elif kind == "catch":
                self.catches += 1
                self.catch_lbl.configure(text=str(self.catches))
            elif kind == "catch_text":
                line = fc.first_line(val)
                self.last_catch_lbl.configure(text=f"Last catch:  {line}")
                caught = fc.catch_line(val)
                if caught:
                    self.last_fish = caught.split("  ")[0]
                if line.startswith("(no new catch message"):
                    self.log(f"Got away? {line}")
                    self.catches = max(0, self.catches - 1)      # it was counted at the reel's end
                    self.catch_lbl.configure(text=str(self.catches))
                else:
                    self.log(f"Caught: {line}")
            elif kind == "goals":
                self._refresh_goals(val)
            elif kind == "goal_hit":
                self._goal_alert(val)
            elif kind == "calibrated":
                self._apply_autocal(val)

        if self.started_at:
            s = int(time.time() - self.started_at)
            self.time_lbl.configure(text=f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}")
            if s >= 60:
                self.rate_lbl.configure(text=f"{self.catches * 3600 / s:.0f}")
        self.root.after(30, self._tick)


class PickOverlay:
    """Fullscreen frozen screenshot; collects a rect and/or points. .result is None if cancelled."""

    def __init__(self, master, steps):
        self.steps, self.results, self.result = steps, [], None
        self.win = tk.Toplevel(master)
        self.win.attributes("-fullscreen", True)
        self.win.attributes("-topmost", True)
        self.photo = tk.PhotoImage(file=fm.SHOT_PATH)
        cv = self.cv = tk.Canvas(self.win, highlightthickness=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)
        cv.create_image(0, 0, image=self.photo, anchor="nw")
        self.bg = cv.create_rectangle(0, 0, 0, 0, fill=C["bg"], outline=C["accent"], width=2)
        self.label = cv.create_text(28, 24, anchor="nw", fill="white", font=(FONT, 16, "bold"))
        self.start = self.rect = None
        cv.bind("<ButtonPress-1>", self._press)
        cv.bind("<B1-Motion>", self._drag)
        cv.bind("<ButtonRelease-1>", self._release)
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        self._prompt()
        self.win.focus_force()
        self.win.grab_set()
        master.wait_window(self.win)

    def _prompt(self):
        self.cv.itemconfig(self.label, text=f"{self.steps[len(self.results)][1]}      Esc = cancel")
        x0, y0, x1, y1 = self.cv.bbox(self.label)
        self.cv.coords(self.bg, x0 - 14, y0 - 10, x1 + 14, y1 + 10)

    def _done(self, value):
        self.results.append(value)
        if len(self.results) == len(self.steps):
            self.result = self.results
            self.win.destroy()
        else:
            self._prompt()

    def _press(self, e):
        if self.steps[len(self.results)][0] == "rect":
            self.start = (e.x, e.y)
            self.rect = self.cv.create_rectangle(e.x, e.y, e.x, e.y, outline=C["accent"], width=2, dash=(6, 3))
        else:
            self.cv.create_oval(e.x - 6, e.y - 6, e.x + 6, e.y + 6, outline=C["yellow"], width=2)
            self._done((e.x, e.y))

    def _drag(self, e):
        if self.rect:
            self.cv.coords(self.rect, *self.start, e.x, e.y)

    def _release(self, e):
        if self.rect:
            (x0, y0), self.rect = self.start, None
            box = (min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y))
            if box[2] - box[0] > 10 and box[3] - box[1] > 3:
                self._done(box)


def main():
    if "--selftest" in sys.argv:  # checks that OCR and data made it into the packaged .exe
        import numpy as np
        img = np.full((60, 400, 3), 255, np.uint8)
        with open(os.path.join(fm.HERE, "selftest.txt"), "w") as f:
            f.write(f"ocr_available={fc.OCR_AVAILABLE} rods={len(fm.load_rods())} "
                    f"mutations={len(fc.load_catch_data(fm.HERE, fm.BUNDLE_DIR).get('mutations', []))} "
                    f"ocr_ran={fc.ocr(img) == ''} icon={asset('icon.ico') is not None} "
                    f"fish={len(fisch_fishdex.FishDex(fm.HERE, fm.BUNDLE_DIR).names)} "
                    f"hop_events={sum(len(v) for v in fisch_hop.EVENTS.values())} "
                    f"hop_match={fisch_hop.match_title('Aurora Borealis', ['Aurora Borealis'])}")
        return
    root = ctk.CTk()
    app = App(root)
    if "--show-fish" in sys.argv:                 # opens the finder on a fish (used for screenshots)
        name = sys.argv[sys.argv.index("--show-fish") + 1]
        root.after(300, lambda: app._show_fish(name))
    root.mainloop()


if __name__ == "__main__":
    main()
