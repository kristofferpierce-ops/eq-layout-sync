# EQ Layout Sync

One EverQuest UI layout that feels the same on every monitor.

Play at a 49-inch ultrawide at home, a laptop on the road, a 1440p monitor at
a friend's place, or over Moonlight to a TV, and keep the windows where your
hands expect them. Save the layout once, add a setup per place, apply before
you launch. Carry setups between machines as single files.

Works with any character, any server, any UI skin, and both the Daybreak and
Steam installs. No install, no dependencies: one `EQLayoutSync.exe`.

## The problem it solves

EverQuest keeps each character's window layout in `UI_<char>_<server>.ini` in
the game folder. Window positions are saved as an anchor (left/center/right,
top/center/bottom) plus a percent of the screen, so they already follow the
resolution. Window **sizes** and the hotbar scale are raw pixels and do not.
Move a 5120x1440 layout to a 1920x1080 screen and every window is a third too
big for its slot, so they pile on top of each other. The game also writes the
layout back when you camp, so whichever screen you quit on hijacks the next.

## Running it

- **`EQLayoutSync.exe`**: single file, nothing to install. Download it from
  the [Releases page](https://github.com/kristofferpierce-ops/eq-layout-sync/releases/latest)
  (or build it yourself with `build.cmd`; it lands in `dist\`). It is not code-signed, so Windows 11 machines with **Smart App
  Control** turned on refuse to run it ("An Application Control policy has
  blocked this file"), and SmartScreen may warn once on others. Signing the
  exe with a code-signing certificate fixes both; until then use the next
  option on such machines.
- **`EQLayoutSync.pyw`** (double-click) or **`EQLayoutSync.cmd`**: same app,
  run with an installed Python 3.10+ (python.org, "Add to PATH"). Nothing
  else to install; the app uses only the standard library.

## Quick start

1. Start the app.
   It finds the game folder on its own; if not, click **Browse** and pick the
   folder that holds `eqgame.exe`.
2. At your main screen, with the game **closed** and the layout the way you
   like it, answer **Yes** to "save the current layout as the primary".
3. Click **+ Add setup** for every other place you play: give it a name and
   its screen resolution (or **Use this screen** when you are there).
4. At that place, click **Apply and launch EverQuest**. The primary layout is
   rescaled for that screen, the game's resolution setting is changed to
   match, and the game starts.
5. After playing there, click **I just finished playing: save what I changed**.
   From then on that setup uses your own tweaked layout, exactly as saved.

The game must be closed when you save or apply: it only writes its layout
file on camp/quit and would overwrite what the tool writes.

## What a setup is

A setup is one place you play: a name, a resolution, and optional settings
(scale mode, size, chat font). It may or may not have a layout of its own:

| | what Apply does |
|---|---|
| setup has its own saved layout | uses it exactly as saved |
| setup has no layout yet | rescales the **primary** with the setup's settings |

The primary is the setup everything else is scaled from. Any setup with a
saved layout can be made primary.

## How the rescale works

- Sizes follow the **screen height** by default. Screens mostly differ in
  width (ultrawide vs 16:9); the height is what the UI is judged against, so
  this is what feels the same. Other modes: `uniform` (the smaller ratio,
  never overflows), `width`, `stretch` (each axis on its own).
- Positions keep their relative place on each axis, so the left cluster stays
  left and the right cluster stays right.
- Center-anchored windows that live in the outer third of the screen (typical
  on an ultrawide) are pinned to that edge.
- Anything pushed off screen is pulled back; windows that overlap only because
  of the rescale are nudged apart. Overlaps you already had are yours and are
  kept.
- The **Preview** shows all of this before anything is written. Hover a window
  for its size, position and flags.
- Every apply backs up the game's files first (**Tools > Restore a backup**).
- **Size** (bias) makes everything bigger or smaller, handy on a small laptop
  screen. **Chat font size** sets the game's ChatFontSize for that setup.

A 32:9 to 16:9 move cannot keep every gap. The first visit to a new resolution
may still need a window or two dragged; "save what I changed" makes that
permanent.

## Moving between machines

**Export** a setup to a `.eqlayout` file, copy it, **Import** it on the other
machine. A setup carries the layout files of every character that was in the
game folder when it was saved, plus its settings. Importing on a machine with
no primary makes the imported setup the primary.

## Sunshine / Moonlight (fully automatic)

If you stream the game with Sunshine (or Apollo) and play through Moonlight,
**Tools > Sunshine / Moonlight integration** adds an "EverQuest" app to
Sunshine that applies the layout for the client's screen size before the game
starts, and when the stream ends saves what you changed and puts the primary
layout back. Set Sunshine's display-device option "Resolution change" to
Automatic so the host monitor really switches to the client's size.

## Command line

The same exe works from a terminal, which is what the Sunshine entry uses:

```text
EQLayoutSync.exe snapshot NAME [--primary] [--res WxH]   save the game's layout as a setup
EQLayoutSync.exe apply [--to WxH|auto] [--dry-run -v]    write the layout for a resolution
EQLayoutSync.exe launch [--to ...]                       apply, then start the game
EQLayoutSync.exe learn                                   save what you played with
EQLayoutSync.exe report --to WxH                         where every window lands, with flags
EQLayoutSync.exe export NAME [file] / import FILE        move setups between machines
EQLayoutSync.exe list / status / set KEY VALUE
EQLayoutSync.exe sunshine-snippet [--install]
```

With Python instead of the exe: `python eqlayout.py <command>`. Output of the
windowed exe's command-line mode goes to `eqlayout-cli.log` in the data folder.

## Where things live

Next to the exe when that folder is writable (portable), otherwise in
`%APPDATA%\EQLayoutSync`. `profiles\` holds the setups, `profiles\_backup\`
the last 20 backups, `config.json` the game folder and defaults. Set
`EQLAYOUT_HOME` to put them somewhere else.

## Building the exe yourself

```powershell
python -m venv .build-venv
.build-venv\Scripts\python -m pip install pyinstaller
.build-venv\Scripts\python -m PyInstaller --onefile --windowed --name EQLayoutSync eqlayout_gui.py
```

The result is `dist\EQLayoutSync.exe`. `build.cmd` does the same. PyInstaller
one-file exes are sometimes flagged by overzealous antivirus; the source is
right here if you would rather run it with Python.

## Files

- `eqlayout_gui.py` - the desktop app (Tkinter, standard library only)
- `eqlayout.py` - the engine and command line tool
- `build.cmd` - builds `dist\EQLayoutSync.exe`

## What it does not do

- It does not edit the UI skin's XML (window chrome, fonts inside windows).
  Chat font size is the only text size the game exposes in an ini file.
- Windows without a saved size (shown green in the preview) keep the skin's
  default size. Resize one in game once and "save what I changed".
- It does not sync anything over the network. Export/import is a file you
  copy; drop the data folder in a synced folder if you want it everywhere.
