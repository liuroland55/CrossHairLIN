# Crosshair Overlay

A Windows desktop crosshair overlay tool built with PySide6. It draws a custom crosshair on top of your game window with click-through support, so it doesn't interfere with gameplay.

Mainly for games without a built-in crosshair, or for players who want to customize the crosshair style. Works best with borderless windowed mode — exclusive fullscreen may not be supported.

[中文说明 (Chinese README)](README_CN.md)

## Features

- **8 crosshair shapes**: cross, dot, square, circle, hollow cross, hollow square, hollow cross + dot, custom image
- **Click-through**: the overlay window doesn't capture mouse events, so the game works normally
- **Drag positioning**: switch to drag mode and move the crosshair anywhere, or nudge it pixel by pixel with the arrow keys; the position is saved as an offset from the screen center, so it stays put when you change resolution
- **Customizable parameters**: size, thickness, opacity, color — hollow cross also has gap and center dot size
- **Border/outline**: add an outline around the crosshair for better visibility on light backgrounds
- **Custom image**: import your own crosshair image with scale and opacity control
- **Preset management**: save multiple configs and switch between them; stored in `%APPDATA%/CrosshairApp/`
- **Per-game presets** (optional): link a preset to a game and it is applied while the game is in the foreground, then the previous preset comes back when you leave; you can also show the crosshair only in linked games
- **Share codes**: turn the crosshair's look into a short text that others can paste to import as a new preset. Codes don't include the position or hotkeys, and custom image crosshairs can't be shared
- **Global hotkeys**: toggle crosshair visibility in-game, and optionally set a second hotkey to cycle through presets
- **Button toggle crosshair** (optional): besides right-click, you can also trigger it with mouse side buttons 1/2 (back/forward) or a gamepad button (A/B/X/Y, LB/RB, LT/RT, Back/Start, L3/R3, D-pad) — click-to-toggle, hold-to-show, or hold-to-hide, your choice. Note: mouse buttons use a global hook and respond to clicks anywhere, so enable only when needed
- **Auto topmost on fullscreen** (optional): when a fullscreen window in the foreground (e.g. a borderless-fullscreen game) covers the crosshair, it is automatically brought back to the top. Note: does not work for D3D exclusive fullscreen (that's hardware-level display takeover)
- **Exclusive fullscreen hint**: if a game appears to use exclusive fullscreen, the app suggests switching to borderless windowed mode after you leave it
- **Multiple monitors**: keep the crosshair on the primary monitor or a specific one, or let it follow the monitor your game is on
- **System tray**: can minimize to the tray and run in the background, and can also start directly in the tray on launch
- **Single instance**: launching the app again brings up the running window instead of starting a second copy
- **Bilingual UI**: Chinese / English; the "Auto" theme follows the system light/dark setting

## Requirements

- Windows 10 / 11
- Python 3.8+ (to run from source)
- PySide6 6.4+

## Installation

```bash
# Clone the repo
git clone https://github.com/liuroland55/CrossHairLIN.git
cd CrossHairLIN

# Install dependencies
pip install -r requirements.txt

# Run
python crosshair_pyside6.py
```

Don't want to install Python? Download the prebuilt exe from [Releases](https://github.com/liuroland55/CrossHairLIN/releases).

## Usage

1. When you launch the app, the crosshair appears at the center of the screen automatically
2. Pick a shape and tweak parameters on the left — the crosshair updates in real time
3. To move it, click "Drag Mode" and drag the dashed box around the crosshair, or nudge it with the arrow keys (hold Shift for 10 px steps); then click back to "Normal Mode" or press Enter/Esc — the position is saved automatically
4. Remember to click "Save Current Config", or save it as a new preset
5. To toggle visibility in-game, set a global hotkey
6. To use different crosshairs in different games, check "Auto-switch preset per game", click "Link Games...", pick the game from the running programs, and choose its preset
7. To share a crosshair, click "Copy Share Code"; to use someone else's, copy their code and click "Import Share Code"

## Project Structure

```
Crosshair/
├── crosshair_pyside6.py        # Entry point (single-instance check, log file)
├── config_ui_pyside6.py        # Main UI (config window)
├── overlay_window_pyside6.py   # Overlay (crosshair window, mouse hook, gamepad polling)
├── crosshair_render.py         # Crosshair geometry (pixel-aligned shapes and borders)
├── window_utils.py             # Window detection (foreground program, fullscreen, z-order)
├── game_profiles_dialog.py     # Link Games dialog
├── share_code.py               # Share code encoding and decoding
├── silent_ui.py                # Dialogs and tray notifications without system sounds
├── single_instance.py          # Single-instance support
├── theme.py                    # Themes (system light/dark detection, style sheets)
├── background_dialog.py        # UI background image crop dialog
├── border_settings_dialog.py   # Border settings dialog
├── build_v4.0.0.py             # PyInstaller build script (slim build, optional UPX)
├── requirements.txt            # Dependencies
└── FAV/                        # App icon assets (favicon_1024.png, app.ico, ...)
```

## How It Works

Two key pieces:

**1. Click-through**: a combination of PySide6 window flags — frameless, stay-on-top, tool window, plus `Qt.WindowTransparentForInput`. The window is visible but doesn't receive mouse events, so clicks pass straight through to the game underneath.

**2. Rendering**: a transparent window covering the selected monitor that repaints only when a setting or the position changes, so it uses almost no CPU while idle. Shapes are snapped to device pixels before QPainter fills them, so edges stay crisp at 100%/125%/150% display scaling. The window is 1 pixel shorter than the screen: if it covered the screen completely, Windows would assume a fullscreen app is running and suppress notifications.

Earlier experiments tried Tkinter, PyGame, the Win32 API, and PyQt5 before settling on PySide6 — mainly because its `WindowTransparentForInput` is native and the most reliable for click-through, with good rendering quality.

The global hotkey uses Windows `RegisterHotKey`. Mouse buttons (right-click/side buttons) use a low-level mouse hook (`WH_MOUSE_LL`) installed via `SetWindowsHookEx`; the hook runs on its own thread, so a busy UI never slows down the system mouse. Gamepad buttons are detected by polling `XInputGetState` for press/release edges. Auto topmost checks every 0.5 seconds whether a fullscreen foreground window covers the crosshair, and only then raises it again using `SetWindowPos` with `HWND_TOPMOST`. Per-game presets work by periodically reading the file name of the program that owns the foreground window; nothing is injected into the game and its memory is never read. Single-instance support uses a named mutex; a second launch broadcasts a message that brings the running window to the front.

## Config Files

Configs are stored under `%APPDATA%/CrosshairApp/`, one JSON file per preset, holding only crosshair settings. Global settings (tray, theme, background, linked games, monitor, preset-cycling hotkey, etc.) live separately in `app_state.json`, so switching presets doesn't affect them. The default preset is `default.json`. You can create, load, save, and delete presets in the UI, and you can also change the storage directory. The packaged build writes its log to `app.log` in the same folder.

## Build

```bash
python build_v4.0.0.py
```

This script packages the app into a single-file exe with PyInstaller and strips Qt components the app doesn't use (software OpenGL, QML, PDF/SVG, networking, Qt's own translations, etc.), giving an exe of about 22 MB. UPX is off by default (it saves little and makes antivirus false positives more likely); pass `--upx` to enable it, and `--out DIR` to choose the output folder. The output is a release folder and a zip.

