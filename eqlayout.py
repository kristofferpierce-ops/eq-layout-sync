#!/usr/bin/env python3
"""
eqlayout - keep your EverQuest UI layout feeling the same on every monitor.

EverQuest saves each character's window layout in UI_<char>_<server>.ini.
Positions are stored as an anchor (XRef/YRef = left|center|right / top|center|bottom)
plus a percent offset of the screen size, so they already move with resolution.
Window SIZES are raw pixels, so on a smaller screen everything is oversized and
windows pile on top of each other.

This module is both the library used by the desktop app (eqlayout_gui.py) and a
command line tool:

  snapshot  - save the current layout (all characters) as a named setup
  apply     - write a layout for a target resolution (a setup's own saved layout
              if it has one, otherwise a rescale of the primary setup)
  learn     - after playing, save the layout for the resolution you played at
  report    - show where every window will land at a resolution, flag problems
  launch    - apply for this screen, then start the game
  export / import  - move a setup between machines as one .eqlayout file
  list / status / set / sunshine-snippet

Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APP_NAME = "EQ Layout Sync"
VERSION = "1.0.0"
IS_WINDOWS = platform.system() == "Windows"


class LayoutError(Exception):
    """A user-facing error. The CLI prints it, the GUI shows a dialog."""


# ----------------------------------------------------------------------------
# where our own files live
# ----------------------------------------------------------------------------
def _program_dir() -> Path:
    if getattr(sys, "frozen", False):          # PyInstaller one-file exe
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write-test"
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


def data_dir() -> Path:
    """Next to the program when that is writable (portable use), otherwise the
    user's application-data folder."""
    override = os.environ.get("EQLAYOUT_HOME")
    if override:
        d = Path(override)
        d.mkdir(parents=True, exist_ok=True)
        return d
    here = _program_dir()
    if _writable(here):
        return here
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "EQLayoutSync"
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA_DIR = data_dir()
PROFILES_DIR = DATA_DIR / "profiles"
CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "state.json"

# Places EverQuest is commonly installed. The first one that holds eqclient.ini wins.
EQ_DIR_CANDIDATES = [
    r"C:\Users\Public\Daybreak Game Company\Installed Games\EverQuest",
    r"C:\Users\Public\Daybreak Game Company\Installed Games\EverQuest Legends",
    r"C:\Program Files (x86)\Steam\steamapps\common\EverQuest",
    r"C:\Program Files\Steam\steamapps\common\EverQuest",
    r"C:\Users\Public\Sony Online Entertainment\Installed Games\EverQuest",
    r"C:\Program Files (x86)\Sony\EverQuest",
    r"C:\Program Files\Sony\EverQuest",
    r"C:\EverQuest", r"D:\EverQuest", r"C:\Games\EverQuest", r"D:\Games\EverQuest",
    r"D:\Steam\steamapps\common\EverQuest", r"E:\Steam\steamapps\common\EverQuest",
    r"D:\SteamLibrary\steamapps\common\EverQuest", r"E:\SteamLibrary\steamapps\common\EverQuest",
    "~/.steam/steam/steamapps/common/EverQuest",
    "~/.local/share/Steam/steamapps/common/EverQuest",
    "~/Games/everquest/drive_c/users/Public/Daybreak Game Company/Installed Games/EverQuest",
]

# eqclient.ini keys that belong to a layout profile (display + text size)
EQCLIENT_KEYS = {
    "VideoMode": ["Width", "Height", "WindowedWidth", "WindowedHeight", "Fullscreen"],
    "Defaults": ["ChatFontSize", "UIScale", "CursorScale", "WindowedModeXOffset",
                 "WindowedModeYOffset", "Maximized"],
}

# Rough default sizes for windows that have no Width/Height in the ini
# (they use the skin's default). Only used for anchor heuristics, clamping
# and overlap reporting, never written to the file.
NOMINAL_SIZES = {
    "PlayerWindow": (210, 110), "TargetWindow": (210, 90), "GroupWindow": (210, 330),
    "BuffWindow": (190, 420), "ShortDurationBuffWindow": (190, 200),
    "CastingWindow": (210, 50), "CastSpellWnd": (160, 330), "PetInfoWindow": (210, 300),
    "TargetOfTargetWindow": (210, 60), "ExtendedTargetWnd": (210, 260),
    "MapViewWnd": (420, 420), "RaidWindow": (420, 420), "AAWindow": (560, 420),
    "InventoryWindow": (400, 460), "HotButtonWnd": (530, 60), "StanceWnd": (210, 60),
    "EQMainWnd": (220, 160), "ActionsWindow": (260, 160), "ChatManager": (300, 200),
}
UNKNOWN_SIZE = (220, 160)

# Windows that pop up on demand rather than living on the HUD. They are
# rescaled like everything else, but they are never nudged and never used as
# an obstacle, and their overlaps are not reported: a bag lying over the
# target window only matters while the bag is open.
TRANSIENT_PREFIXES = (
    "BagInv", "ItemDisplay", "ConfirmationDialogBox", "TipWindow", "AdvancedLootWnd",
    "OptionsWindow", "InventoryWindow", "SpellDisplayWindow", "AbilityDisplayWindow",
    "AAWindow", "RaidWindow", "OverseerWnd", "MapViewWnd", "EQMainWnd", "default",
    "LootWnd", "MerchantWnd", "TradeWnd", "BankWnd", "GuildBankWnd", "TradeskillWnd",
    "GiveWnd", "QuantityWnd", "BookWindow", "NoteWindow", "HelpWnd", "FindLocationWnd",
    "RealEstate", "TaskWnd", "TaskSelectWnd", "AchievementsWnd", "BazaarWnd",
    "BazaarSearchWnd", "LargeDialogWindow", "AlertWnd", "ZoneGuideWnd", "MarketplaceWnd",
    "KeyRingWnd", "DragonHoardWnd", "TributeMasterWnd", "GuildManagementWnd", "FellowshipWnd",
)

