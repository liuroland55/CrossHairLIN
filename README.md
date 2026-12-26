# Roland's Crosshair

English | [中文](README_CN.md)

## How to use

1. Grab the exe from [Releases](https://github.com/liuroland55/CrossHairLIN/releases), double-click it, and the crosshair's there
2. Pick a shape -> tweak size and color -> "Save Current Config"
3. Run the game in **borderless windowed** mode. Exclusive fullscreen usually won't show it

Game covering the crosshair? Tick "Auto topmost on fullscreen".

## What it does

- 8 styles, custom image included
- Movable
- Show/hide with a hotkey, right-click, mouse side buttons, or a gamepad
- One crosshair per game: swaps when you're in, swaps back when you're out
- Crosshair share codes
- Multi-monitor support
- Hides in the tray, Chinese/English, light/dark

## Note

- Settings live in `%APPDATA%/CrosshairApp/`. Older versions can't read 4.0 settings

## Run from source

```bash
git clone https://github.com/liuroland55/CrossHairLIN.git
cd CrossHairLIN
pip install -r requirements.txt
python crosshair_pyside6.py
```

By **林晓CCC**, [Bilibili](https://space.bilibili.com/622769073)

Come hang out. MIT License, do whatever.