## Version History

### v4.0.0
- **Per-game presets**: a linked game's preset is applied while the game is in the foreground and the previous one is restored about 1 second after you leave; optionally show the crosshair only in linked games
- **Preset-cycling hotkey**: press it to move to the next preset; damaged presets are skipped. Unsaved changes are kept in memory when a preset is switched automatically or by hotkey, and are back when you return to it (they are lost when the app exits)
- **Multiple monitors**: choose the primary monitor, a specific one, or follow the game; if the chosen monitor is disconnected, the crosshair moves to the primary one until it's back
- **Share codes**: copy and import a crosshair's look in one click; importing always creates a new preset and never overwrites an existing one
- **Exclusive fullscreen hint**: if a game appears to use exclusive fullscreen, the app suggests borderless windowed mode after you leave it, once per game per run
- **No more system sounds**: dialogs and tray notifications no longer play Windows sounds
- **Rewritten crosshair rendering**: shapes are aligned to device pixels, so edges stay crisp at any display scaling; the cross center is no longer brighter than the arms and the border no longer shows through; square and dot sizes now match the setting exactly (previously 1-2 px larger)
- **Performance**: no more fullscreen repaint every 50ms — the overlay repaints only when needed; custom images are cached after scaling; gamepad detection slows down when no controller is connected
- **Mouse hook moved to its own thread**: a busy UI no longer slows down the system mouse; right-clicking inside the overlay no longer toggles twice
- **Better drag mode**: dragging starts only inside the box around the crosshair; arrow keys nudge it (Shift for 10 px), Enter/Esc exits; the hint shows the offset from the screen center
- **Position saved relative to the screen center**: the crosshair stays in place when you change resolution; old configs are converted automatically
- **Global settings stored separately from presets**: tray, theme, background, control opacity and auto-topmost live in `app_state.json`, so switching or creating presets no longer loses them
- **Single instance**: launching again brings up the running window instead of stacking two crosshairs
- **Hotkeys**: more keys supported (F1-F24, arrows, Home/End, ...) plus Win-key combos; holding the key no longer toggles repeatedly; a registration failure (e.g. the key is taken by another app) is now reported
- **UI**: the window height adapts to the screen, the content scrolls and the window can be made taller; English UI uses Segoe UI; the "Auto" theme follows system light/dark changes live; the color button shows the color value; "Browse..." button for the config folder
- **Packaging**: exe shrinks from 48 MB to about 22 MB and starts faster; UPX is no longer used by default, reducing antivirus false positives; the packaged build logs to `%APPDATA%/CrosshairApp/app.log`
- Fixes: `app_state` showing up in the preset list; presets with invalid file names; the config path box applying changes on every keystroke and forgetting a changed folder after restart; tray tooltip not updating with the visibility state; Cancel in the border dialog not reverting the color; crosshair stuck when the gamepad is unplugged while a button is held; crashes on startup from a damaged config or wrong field types (values are now corrected automatically and files are written atomically); changing language or centering also writing unsaved changes to disk; auto topmost on fullscreen never actually worked; Windows assumed a fullscreen app was running while the crosshair was shown and suppressed notifications; opacity or image scale values such as 0.57 dropped by 0.01 when a loaded preset was edited and saved; creating a preset whose name differed only in case (e.g. `Default`) overwrote the existing one
- Note: the position format has changed and older versions can't read the new configs; back up `%APPDATA%/CrosshairApp/` before going back to an older version