MODES = ("height", "uniform", "width", "stretch")
MODE_HELP = {
    "height": "Sizes follow the screen height (default). Ultrawide to 16:9 and back feel the same.",
    "uniform": "Sizes follow the smaller ratio. Nothing ever overflows, but 32:9 to 16:9 halves everything.",
    "width": "Sizes follow the screen width. For portrait or very tall targets.",
    "stretch": "Each axis scales on its own. Exact arrangement, squashed windows.",
}

COMMON_RESOLUTIONS = [
    "1280x720", "1366x768", "1600x900", "1920x1080", "1920x1200", "2560x1080",
    "2560x1440", "2560x1600", "3440x1440", "3840x1600", "3840x2160", "5120x1440", "5120x2160",
]

RES_RE = re.compile(r"^\s*(\d{3,5})\s*[xX,]\s*(\d{3,5})\s*$")
MINIMIZED_RE = re.compile(r"^Minimized(\d+)x(\d+)$")
UI_FILE_RE = re.compile(r"^UI_(.+)_([^_]+)\.ini$", re.IGNORECASE)


def is_transient(section: str) -> bool:
    return section.startswith(TRANSIENT_PREFIXES)


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8-sig"))  # tolerate a Notepad BOM
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def parse_res(text: str) -> tuple[int, int]:
    m = RES_RE.match(str(text))
    if not m:
        raise LayoutError(f"bad resolution '{text}', expected WIDTHxHEIGHT like 1920x1080")
    return int(m.group(1)), int(m.group(2))


def res_str(res: tuple[int, int]) -> str:
    return f"{res[0]}x{res[1]}"


def primary_screen() -> tuple[int, int]:
    """Real pixel size of the primary display (DPI-aware on Windows)."""
    if IS_WINDOWS:
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
            u = ctypes.windll.user32
            return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
        except Exception:
            pass
    try:  # any platform with a display
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        res = (r.winfo_screenwidth(), r.winfo_screenheight())
        r.destroy()
        return res
    except Exception as exc:
        raise LayoutError(f"could not read the screen size: {exc}")


def eq_running() -> bool:
    try:
        if IS_WINDOWS:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq eqgame.exe", "/NH"],
                                 capture_output=True, text=True, timeout=15,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return "eqgame.exe" in out.lower()
        out = subprocess.run(["pgrep", "-fi", "eqgame.exe"], capture_output=True, text=True, timeout=15)
        return out.returncode == 0
    except Exception:
        return False


def detect_eq_dir() -> Path | None:
    for c in EQ_DIR_CANDIDATES:
        p = Path(os.path.expanduser(c))
        if (p / "eqclient.ini").exists():
            return p
    return None


def get_config() -> dict:
    cfg = load_json(CONFIG_PATH, {})
    if not cfg.get("eq_dir"):
        found = detect_eq_dir()
        cfg["eq_dir"] = str(found) if found else ""
    cfg.setdefault("master", None)
    cfg.setdefault("mode", "height")
    cfg.setdefault("bias", 1.0)
    cfg.setdefault("nudge", True)
    return cfg


def save_config(cfg: dict) -> None:
    save_json(CONFIG_PATH, cfg)


def eq_dir(cfg: dict) -> Path:
    d = Path(cfg.get("eq_dir") or "")
    if not cfg.get("eq_dir") or not (d / "eqclient.ini").exists():
        raise LayoutError("EverQuest folder not set or has no eqclient.ini. "
                          "Point the tool at the folder that holds eqgame.exe.")
    return d


def ui_ini_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("UI_*.ini") if p.is_file())


def character_of(filename: str) -> str:
    m = UI_FILE_RE.match(filename)
    return f"{m.group(1)} ({m.group(2)})" if m else filename


# ----------------------------------------------------------------------------
# minimal, formatting-preserving INI access
# ----------------------------------------------------------------------------
class Ini:
    """Keeps the file as a list of lines so a rewrite changes only what we touch."""

    def __init__(self, path: Path):
        self.path = path
        raw = path.read_bytes()
        self.newline = "\r\n" if b"\r\n" in raw else "\n"
        self.lines = raw.decode("utf-8", errors="replace").splitlines()
        self._index()

    def _index(self) -> None:
        self.sections: dict[str, dict[str, int]] = {}
        self.order: list[str] = []
        cur = None
        for i, line in enumerate(self.lines):
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur = s[1:-1]
                if cur not in self.sections:
                    self.sections[cur] = {}
                    self.order.append(cur)
            elif "=" in s and cur is not None:
                key = s.split("=", 1)[0].strip()
                self.sections[cur].setdefault(key, i)

    def get(self, section: str, key: str, default=None):
        idx = self.sections.get(section, {}).get(key)
        if idx is None:
            return default
        return self.lines[idx].split("=", 1)[1].strip()

    def set(self, section: str, key: str, value) -> None:
        sec = self.sections.get(section)
        if sec is None:
            self.lines.append(f"[{section}]")
            self._index()
            sec = self.sections[section]
        if key in sec:
            self.lines[sec[key]] = f"{key}={value}"
        else:
            last = max(sec.values()) if sec else self.lines.index(f"[{section}]")
            self.lines.insert(last + 1, f"{key}={value}")
            self._index()

    def rename_key(self, section: str, old: str, new: str) -> None:
        idx = self.sections[section][old]
        _, val = self.lines[idx].split("=", 1)
        self.lines[idx] = f"{new}={val}"
        self._index()

    def text(self) -> str:
        return self.newline.join(self.lines) + self.newline

    def write(self, path: Path | None = None) -> None:
        (path or self.path).write_text(self.text(), encoding="utf-8", newline="")


# ----------------------------------------------------------------------------
# geometry
# ----------------------------------------------------------------------------
def pct_to_px(pct_text: str, dim: int) -> float:
    return float(pct_text.rstrip("%")) / 100.0 * dim


def px_to_pct(px: float, dim: int) -> str:
    v = px / dim * 100.0
    if abs(v) < 5e-7:
        v = 0.0
    return f"{v:.6f}%"


def nominal_size(section: str) -> tuple[int, int]:
    base = re.sub(r"(_\d+|\d+)$", "", section)
    return NOMINAL_SIZES.get(base, NOMINAL_SIZES.get(section, UNKNOWN_SIZE))


