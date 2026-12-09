#!/usr/bin/env python3
"""
EQ Layout Sync - desktop app.

One window to keep an EverQuest UI layout feeling the same on every monitor:
save the layout from your main screen as the Primary setup, add a setup for
each other place you play (laptop, TV, 1440p monitor...), preview how the
layout lands there, apply it before launching, and carry setups between
machines as single .eqlayout files.

Run with no arguments for the window. Any arguments are passed to the command
line tool in eqlayout.py, so one exe serves both (Sunshine prep commands use that).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
import webbrowser
from pathlib import Path

import eqlayout as core

# ---------------------------------------------------------------------------
# CLI passthrough (same exe, arguments given)
# ---------------------------------------------------------------------------
if len(sys.argv) > 1:
    if sys.stdout is None or sys.stderr is None:  # windowed exe: no console
        log = open(core.DATA_DIR / "eqlayout-cli.log", "a", encoding="utf-8")
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    sys.exit(core.main(sys.argv[1:]))

import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox, simpledialog, ttk  # noqa: E402

if core.IS_WINDOWS:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

PAD = {"padx": 6, "pady": 4}
COL_HUD = "#7fb3e6"
COL_HUD_LINE = "#2c5d8f"
COL_POPUP = "#9a9a9a"
COL_SKIN = "#b9d7a8"
COL_NUDGED = "#e08a00"
COL_CLAMPED = "#d12f2f"
COL_SCREEN = "#1d1f24"


def guard(fn):
    """Show errors as dialogs instead of dying."""
    def wrapper(self, *a, **k):
        try:
            return fn(self, *a, **k)
        except core.LayoutError as e:
            messagebox.showerror(core.APP_NAME, str(e), parent=self)
        except Exception as e:  # pragma: no cover
            messagebox.showerror(core.APP_NAME, f"Unexpected error:\n{e}\n\n{traceback.format_exc()[-1500:]}", parent=self)
    return wrapper


class Tooltip:
    def __init__(self, widget):
        self.widget = widget
        self.tip = None

    def show(self, text, x, y):
        self.hide()
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x + 14}+{y + 10}")
        tk.Label(tw, text=text, justify="left", background="#ffffe0", relief="solid",
                 borderwidth=1, font=("Segoe UI", 9)).pack(ipadx=4, ipady=2)

    def hide(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{core.APP_NAME} {core.VERSION}")
        self.minsize(1120, 720)
        try:
            self.tk.call("tk", "scaling", 1.25)
        except Exception:
            pass
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", font=("Segoe UI", 10, "bold"), padding=8)
        style.configure("Hint.TLabel", foreground="#555555")
        style.configure("Warn.TLabel", foreground="#b00020")
        style.configure("Head.TLabel", font=("Segoe UI", 11, "bold"))

        self.cfg = core.get_config()
        self.selected: str | None = None
        self.preview_result: dict | None = None
        self.preview_items: dict[int, dict] = {}

        self._build_menu()
        self._build_body()
        self.refresh_all()
        self.after(200, self._first_run_hint)

    # ------------------------------------------------------------------ UI --
    def _build_menu(self):
        m = tk.Menu(self)
        f = tk.Menu(m, tearoff=0)
        f.add_command(label="Import setup from .eqlayout file...", command=self.import_setup)
        f.add_command(label="Export selected setup...", command=self.export_setup)
        f.add_separator()
        f.add_command(label="Open data folder", command=lambda: self._open_path(core.DATA_DIR))
        f.add_command(label="Open EverQuest folder", command=lambda: self._open_path(Path(self.cfg.get("eq_dir") or ".")))
        f.add_separator()
        f.add_command(label="Exit", command=self.destroy)
        m.add_cascade(label="File", menu=f)

        t = tk.Menu(m, tearoff=0)
        t.add_command(label="Sunshine / Moonlight integration...", command=self.sunshine_dialog)
        t.add_command(label="Restore a backup...", command=self.restore_dialog)
        t.add_separator()
        self.nudge_var = tk.BooleanVar(value=bool(self.cfg.get("nudge", True)))
        t.add_checkbutton(label="Push apart windows that a rescale makes overlap (nudge)",
                          variable=self.nudge_var, command=self.toggle_nudge)
        m.add_cascade(label="Tools", menu=t)

        h = tk.Menu(m, tearoff=0)
        h.add_command(label="How it works", command=self.help_dialog)
        h.add_command(label="About", command=lambda: messagebox.showinfo(
            "About", f"{core.APP_NAME} {core.VERSION}\n\nKeeps an EverQuest UI layout feeling the same on every "
                     f"monitor.\n\nData folder:\n{core.DATA_DIR}", parent=self))
        m.add_cascade(label="Help", menu=h)
        self.config(menu=m)

    def _build_body(self):
        # --- top: game folder + status
        top = ttk.Frame(self, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        ttk.Label(top, text="EverQuest folder:").grid(row=0, column=0, sticky="w")
        self.eqdir_var = tk.StringVar(value=self.cfg.get("eq_dir", ""))
        e = ttk.Entry(top, textvariable=self.eqdir_var, width=80)
        e.grid(row=0, column=1, sticky="we", padx=6)
        e.bind("<Return>", lambda _e: self.set_eq_dir(self.eqdir_var.get()))
        ttk.Button(top, text="Browse...", command=self.browse_eq_dir).grid(row=0, column=2)
        ttk.Button(top, text="Auto-detect", command=self.autodetect_eq_dir).grid(row=0, column=3, padx=(6, 0))
        top.columnconfigure(1, weight=1)
        self.status_var = tk.StringVar()
        ttk.Label(top, textvariable=self.status_var, style="Hint.TLabel").grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=10, pady=8)

        # --- left: setups list + quick actions
        left = ttk.Frame(body)
        body.add(left, weight=0)
        ttk.Label(left, text="Your setups", style="Head.TLabel").pack(anchor="w")
        ttk.Label(left, text="One per place you play. The primary is the layout everything else is scaled from.",
                  style="Hint.TLabel", wraplength=330).pack(anchor="w", pady=(0, 4))
        cols = ("res", "layout")
        self.tree = ttk.Treeview(left, columns=cols, show="tree headings", height=10, selectmode="browse")
        self.tree.heading("#0", text="Setup")
        self.tree.heading("res", text="Resolution")
        self.tree.heading("layout", text="Own layout")
        self.tree.column("#0", width=170, anchor="w")
        self.tree.column("res", width=90, anchor="center")
        self.tree.column("layout", width=80, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.on_select())
        bb = ttk.Frame(left)
        bb.pack(fill="x", pady=4)
        ttk.Button(bb, text="+ Add setup", command=self.add_setup).grid(row=0, column=0, sticky="we", padx=2, pady=2)
        ttk.Button(bb, text="Make primary", command=self.make_primary).grid(row=0, column=1, sticky="we", padx=2, pady=2)
        ttk.Button(bb, text="Rename", command=self.rename_setup).grid(row=1, column=0, sticky="we", padx=2, pady=2)
        ttk.Button(bb, text="Remove", command=self.remove_setup).grid(row=1, column=1, sticky="we", padx=2, pady=2)
        ttk.Button(bb, text="Export...", command=self.export_setup).grid(row=2, column=0, sticky="we", padx=2, pady=2)
        ttk.Button(bb, text="Import...", command=self.import_setup).grid(row=2, column=1, sticky="we", padx=2, pady=2)
        bb.columnconfigure(0, weight=1)
        bb.columnconfigure(1, weight=1)

        qa = ttk.LabelFrame(left, text="Quick actions for this screen", padding=8)
        qa.pack(fill="x", pady=(10, 0))
        self.quick_var = tk.StringVar()
        ttk.Label(qa, textvariable=self.quick_var, style="Hint.TLabel", wraplength=320).pack(anchor="w", pady=(0, 6))
        ttk.Button(qa, text="Apply layout for this screen", style="Big.TButton",
                   command=lambda: self.apply_target(core.primary_screen(), launch=False)).pack(fill="x", pady=2)
        ttk.Button(qa, text="Apply and launch EverQuest", style="Big.TButton",
                   command=lambda: self.apply_target(core.primary_screen(), launch=True)).pack(fill="x", pady=2)
        ttk.Button(qa, text="I just finished playing: save what I changed",
                   command=self.learn).pack(fill="x", pady=(8, 2))

        # --- right: details + preview
        right = ttk.Frame(body)
        body.add(right, weight=1)

        det = ttk.LabelFrame(right, text="Selected setup", padding=8)
        det.pack(fill="x")
        r = 0
        ttk.Label(det, text="Name").grid(row=r, column=0, sticky="w", **PAD)
        self.name_var = tk.StringVar()
        ttk.Label(det, textvariable=self.name_var, font=("Segoe UI", 10, "bold")).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Label(det, text="Resolution").grid(row=r, column=2, sticky="e", **PAD)
        self.res_var = tk.StringVar()
        self.res_box = ttk.Combobox(det, textvariable=self.res_var, values=core.COMMON_RESOLUTIONS, width=12)
        self.res_box.grid(row=r, column=3, sticky="w", **PAD)
        ttk.Button(det, text="Use this screen", command=lambda: self.res_var.set(core.res_str(core.primary_screen()))).grid(row=r, column=4, sticky="w", **PAD)
        r += 1
        ttk.Label(det, text="Scale mode").grid(row=r, column=0, sticky="w", **PAD)
        self.mode_var = tk.StringVar()
        mb = ttk.Combobox(det, textvariable=self.mode_var, values=("default",) + core.MODES, state="readonly", width=10)
        mb.grid(row=r, column=1, sticky="w", **PAD)
        mb.bind("<<ComboboxSelected>>", lambda _e: self._mode_hint())
        self.mode_hint = ttk.Label(det, text="", style="Hint.TLabel", wraplength=520)
        self.mode_hint.grid(row=r, column=2, columnspan=3, sticky="w", **PAD)
        r += 1
        ttk.Label(det, text="Size").grid(row=r, column=0, sticky="w", **PAD)
        self.bias_var = tk.DoubleVar(value=1.0)
        sc = ttk.Scale(det, from_=0.6, to=1.6, variable=self.bias_var, command=lambda _v: self._bias_label())
        sc.grid(row=r, column=1, columnspan=2, sticky="we", **PAD)
        self.bias_lbl = ttk.Label(det, text="100%")
        self.bias_lbl.grid(row=r, column=3, sticky="w", **PAD)
        ttk.Label(det, text="Bigger on small laptop screens, smaller on huge ones.", style="Hint.TLabel").grid(row=r, column=4, sticky="w", **PAD)
        r += 1
        ttk.Label(det, text="Chat font size").grid(row=r, column=0, sticky="w", **PAD)
        self.font_var = tk.StringVar()
        ttk.Spinbox(det, from_=0, to=10, textvariable=self.font_var, width=5).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Label(det, text="blank = leave as is (the game's ChatFontSize, usually 1-6)", style="Hint.TLabel").grid(row=r, column=2, columnspan=3, sticky="w", **PAD)
        r += 1
        ttk.Label(det, text="Note").grid(row=r, column=0, sticky="w", **PAD)
        self.note_var = tk.StringVar()
        ttk.Entry(det, textvariable=self.note_var, width=60).grid(row=r, column=1, columnspan=4, sticky="we", **PAD)
        r += 1
        self.layout_var = tk.StringVar()
        ttk.Label(det, textvariable=self.layout_var, wraplength=700).grid(row=r, column=0, columnspan=5, sticky="w", **PAD)
        r += 1
        ab = ttk.Frame(det)
        ab.grid(row=r, column=0, columnspan=5, sticky="we", pady=(6, 0))
        ttk.Button(ab, text="Save settings", command=self.save_prefs).pack(side="left", padx=2)
        ttk.Button(ab, text="Preview", command=self.preview_selected).pack(side="left", padx=2)
        ttk.Separator(ab, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(ab, text="Save the game's current layout into this setup", command=self.snapshot_selected).pack(side="left", padx=2)
        ttk.Button(ab, text="Apply this setup to the game", command=self.apply_selected).pack(side="left", padx=2)
        ttk.Button(ab, text="Apply and launch", command=lambda: self.apply_selected(launch=True)).pack(side="left", padx=2)
        det.columnconfigure(4, weight=1)

        pv = ttk.LabelFrame(right, text="Preview", padding=8)
        pv.pack(fill="both", expand=True, pady=(8, 0))
        self.preview_title = tk.StringVar(value="Select a setup and click Preview.")
        ttk.Label(pv, textvariable=self.preview_title).pack(anchor="w")
        self.canvas = tk.Canvas(pv, background="#e9e9e9", highlightthickness=0, height=330)
        self.canvas.pack(fill="both", expand=True, pady=4)
        self.canvas.bind("<Configure>", lambda _e: self.draw_preview())
        self.canvas.bind("<Motion>", self._canvas_hover)
        self.canvas.bind("<Leave>", lambda _e: self.tooltip.hide())
        self.tooltip = Tooltip(self.canvas)
        leg = ttk.Frame(pv)
        leg.pack(fill="x")
        for color, text in ((COL_HUD, "HUD window"), (COL_SKIN, "skin-default size (left alone)"),
                            (COL_POPUP, "popup (bags, dialogs)"), (COL_NUDGED, "nudged apart"), (COL_CLAMPED, "pulled on screen")):
            sw = tk.Canvas(leg, width=14, height=14, highlightthickness=0)
            sw.create_rectangle(1, 1, 13, 13, fill=color, outline=color)
            sw.pack(side="left", padx=(8, 2))
            ttk.Label(leg, text=text, style="Hint.TLabel").pack(side="left")
        self.summary_var = tk.StringVar()
        ttk.Label(pv, textvariable=self.summary_var, wraplength=760, style="Hint.TLabel").pack(anchor="w", pady=(4, 0))

    # ------------------------------------------------------------- helpers --
    def _open_path(self, p: Path):
        try:
            if core.IS_WINDOWS:
                os.startfile(str(p))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as e:
            messagebox.showerror(core.APP_NAME, str(e), parent=self)

    def _mode_hint(self):
        m = self.mode_var.get()
        if m == "default":
            m = self.cfg.get("mode", "height")
            self.mode_hint.config(text=f"default = {m}: {core.MODE_HELP[m]}")
        else:
            self.mode_hint.config(text=core.MODE_HELP.get(m, ""))

    def _bias_label(self):
        self.bias_lbl.config(text=f"{round(self.bias_var.get() * 100)}%")

    def _first_run_hint(self):
        if not self.cfg.get("eq_dir"):
            messagebox.showinfo(core.APP_NAME,
                                "EverQuest wasn't found in the usual places.\n\nClick Browse and pick the folder "
                                "that contains eqgame.exe and eqclient.ini.", parent=self)
        elif not self.cfg.get("master"):
            if messagebox.askyesno(core.APP_NAME,
                                   "No primary setup yet.\n\nAre you at your main screen with the game closed and the "
                                   "layout the way you like it?\n\nYes = save the game's current layout as the "
                                   "primary setup now.\nNo = I'll do it later from '+ Add setup'.", parent=self):
                self.create_primary()

    def _status(self):
        bits = []
        try:
            scr = core.primary_screen()
            bits.append(f"This screen: {core.res_str(scr)}")
        except core.LayoutError:
            scr = None
        try:
            folder = core.eq_dir(self.cfg)
            eqres = core.eq_resolution(folder)
            bits.append(f"game set to {core.res_str(eqres)}" + ("" if scr == eqres else "  (differs)"))
            chars = [core.character_of(p.name) for p in core.ui_ini_files(folder)]
            bits.append(f"characters: {', '.join(chars) if chars else 'none yet'}")
        except core.LayoutError:
            bits.append("game folder not set")
        bits.append("EverQuest is RUNNING (quit it before applying)" if core.eq_running() else "game not running")
        self.status_var.set("   |   ".join(bits))
        if scr:
            learned = core.find_learned(scr)
            setup = core.find_setup(scr)
            if learned:
                self.quick_var.set(f"At {core.res_str(scr)} the saved layout of '{learned}' will be used.")
            elif setup:
                self.quick_var.set(f"At {core.res_str(scr)} setup '{setup}' has no layout of its own yet; the primary "
                                   f"will be rescaled with its settings.")
            elif self.cfg.get("master"):
                self.quick_var.set(f"No setup for {core.res_str(scr)} yet; the primary '{self.cfg['master']}' will be rescaled. "
                                   f"Add a setup to give this screen its own settings.")
            else:
                self.quick_var.set("No primary setup yet. Save your current layout as the primary first.")

    # ------------------------------------------------------------- refresh --
    def refresh_all(self, keep: str | None = None):
        self.cfg = core.get_config()
        self.eqdir_var.set(self.cfg.get("eq_dir", ""))
        self.tree.delete(*self.tree.get_children())
        master = self.cfg.get("master")
        for name, meta in core.all_profiles():
            label = ("\u2605 " if name == master else "   ") + name
            own = "yes" if core.has_layout(meta) else "no"
            self.tree.insert("", "end", iid=name, text=label, values=(meta.get("resolution", "?"), own))
        want = keep or self.selected or master
        if want and self.tree.exists(want):
            self.tree.selection_set(want)
            self.tree.see(want)
            self.selected = want
        else:
            self.selected = None
        self.on_select()
        self._status()

    def on_select(self):
        sel = self.tree.selection()
        self.selected = sel[0] if sel else None
        meta = core.read_meta(self.selected) if self.selected else None
        if not meta:
            self.name_var.set("(none selected)")
            self.res_var.set("")
            self.mode_var.set("default")
            self.bias_var.set(1.0)
            self.font_var.set("")
            self.note_var.set("")
            self.layout_var.set("")
            self._mode_hint()
            self._bias_label()
            return
        prefs = meta.get("prefs", {})
        is_master = self.selected == self.cfg.get("master")
        self.name_var.set(self.selected + ("   (primary)" if is_master else ""))
        self.res_var.set(meta.get("resolution", ""))
        self.mode_var.set(prefs.get("mode") or "default")
        self.bias_var.set(float(prefs.get("bias", 1.0)))
        self.font_var.set("" if prefs.get("font") is None else str(prefs["font"]))
        self.note_var.set(meta.get("note", ""))
        if core.has_layout(meta):
            chars = ", ".join(core.character_of(f) for f in meta["files"])
            self.layout_var.set(f"Own layout saved {meta.get('created', '')[:16].replace('T', ' ')} "
                                f"(skin: {meta.get('uiskin')}; {chars}). Applying this setup uses it as is.")
        else:
            self.layout_var.set(f"No layout of its own yet. Applying this setup rescales the primary "
                                f"'{self.cfg.get('master')}' with the settings above. After you play at "
                                f"{meta.get('resolution')} and tweak things, use 'save what I changed' and it keeps them.")
        self._mode_hint()
        self._bias_label()

    # ------------------------------------------------------------- actions --
    @guard
    def set_eq_dir(self, path: str):
        p = Path(path)
        if not (p / "eqclient.ini").exists():
            raise core.LayoutError(f"{p} has no eqclient.ini. Pick the folder that holds eqgame.exe.")
        self.cfg["eq_dir"] = str(p)
        core.save_config(self.cfg)
        self.refresh_all()

    @guard
    def browse_eq_dir(self):
        d = filedialog.askdirectory(parent=self, title="Pick your EverQuest folder (holds eqgame.exe)",
                                    initialdir=self.cfg.get("eq_dir") or "C:/")
        if d:
            self.set_eq_dir(d)

    @guard
    def autodetect_eq_dir(self):
        found = core.detect_eq_dir()
        if not found:
            raise core.LayoutError("EverQuest not found in the usual places. Use Browse.")
        self.set_eq_dir(str(found))

    @guard
    def create_primary(self):
        folder = core.eq_dir(self.cfg)
        if core.eq_running():
            raise core.LayoutError("EverQuest is running. The game only writes its layout when you camp or quit. Quit first.")
        res = core.eq_resolution(folder)
        name = simpledialog.askstring(core.APP_NAME, f"Name for your primary setup (layout at {core.res_str(res)}):",
                                      initialvalue="Primary", parent=self)
        if not name:
            return
        core.do_snapshot(name, folder, res, make_master=True, note="main screen")
        self.refresh_all(keep=name)
        self.preview_selected()

    @guard
    def add_setup(self):
        dlg = AddSetupDialog(self, self.cfg)
        self.wait_window(dlg)
        if dlg.result:
            self.refresh_all(keep=dlg.result)
            self.preview_selected()

    @guard
    def make_primary(self):
        if not self.selected:
            return
        meta = core.read_meta(self.selected)
        if not core.has_layout(meta):
            raise core.LayoutError("The primary needs a saved layout. Save the game's current layout into it first.")
        self.cfg["master"] = self.selected
        core.save_config(self.cfg)
        self.refresh_all()

    @guard
    def rename_setup(self):
        if not self.selected:
            return
        new = simpledialog.askstring(core.APP_NAME, "New name:", initialvalue=self.selected, parent=self)
        if new and new != self.selected:
            core.rename_setup(self.selected, new)
            self.refresh_all(keep=new)

    @guard
    def remove_setup(self):
        if not self.selected:
            return
        if messagebox.askyesno(core.APP_NAME, f"Remove setup '{self.selected}' and its saved layout?\n\n"
                                               "The game's own files are not touched.", parent=self):
            core.delete_setup(self.selected)
            self.selected = None
            self.refresh_all()

    @guard
    def save_prefs(self):
        if not self.selected:
            return
        meta = core.read_meta(self.selected)
        res = core.parse_res(self.res_var.get())
        other = core.find_setup(res)
        if other and other != self.selected:
            raise core.LayoutError(f"Setup '{other}' already covers {core.res_str(res)}. One setup per resolution.")
        if core.has_layout(meta) and meta.get("resolution") != core.res_str(res):
            if not messagebox.askyesno(core.APP_NAME,
                                       f"This setup's saved layout was made at {meta['resolution']}. Changing the "
                                       f"resolution label to {core.res_str(res)} without re-saving will mis-scale it.\n\n"
                                       "Change it anyway?", parent=self):
                return
        meta["resolution"] = core.res_str(res)
        prefs = {}
        if self.mode_var.get() != "default":
            prefs["mode"] = self.mode_var.get()
        b = round(float(self.bias_var.get()), 2)
        if abs(b - 1.0) > 0.005:
            prefs["bias"] = b
        f = self.font_var.get().strip()
        if f:
            prefs["font"] = int(f)
        meta["prefs"] = prefs
        meta["note"] = self.note_var.get()
        core.write_meta(self.selected, meta)
        self.refresh_all(keep=self.selected)
        self.preview_selected()

    @guard
    def snapshot_selected(self):
        if not self.selected:
            return
        folder = core.eq_dir(self.cfg)
        if core.eq_running():
            raise core.LayoutError("EverQuest is running. Quit it first; the layout is written when you camp or quit.")
        meta = core.read_meta(self.selected)
        gameres = core.eq_resolution(folder)
        if meta.get("resolution") != core.res_str(gameres):
            if not messagebox.askyesno(core.APP_NAME,
                                       f"The game's current layout is at {core.res_str(gameres)} but this setup is for "
                                       f"{meta['resolution']}.\n\nSave it anyway and relabel the setup as {core.res_str(gameres)}?",
                                       parent=self):
                return
        if core.has_layout(meta) and not messagebox.askyesno(
                core.APP_NAME, f"'{self.selected}' already has a saved layout. Replace it with the game's current one?", parent=self):
            return
        core.do_snapshot(self.selected, folder, gameres, make_master=False)
        self.refresh_all(keep=self.selected)
        self.preview_selected()
        messagebox.showinfo(core.APP_NAME, f"Saved the game's current layout into '{self.selected}'.", parent=self)

    @guard
    def apply_selected(self, launch: bool = False):
        if not self.selected:
            return
        meta = core.read_meta(self.selected)
        self.apply_target(core.parse_res(meta["resolution"]), launch=launch)

    @guard
    def apply_target(self, target, launch: bool = False):
        if core.eq_running():
            raise core.LayoutError("EverQuest is running. Quit it first, otherwise it overwrites the layout when you camp.")
        self.cfg = core.get_config()
        res = core.apply_layout(self.cfg, target, dry_run=True)
        how = {"learned": f"the saved layout of '{res['source']}'",
               "scaled": f"a rescale of '{res['source']}'",
               "copied": f"a copy of '{res['source']}'"}[res["how"]]
        s = res["summary"]
        warn = ""
        if s["new_overlaps"]:
            warn = f"\n\n{len(s['new_overlaps'])} window pair(s) will overlap that didn't before; drag them once in game, then use 'save what I changed'."
        if not messagebox.askyesno(core.APP_NAME,
                                   f"Write the layout for {core.res_str(target)} into the game folder?\n\n"
                                   f"Source: {how}.\nThe game's resolution setting is changed to match.\n"
                                   f"Current game files are backed up first.{warn}", parent=self):
            return
        res = core.apply_layout(self.cfg, target)
        self.show_result(res)
        self._status()
        if launch:
            core.start_game(core.eq_dir(self.cfg))
        else:
            messagebox.showinfo(core.APP_NAME, f"Done. Layout for {core.res_str(target)} is in place.\n\n"
                                               f"Backup: {res['backup']}", parent=self)

    @guard
    def learn(self):
        self.cfg = core.get_config()
        name = core.learn_layout(self.cfg)
        if name is None:
            raise core.LayoutError("EverQuest is still running. Camp or quit first; the game writes the layout then.")
        self.refresh_all(keep=name)
        self.preview_selected()
        messagebox.showinfo(core.APP_NAME, f"Saved the game's current layout into setup '{name}'. "
                                           f"Next time at that resolution it is used exactly as it is now.", parent=self)

    @guard
    def export_setup(self):
        if not self.selected:
            raise core.LayoutError("Select a setup first.")
        f = filedialog.asksaveasfilename(parent=self, title="Export setup", defaultextension=".eqlayout",
                                         initialfile=f"{self.selected}.eqlayout",
                                         filetypes=[("EQ Layout Sync setup", "*.eqlayout")])
        if f:
            out = core.export_setup(self.selected, Path(f))
            messagebox.showinfo(core.APP_NAME, f"Exported to {out}\n\nCopy it to the other machine and use Import there.", parent=self)

    @guard
    def import_setup(self):
        f = filedialog.askopenfilename(parent=self, title="Import setup", filetypes=[("EQ Layout Sync setup", "*.eqlayout"), ("All files", "*.*")])
        if not f:
            return
        try:
            meta = core.import_setup(Path(f))
        except core.LayoutError as e:
            if "already exists" in str(e):
                if messagebox.askyesno(core.APP_NAME, f"{e}\n\nReplace it?", parent=self):
                    meta = core.import_setup(Path(f), replace=True)
                else:
                    new = simpledialog.askstring(core.APP_NAME, "Import under which name?", parent=self)
                    if not new:
                        return
                    meta = core.import_setup(Path(f), new_name=new)
            else:
                raise
        if not self.cfg.get("master") and core.has_layout(meta):
            self.cfg["master"] = meta["name"]
            core.save_config(self.cfg)
        self.refresh_all(keep=meta["name"])
        self.preview_selected()

    @guard
    def toggle_nudge(self):
        self.cfg["nudge"] = bool(self.nudge_var.get())
        core.save_config(self.cfg)
        self.preview_selected()

    # ------------------------------------------------------------- preview --
    @guard
    def preview_selected(self):
        if not self.selected:
            return
        meta = core.read_meta(self.selected)
        target = core.parse_res(meta["resolution"])
        self.cfg = core.get_config()
        res = core.build_layout(self.cfg, target)
        res["summary"] = core.summarize(res["report"], target)
        self.show_result(res)

    def show_result(self, res: dict):
        self.preview_result = res
        how = {"learned": "saved layout of", "scaled": "rescaled from", "copied": "copied from"}[res["how"]]
        extra = f" (mode {res['prefs']['mode']}, size {round(res['prefs']['bias'] * 100)}%)" if res["how"] == "scaled" else ""
        self.preview_title.set(f"{core.res_str(res['target'])}: {how} '{res['source']}'{extra}")
        s = res["summary"]
        parts = []
        if res["how"] == "scaled":
            if s["reanchored"]:
                parts.append(f"{len(s['reanchored'])} window(s) pinned to the edge they live at")
            if s["clamped"]:
                parts.append(f"pulled on screen: {', '.join(s['clamped'][:6])}" + (" ..." if len(s['clamped']) > 6 else ""))
            if s["nudged"]:
                parts.append(f"nudged apart: {', '.join(s['nudged'][:6])}" + (" ..." if len(s['nudged']) > 6 else ""))
            if s["baseline_overlaps"]:
                parts.append(f"{s['baseline_overlaps']} overlap(s) you already had are kept")
            if s["new_overlaps"]:
                o = s["new_overlaps"]
                parts.append(f"NEW overlaps left: " + "; ".join(f"{a} / {b}" for a, b, _ in o[:4]) + (" ..." if len(o) > 4 else ""))
            else:
                parts.append("no new overlaps")
        else:
            parts.append("used exactly as saved")
        self.summary_var.set("  |  ".join(parts))
        self.draw_preview()

    def draw_preview(self):
        c = self.canvas
        c.delete("all")
        self.preview_items = {}
        res = self.preview_result
        if not res:
            return
        W, H = res["target"]
        cw, ch = max(c.winfo_width(), 50), max(c.winfo_height(), 50)
        k = min((cw - 16) / W, (ch - 16) / H)
        ox, oy = (cw - W * k) / 2, (ch - H * k) / 2
        c.create_rectangle(ox, oy, ox + W * k, oy + H * k, fill=COL_SCREEN, outline="#000")
        # popups first (underneath), then HUD
        ordered = sorted(res["report"], key=lambda e: (not e["popup"], e["hud"]))
        for e in ordered:
            if not e["shown"]:
                continue
            x0, y0, x1, y1 = e["rect"]
            X0, Y0, X1, Y1 = ox + x0 * k, oy + y0 * k, ox + x1 * k, oy + y1 * k
            if e["popup"]:
                fill, outline, dash, width = "", COL_POPUP, (3, 3), 1
            elif not e["size_known"]:
                fill, outline, dash, width = COL_SKIN, "#5e7f4e", (2, 2), 1
            else:
                fill, outline, dash, width = COL_HUD, COL_HUD_LINE, None, 1
            if e["clamped"]:
                outline, width = COL_CLAMPED, 2
            elif e["nudged"]:
                outline, width = COL_NUDGED, 2
            kw = {"fill": fill, "outline": outline, "width": width}
            if dash:
                kw["dash"] = dash
            item = c.create_rectangle(X0, Y0, X1, Y1, **kw)
            self.preview_items[item] = e
            if (X1 - X0) > 48 and (Y1 - Y0) > 11 and not e["popup"]:
                label = e["window"]
                maxch = int((X1 - X0) / 6.2)
                if len(label) > maxch:
                    label = label[:max(1, maxch - 1)] + "\u2026"
                t = c.create_text(X0 + 3, Y0 + 2, text=label, anchor="nw", fill="#0b1b2b", font=("Segoe UI", 8))
                self.preview_items[t] = e
        c.create_text(ox + 4, oy + H * k - 4, text=f"{W}x{H}", anchor="sw", fill="#ddd", font=("Segoe UI", 9, "bold"))

    def _canvas_hover(self, ev):
        items = self.canvas.find_overlapping(ev.x, ev.y, ev.x, ev.y)
        e = None
        for it in reversed(items):
            if it in self.preview_items:
                e = self.preview_items[it]
                break
        if not e:
            self.tooltip.hide()
            return
        x0, y0, x1, y1 = e["rect"]
        flags = [f for f, on in (("popup", e["popup"]), ("skin-default size", not e["size_known"]),
                                 ("re-anchored", e["reanchored"]), ("pulled on screen", e["clamped"]),
                                 ("nudged", e["nudged"])) if on]
        txt = f"{e['window']}\n{x1 - x0} x {y1 - y0} px at ({x0}, {y0})\nanchor {e['anchor']}"
        if flags:
            txt += "\n" + ", ".join(flags)
        self.tooltip.show(txt, ev.x_root, ev.y_root)

    # -------------------------------------------------------------- dialogs --
    @guard
    def sunshine_dialog(self):
        SunshineDialog(self, self.cfg)

    @guard
    def restore_dialog(self):
        RestoreDialog(self, self.cfg)
        self.refresh_all()

    def help_dialog(self):
        HelpDialog(self)


class AddSetupDialog(tk.Toplevel):
    def __init__(self, parent: App, cfg: dict):
        super().__init__(parent)
        self.title("Add a setup")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.cfg = cfg
        self.result = None
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="A setup is one place you play: a name and the screen resolution there.",
                  wraplength=420).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(f, text="Name").grid(row=1, column=0, sticky="w", **PAD)
        self.name_var = tk.StringVar(value="Laptop")
        ttk.Entry(f, textvariable=self.name_var, width=28).grid(row=1, column=1, columnspan=2, sticky="we", **PAD)
        ttk.Label(f, text="Resolution").grid(row=2, column=0, sticky="w", **PAD)
        try:
            cur = core.res_str(core.primary_screen())
        except core.LayoutError:
            cur = "1920x1080"
        self.res_var = tk.StringVar(value=cur)
        ttk.Combobox(f, textvariable=self.res_var, values=core.COMMON_RESOLUTIONS, width=12).grid(row=2, column=1, sticky="w", **PAD)
        ttk.Button(f, text="Use this screen", command=lambda: self.res_var.set(cur)).grid(row=2, column=2, sticky="w", **PAD)
        self.snap_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Also save the game's current layout into it now\n(only if the game is set to this resolution and you like what's on screen)",
                        variable=self.snap_var).grid(row=3, column=0, columnspan=3, sticky="w", **PAD)
        self.master_var = tk.BooleanVar(value=not cfg.get("master"))
        ttk.Checkbutton(f, text="Make this the primary (everything else is scaled from it)",
                        variable=self.master_var).grid(row=4, column=0, columnspan=3, sticky="w", **PAD)
        b = ttk.Frame(f)
        b.grid(row=5, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(b, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(b, text="Add", command=self.ok).pack(side="right", padx=4)
        self.bind("<Return>", lambda _e: self.ok())

    @guard
    def ok(self):
        name = core.valid_name(self.name_var.get())
        res = core.parse_res(self.res_var.get())
        other = core.find_setup(res)
        if other:
            raise core.LayoutError(f"Setup '{other}' already covers {core.res_str(res)}. One setup per resolution; edit that one instead.")
        if self.snap_var.get() or self.master_var.get():
            folder = core.eq_dir(self.cfg)
            if core.eq_running():
                raise core.LayoutError("EverQuest is running; quit it first so its layout file is up to date.")
            gameres = core.eq_resolution(folder)
            if gameres != res:
                if core.find_setup(gameres):
                    raise core.LayoutError(f"The game's layout is at {core.res_str(gameres)}, which setup "
                                           f"'{core.find_setup(gameres)}' already covers. Save it there instead.")
                if not messagebox.askyesno(
                        core.APP_NAME, f"The game's layout is currently at {core.res_str(gameres)}, not {core.res_str(res)}. "
                                       f"Save it and label this setup {core.res_str(gameres)} instead?", parent=self):
                    return
                res = gameres
            core.do_snapshot(name, folder, res, make_master=self.master_var.get(), note="")
        else:
            core.create_setup(name, res)
        self.result = name
        self.destroy()


class SunshineDialog(tk.Toplevel):
    def __init__(self, parent: App, cfg: dict):
        super().__init__(parent)
        self.title("Sunshine / Moonlight integration")
        self.transient(parent)
        self.cfg = cfg
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=640, text=(
            "If you stream the game with Sunshine (or Apollo) and play through Moonlight, Sunshine knows the client's "
            "screen size and can run this tool before the game starts. The entry below applies the right layout for the "
            "client, and when the stream ends saves what you changed and puts the primary layout back.\n\n"
            "Also set Sunshine's display-device option 'Resolution change' to Automatic so the host monitor really "
            "switches to the client's size.")).pack(anchor="w", pady=(0, 8))
        self.text = tk.Text(f, height=16, width=90, font=("Consolas", 9))
        self.text.pack(fill="both", expand=True)
        try:
            self.text.insert("1.0", json.dumps(core.sunshine_app_entry(cfg), indent=2))
        except core.LayoutError as e:
            self.text.insert("1.0", f"error: {e}")
        self.text.config(state="disabled")
        b = ttk.Frame(f)
        b.pack(fill="x", pady=(8, 0))
        ttk.Button(b, text="Copy to clipboard", command=self.copy).pack(side="left")
        ttk.Button(b, text="Add to Sunshine's apps.json...", command=self.install).pack(side="left", padx=8)
        ttk.Button(b, text="Sunshine docs", command=lambda: webbrowser.open(
            "https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2app__examples.html")).pack(side="left")
        ttk.Button(b, text="Close", command=self.destroy).pack(side="right")

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end").strip())

    @guard
    def install(self):
        p = core.sunshine_apps_json_path()
        if not p or not messagebox.askyesno(core.APP_NAME, f"Found {p}\n\nAdd/replace the 'EverQuest' app in it? "
                                                           "A backup copy is kept next to it.", parent=self):
            f = filedialog.askopenfilename(parent=self, title="Pick Sunshine's apps.json", filetypes=[("apps.json", "apps.json"), ("JSON", "*.json")])
            if not f:
                return
            p = Path(f)
        msg = core.install_sunshine_entry(self.cfg, p)
        messagebox.showinfo(core.APP_NAME, msg + "\n\nIf Sunshine runs as a service you may need to restart it "
                                                 "(or save any app in its web UI) for the list to reload.", parent=self)


class RestoreDialog(tk.Toplevel):
    def __init__(self, parent: App, cfg: dict):
        super().__init__(parent)
        self.title("Restore a backup")
        self.transient(parent)
        self.grab_set()
        self.cfg = cfg
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=520, text="Every apply backs up the game's layout files and eqclient.ini first. "
                                          "Pick one to put back.").pack(anchor="w", pady=(0, 8))
        self.lb = tk.Listbox(f, height=12, width=60)
        self.lb.pack(fill="both", expand=True)
        self.backups = sorted((core.PROFILES_DIR / "_backup").glob("*"), reverse=True) if (core.PROFILES_DIR / "_backup").exists() else []
        for b in self.backups:
            files = [p.name for p in b.glob("UI_*.ini")]
            self.lb.insert("end", f"{b.name[:4]}-{b.name[4:6]}-{b.name[6:8]} {b.name[9:11]}:{b.name[11:13]}:{b.name[13:15]}   {len(files)} layout file(s)")
        bb = ttk.Frame(f)
        bb.pack(fill="x", pady=(8, 0))
        ttk.Button(bb, text="Restore selected", command=self.restore).pack(side="left")
        ttk.Button(bb, text="Close", command=self.destroy).pack(side="right")

    @guard
    def restore(self):
        sel = self.lb.curselection()
        if not sel:
            return
        b = self.backups[sel[0]]
        folder = core.eq_dir(self.cfg)
        if core.eq_running():
            raise core.LayoutError("Quit EverQuest first.")
        if not messagebox.askyesno(core.APP_NAME, f"Put the files from {b.name} back into the game folder?\n"
                                                  "(The current files are backed up first.)", parent=self):
            return
        core.backup_current(folder)
        import shutil
        for p in b.glob("*.ini"):
            shutil.copy2(p, folder / p.name)
        messagebox.showinfo(core.APP_NAME, "Restored.", parent=self)
        self.destroy()


class HelpDialog(tk.Toplevel):
    TEXT = """HOW IT WORKS