### v3.2.0
- New: "Start minimized to tray" option, next to "Minimize to system tray" — when enabled, the app skips showing the main window on launch and goes straight to the tray
- "Button toggle crosshair" now supports more trigger buttons: besides right-click, you can pick mouse side buttons 1/2 (back/forward), or a gamepad button (A/B/X/Y, LB/RB, LT/RT, Back/Start, L3/R3, D-pad)
- Gamepad buttons are detected via XInput polling; mouse side buttons reuse the existing global mouse hook — both work with all three modes (click-to-toggle / hold-to-show / hold-to-hide)

### v3.1.0
- New: "Hold right-click to toggle" mode — alongside the existing click-to-toggle, you can now choose "Hold to show" or "Hold to hide"
- Removed the popup that used to appear when enabling the right-click toggle option
- Fixed a real crash: holding right-click in "Hold to show" mode could crash the app (the mouse hook was being reinstalled on every press while the button was held, triggering a runaway loop)
- Hollow cross: removed the separate Line Length / Line Thickness sliders — hollow cross shapes now use the main Size / Thickness sliders instead
- More vertical spacing between the hollow-cross sliders so they're not cramped together
- Thickness slider now supports decimals (0.1 increments)
- Fixed: typing a value directly into the entry box next to a slider (Size, Thickness, Opacity, Image Scale, Center Gap, Center Dot Size) didn't apply — it now commits on Enter/blur, with range clamping and invalid-input recovery
- Fixed missing English translations for "Hollow Cross Settings", "Center Dot Size", and "Center Gap"
- Fixed several labels (Center Dot Size, Background Opacity, Select/Clear Background buttons) not refreshing when switching language
- Fixed deleting a preset occasionally showing a false "delete failed" error even though it succeeded
- Fixed the build script's UPX compression step silently failing (WinError 2) due to a relative-path issue

### v3.0.0
- **Control opacity slider**: a new slider next to "Background Opacity" adjusts the background transparency of all cards / input fields / buttons at once, while the text stays fully opaque
- Background-image crop selection no longer shrinks when dragged to the image edge — it keeps its size instead
- Shape dropdown options are now localized (they follow the language instead of showing raw variable names)
- Completed English localization for the Hotkey, Position, Save Current Config, and Theme labels
- App branding unified: Chinese title/window title is **小林の准星**, English title/window title is **Roland's Crosshair**
- App icon now uses the high-resolution icon from `FAV/favicon_1024.png`
- Fixed: switching presets didn't re-apply that preset's hotkey until you re-set it manually
- The app now remembers the last-used preset and language and restores them on next launch (previously always reopened on the default preset, silently dropping any hotkey saved in another preset)

### v2.0.0 (2026-01-18)
- Global right-click toggle for the crosshair (low-level mouse hook)
- Clear-hotkey button
- Full English translation — main UI and border settings dialog both support CN/EN switching
- Fixed global-hook memory management and crash-on-exit issues
- Crosshair can be toggled even when the app is out of focus
- Auto topmost on fullscreen

### v1.1.1 (2025-12-17)
- Crosshair size range extended to 1–100px (was 5px minimum)
- Rendering optimization, lower CPU usage
- Fixed slider precision and config export issues

### v1.1.0 (2025-12-17)
- Drag positioning system — drag the crosshair anywhere
- Position memory — survives hide/show
- Dynamic window-flag toggling for click-through vs. draggable

### v1.0.1 (2025-12-16)
- First release: 8 crosshair shapes + config system + bilingual UI

## Author

**林晓CCC** — Bilibili: https://space.bilibili.com/622769073

MIT License.