class Win:
    """One window section with its geometry in source pixels."""

    def __init__(self, ini: Ini, section: str, src: tuple[int, int]):
        self.section = section
        self.xref = ini.get(section, "XRef", "left").lower()
        self.yref = ini.get(section, "YRef", "top").lower()
        self.xoff = pct_to_px(ini.get(section, "XPos"), src[0])
        self.yoff = pct_to_px(ini.get(section, "YPos"), src[1])
        w = ini.get(section, "Width")
        h = ini.get(section, "Height")
        self.has_size = w is not None and h is not None
        if self.has_size:
            self.w, self.h = int(w), int(h)
        else:
            self.w, self.h = nominal_size(section)
        self.shown = ini.get(section, "Show", "1") != "0"
        pct = ini.get(section, "PercentSize")
        self.percent_size = int(pct) if pct is not None else None

    # Offset semantics: the window edge named by the ref is offset from the
    # matching screen edge; for 'center' the window centre is offset from the
    # screen centre. The percents in the game's files are pixel-exact at the
    # saved resolution, so this round-trips without drift.
    def rect(self, scr: tuple[int, int]) -> tuple[float, float, float, float]:
        W, H = scr
        if self.xref == "left":
            x = self.xoff
        elif self.xref == "right":
            x = W - self.xoff - self.w
        else:
            x = W / 2 + self.xoff - self.w / 2
        if self.yref == "top":
            y = self.yoff
        elif self.yref == "bottom":
            y = H - self.yoff - self.h
        else:
            y = H / 2 + self.yoff - self.h / 2
        return x, y, x + self.w, y + self.h

    @staticmethod
    def offset_from_rect(ref: str, lo: float, size: float, dim: int) -> float:
        if ref in ("left", "top"):
            return lo
        if ref in ("right", "bottom"):
            return dim - lo - size
        return lo + size / 2 - dim / 2


def scale_factors(src, dst, mode: str, bias: float) -> tuple[float, float]:
    wr = dst[0] / src[0]
    hr = dst[1] / src[1]
    if mode == "stretch":
        return wr * bias, hr * bias
    if mode == "width":
        s = wr
    elif mode == "uniform":
        s = min(wr, hr)
    else:  # height
        s = hr
    s *= bias
    return s, s


def _clamp(x, y, w, h, W, H):
    clamped = False
    if w > W:
        w, clamped = W, True
    if h > H:
        h, clamped = H, True
    if x < 0:
        x, clamped = 0, True
    if y < 0:
        y, clamped = 0, True
    if x + w > W:
        x, clamped = W - w, True
    if y + h > H:
        y, clamped = H - h, True
    return round(x), round(y), w, h, clamped


def _intersect(a, b) -> int:
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    return ix * iy if ix > 4 and iy > 4 else 0


def layout_entries(ini: Ini, src: tuple[int, int], dst: tuple[int, int], mode: str,
                   bias: float) -> list[dict]:
    """Compute the target geometry of every window section (nothing written)."""
    sx, sy = scale_factors(src, dst, mode, bias)
    W, H = dst
    ax, ay = dst[0] / src[0], dst[1] / src[1]  # per-axis ratios for positions
    entries = []
    for section in ini.order:
        if ini.get(section, "XPos") is None or ini.get(section, "YPos") is None:
            continue
        win = Win(ini, section, src)
        x0, y0, x1, y1 = win.rect(src)

        # Centre-anchored windows sitting in the outer third of the screen are
        # really edge windows (typical on an ultrawide). Re-anchor them so a
        # narrower screen keeps the left cluster left and the right cluster
        # right. Only done when we know the window's real size.
        xref, yref = win.xref, win.yref
        if xref == "center" and win.has_size:
            c = (x0 + x1) / 2
            xref = "left" if c < src[0] / 3 else "right" if c > 2 * src[0] / 3 else "center"
        if yref == "center" and win.has_size:
            c = (y0 + y1) / 2
            yref = "top" if c < src[1] / 3 else "bottom" if c > 2 * src[1] / 3 else "center"

        if win.has_size:
            nw = max(40, round(win.w * sx))
            nh = max(20, round(win.h * sy))
        else:
            nw, nh = win.w, win.h  # skin default size, left alone

        # Position: the distance from the effective anchor edge scales with
        # that axis, so the relative arrangement survives an aspect change.
        if xref == "left":
            nx = x0 * ax
        elif xref == "right":
            nx = W - (src[0] - x1) * ax - nw
        else:
            nx = W / 2 + ((x0 + x1) / 2 - src[0] / 2) * ax - nw / 2
        if yref == "top":
            ny = y0 * ay
        elif yref == "bottom":
            ny = H - (src[1] - y1) * ay - nh
        else:
            ny = H / 2 + ((y0 + y1) / 2 - src[1] / 2) * ay - nh / 2

        nx, ny, nw, nh, clamped = _clamp(nx, ny, nw, nh, W, H)
        entries.append({
            "window": section, "shown": win.shown, "size_known": win.has_size,
            "hud": win.shown and win.has_size and not is_transient(section),
            "popup": is_transient(section),
            "xref": xref, "yref": yref, "anchor": f"{xref}/{yref}",
            "reanchored": (xref, yref) != (win.xref, win.yref),
            "src_rect": (x0, y0, x1, y1), "rect": (nx, ny, nx + nw, ny + nh),
            "clamped": clamped, "nudged": False,
            "percent_size": None if win.percent_size is None
            else int(min(200, max(50, round(win.percent_size * sx)))),
        })
    return entries


def baseline_pairs(entries: list[dict]) -> set[frozenset]:
    """Window pairs that already overlapped in the source layout (stacked bags,
    a hotbar over a chat window...). Those are the player's choice, not ours."""
    wins = [e for e in entries if e["hud"]]
    out = set()
    for i in range(len(wins)):
        for j in range(i + 1, len(wins)):
            if _intersect(wins[i]["src_rect"], wins[j]["src_rect"]):
                out.add(frozenset((wins[i]["window"], wins[j]["window"])))
    return out


