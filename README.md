# Fisch Macro

A Windows desktop app that fishes for you in the Roblox game **Fisch**: it casts, waits for the bite, keeps the fish inside the reel bar, and casts again. It works only from what is on screen and normal mouse/keyboard input. It doesn't touch the game's memory or files.

## Features

- **Automatic fishing:** finds the reel by itself on the first catch, follows it when it tilts or shifts, and equips the rod if another item is in hand.
- **Per-rod settings** for 288 rods.
- **"Fish until" goals:** stop at a certain fish, mutation, relic, catch count or time.
- **Find fish:** look up where any of 1,836 fish lives, with the best time and bait.
- **Server hop:** joins public servers one after another until one has the event you want (weather, server modifiers, Ornament Rush...).
- **Made for long runs:** keeps the PC awake, recovers from errors, and stops if Roblox disconnects or nothing is caught for 15 minutes.

## Use it

1. **[Download FischMacro.exe](https://github.com/Ichirkuy/fisch-macro/raw/download/FischMacro.exe)** (33 MB) and open it. Nothing to install.
2. In Fisch, stand facing the water with your rod in hotbar slot 1.
3. Press **F8** to start, and **F8** again to stop.

Windows may warn about an unknown publisher, because the app isn't signed. The full guide is in [README.txt](README.txt).

It was built and tested at 2560x1440 on Windows 11. Other screen sizes should calibrate themselves, but they haven't been tested. Ornament Rush detection hasn't been tested on a live event yet.

## Run or build from source

Needs Windows and Python 3.14.

```
pip install -r requirements.txt
python fisch_macro_app.py
```

`build.bat` builds `FischMacro.exe`.

## Credits

The rod, mutation and fish data (`rods.json`, `catch_data.json`, `fish_locations.json`) comes from [Fischipedia](https://fischipedia.org), licensed [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/), and was reformatted for this app.

This is an unofficial fan project, not affiliated with Fisch or Roblox. Check the game's current rules on macros before using it.