EverQuest keeps each character's window layout in UI_<character>_<server>.ini
in the game folder. Window positions are stored relative to screen edges as
percents, so they already follow the screen. Window SIZES are plain pixels,
so on a smaller screen every window is too big for its slot and they pile up.
The game also saves the layout when you camp, so whichever screen you quit on
becomes the layout for the next one.

This tool keeps SETUPS. The primary is the layout from your main screen.
Every other setup is a place you play: a name plus a resolution, with its own
scale settings. When you apply a setup:

  * if it has a layout of its own (you played there and clicked 'save what I
    changed'), that layout is used exactly as saved;
  * otherwise the primary is rescaled to that resolution: sizes follow the
    screen height, positions keep their relative place, windows that live at
    an edge stay pinned to it, anything pushed off screen is pulled back, and
    overlaps the rescale would create are nudged apart.

The game's resolution setting is changed to match, and the files that were
there are backed up (Tools > Restore a backup).

DAILY USE
  At another place:  Quick actions > Apply and launch EverQuest.
  After playing:     I just finished playing: save what I changed.
  Moving machines:   Export the setup to a .eqlayout file, Import it there.

SUNSHINE / MOONLIGHT
  Tools > Sunshine integration adds an app entry that does all of this
  automatically using the client's screen size.

RULES
  Quit the game before saving or applying: it only writes its layout file on
  camp/quit and would overwrite what this tool writes.
  One setup per resolution.
  The primary must have a saved layout.
"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("How it works")
        self.transient(parent)
        t = tk.Text(self, width=80, height=38, wrap="word", font=("Consolas", 9), padx=10, pady=10)
        t.pack(fill="both", expand=True)
        t.insert("1.0", self.TEXT)
        t.config(state="disabled")
        ttk.Button(self, text="Close", command=self.destroy).pack(pady=6)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