def overlaps(entries: list[dict], ignore: set[frozenset] | None = None) -> list[tuple[str, str, int]]:
    """Pairs of HUD windows (shown, sized, not transient) whose target rects intersect."""
    ignore = ignore or set()
    wins = [e for e in entries if e["hud"]]
    out = []
    for i in range(len(wins)):
        for j in range(i + 1, len(wins)):
            if frozenset((wins[i]["window"], wins[j]["window"])) in ignore:
                continue
            area = _intersect(wins[i]["rect"], wins[j]["rect"])
            if area:
                out.append((wins[i]["window"], wins[j]["window"], area))
    return sorted(out, key=lambda t: -t[2])


def nudge(entries: list[dict], dst: tuple[int, int], ignore: set[frozenset], gap: int = 2) -> int:
    """Push apart windows that overlap only because of the rescale. Each move is
    the smallest shift (either axis, either direction) that stays on screen and
    does not create another new overlap. Returns the number of windows moved."""
    W, H = dst
    by_name = {e["window"]: e for e in entries}
    shown = [e for e in entries if e["hud"]]
    moved_names = set()
    for _ in range(6):
        ov = overlaps(entries, ignore)
        if not ov:
            break
        progressed = False
        for a_name, b_name, _area in ov:
            A, B = by_name[a_name], by_name[b_name]
            if not _intersect(A["rect"], B["rect"]):
                continue  # fixed by an earlier move this round
            best = None
            for mover, other in ((B, A), (A, B)):
                x0, y0, x1, y1 = mover["rect"]
                w, h = x1 - x0, y1 - y0
                ox0, oy0, ox1, oy1 = other["rect"]
                for dx, dy in ((ox1 + gap - x0, 0), (ox0 - gap - x1, 0),
                               (0, oy1 + gap - y0), (0, oy0 - gap - y1)):
                    nx, ny = x0 + dx, y0 + dy
                    if nx < 0 or ny < 0 or nx + w > W or ny + h > H:
                        continue
                    cand = (nx, ny, nx + w, ny + h)
                    bad = False
                    for third in shown:
                        if third is mover:
                            continue
                        if frozenset((third["window"], mover["window"])) in ignore:
                            continue
                        if _intersect(cand, third["rect"]):
                            bad = True
                            break
                    if bad:
                        continue
                    cost = abs(dx) + abs(dy)
                    if best is None or cost < best[0]:
                        best = (cost, mover, cand)
            if best:
                _, mover, cand = best
                mover["rect"] = cand
                mover["nudged"] = True
                moved_names.add(mover["window"])
                progressed = True
        if not progressed:
            break
    return len(moved_names)


def write_entries(ini: Ini, entries: list[dict], dst: tuple[int, int]) -> None:
    W, H = dst
    for e in entries:
        s = e["window"]
        x0, y0, x1, y1 = e["rect"]
        nw, nh = x1 - x0, y1 - y0
        ini.set(s, "XRef", e["xref"])
        ini.set(s, "YRef", e["yref"])
        ini.set(s, "XPos", px_to_pct(Win.offset_from_rect(e["xref"], x0, nw, W), W))
        ini.set(s, "YPos", px_to_pct(Win.offset_from_rect(e["yref"], y0, nh, H), H))
        if e["size_known"]:
            ini.set(s, "Width", nw)
            ini.set(s, "Height", nh)
        if e["percent_size"] is not None:
            ini.set(s, "PercentSize", e["percent_size"])
        for key in list(ini.sections[s]):
            if MINIMIZED_RE.match(key):
                new_key = f"Minimized{W}x{H}"
                if new_key != key and new_key not in ini.sections[s]:
                    ini.rename_key(s, key, new_key)


def scale_ini(ini: Ini, src: tuple[int, int], dst: tuple[int, int], mode: str,
              bias: float, do_nudge: bool = True) -> list[dict]:
    """Rescale every window section in place. Returns a per-window report."""
    entries = layout_entries(ini, src, dst, mode, bias)
    base = baseline_pairs(entries)
    if do_nudge and src != dst:
        nudge(entries, dst, base)
    write_entries(ini, entries, dst)
    for e in entries:
        e["baseline"] = base
    return entries


# ----------------------------------------------------------------------------
# setups (profiles)
# ----------------------------------------------------------------------------
def profile_dir(name: str) -> Path:
    return PROFILES_DIR / name


def valid_name(name: str) -> str:
    name = name.strip()
    if not name or name.startswith("_") or re.search(r'[\\/:*?"<>|]', name):
        raise LayoutError("Setup names can't be empty, start with '_' or contain \\ / : * ? \" < > |")
    return name


def read_meta(name: str) -> dict | None:
    p = profile_dir(name) / "meta.json"
    return load_json(p, None) if p.exists() else None


def write_meta(name: str, meta: dict) -> None:
    save_json(profile_dir(name) / "meta.json", meta)


def all_profiles() -> list[tuple[str, dict]]:
    out = []
    if PROFILES_DIR.exists():
        for d in sorted(PROFILES_DIR.iterdir(), key=lambda p: p.name.lower()):
            if d.is_dir() and not d.name.startswith("_"):
                meta = read_meta(d.name)
                if meta:
                    out.append((d.name, meta))
    return out


def has_layout(meta: dict | None) -> bool:
    return bool(meta and meta.get("files"))


def eqclient_display(folder: Path) -> dict:
    ini = Ini(folder / "eqclient.ini")
    out = {}
    for sec, keys in EQCLIENT_KEYS.items():
        for k in keys:
            v = ini.get(sec, k)
            if v is not None:
                out[f"{sec}.{k}"] = v
    return out


def eq_resolution(folder: Path) -> tuple[int, int]:
    ini = Ini(folder / "eqclient.ini")
    if ini.get("VideoMode", "Fullscreen", "1") == "0":
        w, h = ini.get("VideoMode", "WindowedWidth"), ini.get("VideoMode", "WindowedHeight")
    else:
        w, h = ini.get("VideoMode", "Width"), ini.get("VideoMode", "Height")
    if not w or not h:
        raise LayoutError("eqclient.ini has no [VideoMode] resolution yet; start the game once.")
    return int(w), int(h)


