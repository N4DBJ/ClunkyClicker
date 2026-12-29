# ClunkyClicker

A small, portable Windows utility for gamers: an autoclicker, a step-by-step macro runner, a mouse-inversion toggle for games without "invert Y", a screenshot tool, keep-awake, a Game mode that mutes accidental Windows shortcuts, and a lifetime click counter.

Pure Python 3 + Tkinter + Win32 (via `ctypes`). No third-party packages, and it builds to a single `.exe`.

## Features

- **Autoclicker:** 1–500 ms between clicks (default 15 ms ≈ 67/s), random offset, left/right/middle, single/double, hold time, stop after N clicks or after a set time (days/hours/minutes/seconds). Clicks wherever the cursor is, or at a fixed spot.
- **Find max rate:** steps an app through faster and faster click speeds and measures its memory growth, CPU, window response and how long it takes to catch up afterwards, then names the fastest setting it really keeps up with. (It can't see clicks a game silently ignores, browser games share processes with other tabs, and games running as administrator need ClunkyClicker run as administrator too; see the user guide.)
- **Macros:** click (a number of times *or* for a number of seconds), move, wait, key press, scroll and nested loops. Quick-capture steps with a hotkey, see live rate estimates, save and load as JSON.
- **Hold keys:** hold a key or mouse button (W to walk, Shift to run, left mouse to mine), press Insert, and let go: it stays held until you press it again. Several at once, a fixed list for Insert alone, and everything is let go when you switch windows.
- **Invert mouse:** flips vertical (and optionally horizontal) mouse movement for games that don't offer it.
- **Screenshots:** drag-select an area, all screens or a single monitor; copy to the clipboard and/or save as PNG.
- **Keep awake:** stops sleep, lock and "Away" with a tiny idle nudge. It never types a character.
- **Game mode:** mutes the Windows key and the Sticky/Filter/Toggle/Mouse Keys and High Contrast shortcuts for the current session, and restores them exactly afterwards.
- **Click stats:** lifetime clicks split into physical vs virtual (sent by ClunkyClicker or by other programs), per button and per device. Logitech Unifying/Nano receivers are asked which mouse is paired.
- **Emergency stop:** one hotkey (none by default) stops the autoclicker, macros, rate test, inversion and held keys at once, even if the window has frozen; optionally closes the app too.
- **Clicks by app** (optional): see which programs your clicks went to; desktop, taskbar and other parts of Windows are grouped as "Windows".
- **Quality of life:** system tray, start with Windows, single instance, global hotkeys (also from on-screen / touch keyboards, or picked from a list), light/dark/match-Windows themes, tooltips, and a built-in user guide (F1).
- **Safety & troubleshooting:** stops clicking if the app being clicked closes or crashes; an optional diagnostics log (click rate and timing, memory, freezes, crashes, errors) and a one-click "Save diagnostics" zip with paths and user names removed.
- **Light on resources:** about 35 MB of RAM, ~0% CPU idle or clicking at 15 ms.

## Getting it

**Run from source** (Windows, Python 3.11+ with Tkinter):

```
pythonw clunkyclicker.pyw
```

**Build the exe:** run `build.bat`. It installs PyInstaller for your user if needed and writes `ClunkyClicker.exe` next to it, with the icon and the user guide bundled inside.

ClunkyClicker is portable: settings, stats, macros and screenshots are stored next to the exe.

## Documentation

`README.html` is the full user guide with screenshots. It's also available in the app: press **F1** or use *User guide* in the tray menu.

## Notes

- Windows only.
- Some games running as administrator only accept input from programs that also run as administrator.
- Online games with anti-cheat may block or flag injected input. Use ClunkyClicker in single-player games.
- Unsigned builds may trigger a SmartScreen warning (More info → Run anyway).

## Tests

`python tests\run_all.py` runs the full automated suite (features, how they work together, and performance: CPU, memory, handles, input delay, disk, bounded queues). See [tests/README.md](../tests/README.md).

## Repository layout

| Path | What |
|---|---|
| `clunkyclicker.pyw` | The application (single file) |
| `build.bat` | Builds `ClunkyClicker.exe` with PyInstaller |
| `clunkyclicker.ico` | App / tray / exe icon |
| `README.html` | User guide |
| `docs/` | User-guide template and screenshots |
| `versions/` | Source of earlier releases |
