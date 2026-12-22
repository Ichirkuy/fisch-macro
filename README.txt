FISCH MACRO - quick guide
=========================

START
  1. Open Fisch and stand at a fishing spot (facing the water).
  2. Run FischMacro.exe and pick your rod in the Rod box.
  3. Press F8 (or the Start button). The macro switches to Roblox by itself.
     F8 again stops it.

WHAT IT DOES ON ITS OWN
  - Equips your rod from hotbar slot 1 if it isn't in hand (Settings: slot picker).
  - Casts with a quick click (no waiting for the power bar), recasts the moment
    a fish is caught.
  - Finds the reel on screen by itself (no calibration needed) and keeps the fish
    inside the bar. OVERDRIVE takes over for tiny bars / very fast fish.
  - Pauses (and lets go of the mouse) whenever Roblox isn't the active window,
    so it never clicks or types into anything else. Click back into Roblox to
    continue.

SHAKE MODE
  Mouse (safe) - recommended. Presses no keys at all. If your rod shows a shake
                 button, capture it once under Calibration -> Shake button and
                 the macro will click only that.
  Navigation   - the old "\ + Enter" method. Only presses Enter on a highlighted
                 button in the middle of the screen, never on menus.

GOALS TAB
  "Fish until..." a fish / mutation / relic, a catch count or a time limit.
  Catches are read from the "You just caught a ..." message and saved to
  catch_log.csv as e.g.  Stringed Grouper  42 kg  (1/17)

SETTINGS WORTH KNOWING
  Cast hold     0.3 s = fastest reliable cast. Raise to ~1.0 s if you want
                "Great!/Perfect" casts back.
  Shake timeout how long to wait for a bite before recasting.

OVERNIGHT / AFK
  - Stand at your spot facing the water, rod in hand, then press F8 and leave the PC.
  - While it runs, the PC and screen are kept awake (no sleep / screen-off).
  - If a popup steals focus while you're away (1 min without mouse/keyboard), it
    switches back to Roblox by itself.
  - A rare error is logged and fishing carries on; casts that get no bite make it
    re-check the line, rod and cursor.
  - It STOPS (with a beep) if Roblox shows "Disconnected", or if no fish was
    caught for 15 minutes - so it never clicks blindly all night.
  - Every 30 minutes the log gets a "Summary: N catches ..." line.
  - Don't lock the PC (Win+L): Windows blocks all input on the lock screen.

SERVER HOP (Server hop tab)
  Tick the event(s) you want (Aurora Borealis, Mutation Surge, Shiny Surge, a
  weather, Night...) or type one, then press Start hopping (F8 stops it).
  For every server it: closes Roblox, joins a random public server it has never
  joined before (Roblox's own join link; visited servers are remembered for 6 hours
  in hop_visited.json), presses a key on Fisch's "press any key" title screen, and
  checks the server - about 25-30 s per server. When one matches, it stops in that
  server and beeps. The log lists what each server had.
  - Ornament Rush: read from the quest list (top left) - while it runs it has its
    own entry there with the ornament locations. Keep the quest list open.
    (The Fischmas quest "Assist with an Ornament Rush" alone doesn't count.)
  - Weather, server modifiers, time and season are always readable (icons).
  - Hunts/spawns (Megalodon, Great White Shark, Lucky Pool...) are only caught if
    they're announced while it watches a server ("Seconds to watch each server").
  - You spawn at the island's spawn point - walk to your spot before fishing.
  - It takes the mouse for a few seconds per server; leave the PC alone meanwhile.

IF SOMETHING GOES WRONG
  Look at macro_log.txt - every reel logs how long it lasted and why it ended.
  Short or failed reels save a picture in the diagnostics folder.
  Roblox kicks you after 20 minutes idle - reconnect, then press F8 again.