def create_setup(name: str, res: tuple[int, int], note: str = "", prefs: dict | None = None,
                 make_master: bool = False) -> dict:
    """A setup without a layout: 'when I'm at this resolution, scale the primary
    with these preferences'. snapshot/learn later fill in its own layout."""
    name = valid_name(name)
    if read_meta(name):
        raise LayoutError(f"a setup named '{name}' already exists")
    meta = {
        "name": name, "resolution": res_str(res),
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "files": [], "uiskin": None, "eqclient": {}, "note": note,
        "prefs": prefs or {},
    }
    write_meta(name, meta)
    if make_master:
        cfg = get_config()
        cfg["master"] = name
        save_config(cfg)
    return meta


def do_snapshot(name: str, folder: Path, res: tuple[int, int], make_master: bool,
                note: str | None = None, files: list[Path] | None = None) -> dict:
    """Copy the game's current layout files into a setup (creating it if needed)."""
    name = valid_name(name)
    files = files if files is not None else ui_ini_files(folder)
    if not files:
        raise LayoutError(f"no UI_*.ini layout files in {folder}. Log a character in once first.")
    dest = profile_dir(name)
    dest.mkdir(parents=True, exist_ok=True)
    existing = read_meta(name) or {}
    for old in dest.glob("UI_*.ini"):
        old.unlink()
    for f in files:
        shutil.copy2(f, dest / f.name)
    skin = Ini(files[0]).get("Main", "UISkin", "default")
    meta = {
        "name": name, "resolution": res_str(res),
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "files": [f.name for f in files], "uiskin": skin,
        "eqclient": eqclient_display(folder),
        "note": note if note is not None else existing.get("note", ""),
        "prefs": existing.get("prefs", {}),
    }
    write_meta(name, meta)
    if make_master:
        cfg = get_config()
        cfg["master"] = name
        save_config(cfg)
    return meta


def delete_setup(name: str) -> None:
    d = profile_dir(valid_name(name))
    if not d.exists():
        raise LayoutError(f"no setup named '{name}'")
    shutil.rmtree(d)
    cfg = get_config()
    if cfg.get("master") == name:
        cfg["master"] = None
        save_config(cfg)


def rename_setup(old: str, new: str) -> None:
    new = valid_name(new)
    if read_meta(new):
        raise LayoutError(f"a setup named '{new}' already exists")
    profile_dir(old).rename(profile_dir(new))
    meta = read_meta(new)
    meta["name"] = new
    write_meta(new, meta)
    cfg = get_config()
    if cfg.get("master") == old:
        cfg["master"] = new
        save_config(cfg)


def backup_current(folder: Path) -> Path:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = PROFILES_DIR / "_backup" / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for f in ui_ini_files(folder):
        shutil.copy2(f, dest / f.name)
    shutil.copy2(folder / "eqclient.ini", dest / "eqclient.ini")
    backups = sorted((PROFILES_DIR / "_backup").iterdir())
    for old in backups[:-20]:  # keep the last 20
        shutil.rmtree(old, ignore_errors=True)
    return dest


def find_setup(res: tuple[int, int]) -> str | None:
    """The setup registered for this resolution, with or without its own layout."""
    for name, meta in all_profiles():
        if meta.get("resolution") == res_str(res):
            return name
    return None


def find_learned(res: tuple[int, int]) -> str | None:
    """A setup for this resolution that has its own saved layout."""
    for name, meta in all_profiles():
        if meta.get("resolution") == res_str(res) and has_layout(meta):
            return name
    return None


