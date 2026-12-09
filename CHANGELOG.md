# Changelog

All notable changes to EQ Layout Sync are recorded here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-09

First public release.

### Added

- Save an EverQuest UI layout once as a profile and re-apply it to any screen
  resolution: window positions are kept, window sizes and the hotbar scale are
  rescaled proportionally.
- Named setups (one per monitor or machine) that can be applied before launch
  and exported or imported as single files.
- Automatic detection of the game folder for both the Daybreak and Steam
  installs; manual folder selection as a fallback.
- Backups of every layout file before it is changed.
- Tkinter desktop app (`eqlayout_gui.py`, `EQLayoutSync.pyw`) and a command
  line tool (`eqlayout.py`, `eqlayout.cmd`) with the same engine. Standard
  library only, no dependencies.
- `build.cmd` to produce a single-file `EQLayoutSync.exe` with PyInstaller.