# ----------------------------------------------------------------------------
# export / import (one .eqlayout zip per setup)
# ----------------------------------------------------------------------------
def export_setup(name: str, dest_file: Path) -> Path:
    meta = read_meta(name)
    if not meta:
        raise LayoutError(f"no setup named '{name}'")
    dest_file = Path(dest_file)
    if dest_file.suffix.lower() != ".eqlayout":
        dest_file = dest_file.with_suffix(".eqlayout")
    with zipfile.ZipFile(dest_file, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("meta.json", json.dumps(meta, indent=2))
        for f in meta.get("files", []):
            z.write(profile_dir(name) / f, f)
    return dest_file


def import_setup(src_file: Path, new_name: str | None = None, replace: bool = False) -> dict:
    with zipfile.ZipFile(src_file) as z:
        names = z.namelist()
        if "meta.json" not in names:
            raise LayoutError("not an EQ Layout Sync file (no meta.json inside)")
        meta = json.loads(z.read("meta.json").decode("utf-8-sig"))
        name = valid_name(new_name or meta.get("name") or Path(src_file).stem)
        if read_meta(name) and not replace:
            raise LayoutError(f"a setup named '{name}' already exists")
        dest = profile_dir(name)
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        kept = []
        for f in meta.get("files", []):
            if f in names and UI_FILE_RE.match(f) and "/" not in f and "\\" not in f:
                (dest / f).write_bytes(z.read(f))
                kept.append(f)
        meta["files"] = kept
        meta["name"] = name
        meta.setdefault("prefs", {})
        meta["imported"] = _dt.datetime.now().isoformat(timespec="seconds")
        write_meta(name, meta)
    return meta


# ----------------------------------------------------------------------------
# the core operations (used by CLI and GUI)
# ----------------------------------------------------------------------------
def effective_prefs(cfg: dict, setup_meta: dict | None, mode=None, bias=None, nudge_on=None) -> dict:
    prefs = (setup_meta or {}).get("prefs", {}) if setup_meta else {}
    return {
        "mode": mode or prefs.get("mode") or cfg.get("mode", "height"),
        "bias": float(bias if bias is not None else prefs.get("bias", cfg.get("bias", 1.0))),
        "nudge": bool(cfg.get("nudge", True) if nudge_on is None else nudge_on),
        "font": prefs.get("font"),
    }


def build_layout(cfg: dict, target: tuple[int, int], source: str | None = None,
                 mode: str | None = None, bias: float | None = None,
                 do_nudge: bool | None = None) -> dict:
    """Work out the layout files for `target`.

    Returns {"source", "how", "inis": {filename: Ini}, "report": [...], "prefs"}.
    how is 'learned' (the setup for that resolution has its own layout),
    'scaled' (rescaled from `source` or the primary) or 'copied'."""
    setup_name = find_setup(target)
    setup_meta = read_meta(setup_name) if setup_name else None
    learned = None if source else find_learned(target)
    if learned:
        src_name, how = learned, "learned"
    else:
        src_name = source or cfg.get("master")
        if not src_name:
            raise LayoutError("no primary setup yet. Save your current layout as the primary first.")
        how = "scaled"
    meta = read_meta(src_name)
    if not meta:
        raise LayoutError(f"setup '{src_name}' not found")
    if not has_layout(meta):
        raise LayoutError(f"setup '{src_name}' has no saved layout to scale from")
    prefs = effective_prefs(cfg, setup_meta if how == "scaled" else meta, mode, bias, do_nudge)
    src_res = parse_res(meta["resolution"])
    inis: dict[str, Ini] = {}
    report: list[dict] = []
    for fname in meta["files"]:
        ini = Ini(profile_dir(src_name) / fname)
        if how == "scaled" and src_res != target:
            report.extend(scale_ini(ini, src_res, target, prefs["mode"], prefs["bias"], prefs["nudge"]))
        else:
            if how == "scaled":
                how = "copied"
            probe = Ini(profile_dir(src_name) / fname)  # identity pass just for the report
            report.extend(scale_ini(probe, target, target, "height", 1.0, False))
        inis[fname] = ini
    return {"source": src_name, "how": how, "inis": inis, "report": report, "prefs": prefs,
            "setup": setup_name, "target": target}


def summarize(report: list[dict], target: tuple[int, int]) -> dict:
    base = report[0].get("baseline", set()) if report else set()
    return {
        "clamped": [r["window"] for r in report if r["clamped"]],
        "nudged": [r["window"] for r in report if r["nudged"]],
        "reanchored": [r["window"] for r in report if r["reanchored"]],
        "baseline_overlaps": len(base),
        "new_overlaps": overlaps(report, base),
        "target": res_str(target),
    }


def apply_layout(cfg: dict, target: tuple[int, int], source: str | None = None,
                 mode: str | None = None, bias: float | None = None, do_nudge: bool | None = None,
                 out_dir: Path | None = None, font: int | None = None, set_video: bool = True,
                 dry_run: bool = False, force: bool = False) -> dict:
    """Write the layout for `target` into the game folder (or out_dir).
    Backs up first. Returns build_layout()'s dict plus 'backup' and 'written'."""
    folder = eq_dir(cfg)
    if eq_running() and not force and not dry_run:
        raise LayoutError("EverQuest is running. It would overwrite the layout when you camp. "
                          "Quit the game first.")
    res = build_layout(cfg, target, source, mode, bias, do_nudge)
    res["summary"] = summarize(res["report"], target)
    res["written"] = []
    res["backup"] = None
    if dry_run:
        return res
    out = Path(out_dir) if out_dir else folder
    out.mkdir(parents=True, exist_ok=True)
    if out == folder:
        res["backup"] = backup_current(folder)
    for fname, ini in res["inis"].items():
        ini.write(out / fname)
        res["written"].append(str(out / fname))
    if set_video and out == folder:
        eqc = Ini(folder / "eqclient.ini")
        if eqc.get("VideoMode", "Fullscreen", "1") == "0":
            eqc.set("VideoMode", "WindowedWidth", target[0])
            eqc.set("VideoMode", "WindowedHeight", target[1])
        else:
            eqc.set("VideoMode", "Width", target[0])
            eqc.set("VideoMode", "Height", target[1])
        if font is None:
            if res["how"] == "learned":
                f = (read_meta(res["source"]) or {}).get("eqclient", {}).get("Defaults.ChatFontSize")
                font = int(f) if f is not None else None
            elif res["prefs"].get("font") is not None:
                font = int(res["prefs"]["font"])
        if font is not None:
            eqc.set("Defaults", "ChatFontSize", font)
        eqc.write()
        res["font"] = font
    save_json(STATE_PATH, {"applied": res_str(target), "from": res["source"], "how": res["how"],
                           "when": _dt.datetime.now().isoformat(timespec="seconds")})
    return res


def learn_layout(cfg: dict, force: bool = False) -> str | None:
    """Save the game's current layout under the setup for its resolution.
    Returns the setup name, or None when the game is still running."""
    folder = eq_dir(cfg)
    if eq_running() and not force:
        return None
    res = eq_resolution(folder)
    master = cfg.get("master")
    mmeta = read_meta(master) if master else None
    if mmeta and mmeta["resolution"] == res_str(res):
        name = master
    else:
        name = find_setup(res) or f"Setup {res_str(res)}"
    existing = read_meta(name)
    note = existing.get("note") if existing and existing.get("note") else "learned from a play session"
    do_snapshot(name, folder, res, make_master=False, note=note)
    return name


def launcher_path(folder: Path) -> Path | None:
    for n in ("LaunchPad.exe", "eqgame.exe"):
        if (folder / n).exists():
            return folder / n
    return None


def start_game(folder: Path) -> Path:
    exe = launcher_path(folder)
    if not exe:
        raise LayoutError(f"no LaunchPad.exe or eqgame.exe in {folder}")
    if IS_WINDOWS:
        os.startfile(str(exe))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(exe)])
    return exe


def self_command() -> list[str]:
    """How to invoke this tool from a shell / Sunshine, as argv prefix."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve())]


def sunshine_app_entry(cfg: dict) -> dict:
    folder = eq_dir(cfg)
    q = lambda s: f"\"{s}\""  # noqa: E731
    me = " ".join(q(p) for p in self_command())
    mmeta = read_meta(cfg["master"]) if cfg.get("master") else None
    home = mmeta["resolution"] if mmeta else res_str(primary_screen())
    exe = launcher_path(folder) or (folder / "LaunchPad.exe")
    return {
        "name": "EverQuest",
        "cmd": str(exe),
        "working-dir": str(folder),
        "auto-detach": True,
        "wait-all": True,
        "prep-cmd": [{
            "do": f"{me} apply --to %SUNSHINE_CLIENT_WIDTH%x%SUNSHINE_CLIENT_HEIGHT%",
            "undo": f"cmd /c \"{me} learn & {me} apply --to {home}\"",
            "elevated": False,
        }],
        "image-path": "",
    }


def sunshine_apps_json_path() -> Path | None:
    for c in (r"C:\Program Files\Sunshine\config\apps.json",
              r"C:\Program Files\Apollo\config\apps.json",
              "~/.config/sunshine/apps.json"):
        p = Path(os.path.expanduser(c))
        if p.exists():
            return p
    return None


def install_sunshine_entry(cfg: dict, apps_json: Path) -> str:
    """Add/replace the 'EverQuest' app in Sunshine's apps.json. Keeps a backup."""
    data = load_json(apps_json, {"env": {}, "apps": []})
    entry = sunshine_app_entry(cfg)
    apps = [a for a in data.get("apps", []) if a.get("name") != entry["name"]]
    apps.append(entry)
    data["apps"] = apps
    bak = apps_json.with_suffix(".json.eqlayout-bak")
    shutil.copy2(apps_json, bak)
    apps_json.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return f"wrote {apps_json} (backup: {bak.name}). Restart Sunshine or reload its apps."


# ----------------------------------------------------------------------------
# command line
# ----------------------------------------------------------------------------
def _print_report(report: list[dict], target: tuple[int, int]) -> None:
    if not report:
        return
    print(f"\n{'window':28} {'anchor':14} {'rect (x0,y0)-(x1,y1)':30} flags")
    for r in report:
        flags = []
        if not r["shown"]:
            flags.append("hidden")
        if not r["size_known"]:
            flags.append("skin-size")
        if r["popup"]:
            flags.append("popup")
        if r["reanchored"]:
            flags.append("re-anchored")
        if r["clamped"]:
            flags.append("clamped")
        if r["nudged"]:
            flags.append("nudged")
        x0, y0, x1, y1 = r["rect"]
        print(f"{r['window']:28} {r['anchor']:14} ({x0},{y0})-({x1},{y1})".ljust(75) + " ".join(flags))
    s = summarize(report, target)
    if s["baseline_overlaps"]:
        print(f"\n{s['baseline_overlaps']} HUD overlap(s) were already in the source layout (kept as they are)")
    if s["new_overlaps"]:
        print(f"NEW overlaps at {res_str(target)} that could not be nudged apart:")
        for a, b, area in s["new_overlaps"][:15]:
            print(f"  {a} <-> {b}  ({area} px^2)")
    else:
        print(f"no new overlaps at {res_str(target)}")


def _target(a_to: str | None) -> tuple[int, int]:
    if not a_to or a_to == "auto":
        return primary_screen()
    return parse_res(a_to)


def cmd_snapshot(a) -> None:
    cfg = get_config()
    folder = eq_dir(cfg)
    res = parse_res(a.res) if a.res else eq_resolution(folder)
    if eq_running() and not a.force:
        raise LayoutError("EverQuest is running; it only writes the layout on camp/quit. Quit first or use --force.")
    make_master = a.master or cfg["master"] is None
    meta = do_snapshot(a.name, folder, res, make_master, a.note)
    print(f"saved setup '{a.name}' at {meta['resolution']} "
          f"({len(meta['files'])} layout file(s), skin={meta['uiskin']})"
          + ("  [primary]" if make_master else ""))


def cmd_learn(a) -> None:
    cfg = get_config()
    name = learn_layout(cfg, a.force)
    if name is None:
        print("EverQuest is still running; nothing learned (the game writes the layout on camp/quit).")
    else:
        print(f"learned layout at {res_str(eq_resolution(eq_dir(cfg)))} into setup '{name}'")


def cmd_report(a) -> None:
    cfg = get_config()
    target = _target(a.to)
    res = build_layout(cfg, target, a.source, a.mode, a.bias, (not a.no_nudge) if a.no_nudge else None)
    print(f"layout for {res_str(target)}: {res['how']} from setup '{res['source']}' "
          f"(mode={res['prefs']['mode']}, bias={res['prefs']['bias']})")
    _print_report(res["report"], target)


def cmd_apply(a) -> None:
    cfg = get_config()
    target = _target(a.to)
    res = apply_layout(cfg, target, a.source, a.mode, a.bias, False if a.no_nudge else None,
                       Path(a.out) if a.out else None, a.font, not a.no_video, a.dry_run, a.force)
    print(f"{'DRY RUN: ' if a.dry_run else ''}{res_str(target)} <- {res['how']} from '{res['source']}'")
    if a.verbose:
        _print_report(res["report"], target)
    elif res["how"] == "scaled":
        s = res["summary"]
        if s["clamped"]:
            print(f"  pulled on-screen: {', '.join(s['clamped'])}")
        if s["nudged"]:
            print(f"  nudged apart: {', '.join(s['nudged'])}")
        if s["new_overlaps"]:
            o = s["new_overlaps"][0]
            print(f"  {len(s['new_overlaps'])} new overlap(s) left, worst: {o[0]} <-> {o[1]}  (run 'report' for all)")
    if a.dry_run:
        return
    if res["backup"]:
        print(f"  backup of current layout: {res['backup']}")
    if not a.no_video and not a.out:
        print(f"  eqclient.ini: VideoMode {res_str(target)}"
              + (f", ChatFontSize={res['font']}" if res.get("font") is not None else ""))
    print(f"  wrote {len(res['written'])} layout file(s)")


def cmd_launch(a) -> None:
    cfg = get_config()
    folder = eq_dir(cfg)
    if eq_running():
        print("EverQuest is already running; layout left alone.")
    else:
        a.font = None
        a.out = None
        a.no_video = False
        a.dry_run = False
        a.verbose = False
        a.force = False
        cmd_apply(a)
    exe = start_game(folder)
    print(f"started {exe.name}")


def cmd_list(a) -> None:
    cfg = get_config()
    profs = all_profiles()
    if not profs:
        print("no setups yet. Start with: eqlayout snapshot Primary --master")
        return
    for name, meta in profs:
        tag = "  [primary]" if name == cfg["master"] else ""
        lay = f"{len(meta.get('files', []))} file(s)" if has_layout(meta) else "no layout yet"
        print(f"{name:24} {meta['resolution']:>10}  skin={str(meta.get('uiskin') or '-'):16} "
              f"{lay:14} {meta['created'][:16]}{tag}"
              + (f"  - {meta['note']}" if meta.get("note") else ""))


def cmd_status(a) -> None:
    cfg = get_config()
    folder = eq_dir(cfg)
    scr = primary_screen()
    eqres = eq_resolution(folder)
    st = load_json(STATE_PATH, {})
    print(f"data folder    : {DATA_DIR}")
    print(f"EverQuest dir  : {folder}")
    print(f"screen now     : {res_str(scr)}")
    print(f"EQ configured  : {res_str(eqres)}   {'(MISMATCH - run apply)' if scr != eqres else '(match)'}")
    print(f"EQ running     : {'yes' if eq_running() else 'no'}")
    print(f"primary setup  : {cfg['master']}")
    learned = find_learned(scr)
    setup = find_setup(scr)
    print(f"for this screen: " + (f"saved layout '{learned}'" if learned
                                  else f"setup '{setup}' (no layout yet, would rescale primary)" if setup
                                  else "would rescale primary"))
    if st:
        print(f"last apply     : {st['applied']} from '{st['from']}' ({st['how']}) at {st['when']}")
    print(f"layout files   : {', '.join(p.name for p in ui_ini_files(folder)) or 'none'}")


def cmd_set(a) -> None:
    cfg = get_config()
    if a.key not in ("eq_dir", "master", "mode", "bias", "nudge"):
        raise LayoutError("settable keys: eq_dir, master, mode (height|uniform|width|stretch), bias (e.g. 1.1), nudge (on|off)")
    val = a.value
    if a.key == "bias":
        val = float(val)
    if a.key == "nudge":
        val = val.lower() in ("1", "on", "true", "yes")
    if a.key == "mode" and val not in MODES:
        raise LayoutError("mode must be height, uniform, width or stretch")
    if a.key == "master" and not read_meta(val):
        raise LayoutError(f"no setup named '{val}'")
    cfg[a.key] = val
    save_config(cfg)
    print(f"{a.key} = {val}")


def cmd_export(a) -> None:
    out = export_setup(a.name, Path(a.file or f"{a.name}.eqlayout"))
    print(f"exported setup '{a.name}' to {out}")


def cmd_import(a) -> None:
    meta = import_setup(Path(a.file), a.name, a.replace)
    print(f"imported setup '{meta['name']}' at {meta['resolution']} ({len(meta['files'])} layout file(s))")


def cmd_sunshine(a) -> None:
    cfg = get_config()
    app = sunshine_app_entry(cfg)
    if a.install:
        p = Path(a.install) if a.install != "auto" else sunshine_apps_json_path()
        if not p:
            raise LayoutError("Sunshine apps.json not found; pass its path to --install")
        print(install_sunshine_entry(cfg, p))
        return
    print("Add this object to the \"apps\" list in Sunshine's apps.json")
    print("(or enter the same values in the Sunshine web UI > Applications > Add):\n")
    print(json.dumps(app, indent=2))
    print("\nSunshine's display-device option 'Resolution change' should be 'Automatic' so the host\n"
          "monitor switches to the client's resolution; the UI layout is then written to match it.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eqlayout", description=__doc__.strip().splitlines()[0])
    p.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("snapshot", help="save the current layout as a named setup")
    s.add_argument("name")
    s.add_argument("--master", "--primary", dest="master", action="store_true", help="make this the primary setup")
    s.add_argument("--res", help="resolution the layout was made at (default: from eqclient.ini)")
    s.add_argument("--note")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_snapshot)

    def scale_args(s):
        s.add_argument("--to", default="auto", help="WIDTHxHEIGHT or 'auto' (primary screen)")
        s.add_argument("--from", dest="source", help="setup to scale from (default: the setup's own layout, else primary)")
        s.add_argument("--mode", choices=MODES)
        s.add_argument("--bias", type=float, help="extra size multiplier, e.g. 1.1 = 10%% bigger")
        s.add_argument("--no-nudge", action="store_true", help="don't push apart newly overlapping windows")

    s = sub.add_parser("apply", help="write the layout for a resolution into the game folder")
    scale_args(s)
    s.add_argument("--font", type=int, help="ChatFontSize to set in eqclient.ini")
    s.add_argument("--out", help="write to this folder instead of the game folder (for inspection)")
    s.add_argument("--no-video", action="store_true", help="leave eqclient.ini resolution alone")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--verbose", "-v", action="store_true")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_apply)

    s = sub.add_parser("launch", help="apply the layout for this screen, then start EverQuest")
    scale_args(s)
    s.set_defaults(fn=cmd_launch)

    s = sub.add_parser("learn", help="save the layout you just played with, for its resolution")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_learn)

    s = sub.add_parser("report", help="show where windows land at a resolution")
    scale_args(s)
    s.set_defaults(fn=cmd_report)

    sub.add_parser("list", help="list setups").set_defaults(fn=cmd_list)
    sub.add_parser("status", help="screen vs game resolution, primary, last apply").set_defaults(fn=cmd_status)

    s = sub.add_parser("set", help="change a setting: eq_dir, master, mode, bias, nudge")
    s.add_argument("key")
    s.add_argument("value")
    s.set_defaults(fn=cmd_set)

    s = sub.add_parser("export", help="save a setup as one .eqlayout file to carry elsewhere")
    s.add_argument("name")
    s.add_argument("file", nargs="?")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("import", help="load a .eqlayout file as a setup")
    s.add_argument("file")
    s.add_argument("--name")
    s.add_argument("--replace", action="store_true")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("sunshine-snippet", help="print (or --install) a Sunshine app entry that runs this automatically")
    s.add_argument("--install", nargs="?", const="auto", help="write it into apps.json (path optional)")
    s.set_defaults(fn=cmd_sunshine)
    return p


def main(argv=None) -> int:
    p = build_parser()
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except LayoutError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
