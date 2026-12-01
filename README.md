# Chaos Champion

*Made by Alex Carlton.*

A Path of Exile 2 crafting stopper. You keep spamming Chaos Orbs as normal.
Chaos Champion reads the item tooltip off the screen after every click. When
a modifier you picked (from poe2db) rolls at the tier you want, it **pauses
your left clicks into the game** until you dismiss its alert. That way you
can't roll over the modifier you were looking for.

It never clicks for you and doesn't read game memory. It looks at the
screen and holds back your own clicks. The only key it ever touches is
Shift, and only if you turn on *Hold Shift for me* (see below).

## Start

Double-click `run.bat`. The first run sets up the Python environment.

## Use

The window has three pages in the sidebar: **Craft** (item class, mods,
targets), **Scanner** (tooltip region, options, what the last scan read) and
**Roll log**. The status and the ARM button sit at the bottom of the
sidebar, so they're visible on every page. The window can't be shrunk
smaller than its contents, so nothing gets cut off.

1. **Item class.** Pick the base type you're crafting on, for example
   *Body Armours (Str)*. The modifier list comes from that class's
   *Modifiers Calc* tab on poe2db and is cached in `data/`. Use
   **Re-download from poe2db** after a patch.
2. **Targets.** Expand a modifier and double-click a tier, for example
   `T3 Vigorous: +(175-189) to maximum Life`. That tier or better becomes a
   target. You can change the accepted tier in the right panel.
   Socketables that add a random mod from their own pool have their own
   sections under Prefixes/Suffixes. They only show for the item classes
   they work on: Katla's Gloom, Kolr's Hunt, Medved's Tending, Thrud's Might,
   Vorana's Carnage, Uhtred's Sidereus and Rotmother's Ducat. If you set
   "Stop when at least N of these…" above 1, it waits for several targets to
   be on the item at once.
3. **Tooltip region.** Click **Select tooltip region**. You get 3 seconds to
   hover the item in game. The screen then freezes so you can drag a box
   around the item's **modifier lines**. Leave out the implicit mods if they
   could match a target. Check that the log on the right lists the mods
   correctly, and use **Test scan** to check again at any time.
4. **ARM**, then spam Chaos Orbs (hold Shift, left-click the item). With
   *Hold Shift for me while armed* on (Scanner → Options), the app holds
   Shift for you, so you only click.

When a target hits, you'll hear the Divine Orb drop sound from your
NeverSink/FilterBlade filter (`PlayAlertSound 6`). A red outline appears
around the matched mod line, and a label styled like a Divine Orb drop pops
up in the centre of the game's monitor, clear of your mouse. Left clicks into PoE2 stay
blocked until you click:

* **Done**: unlocks the game and disarms the scanner.
* **Keep rolling**: unlocks the game and stays armed. A Chaos Orb only
  replaces one mod, so the hit is probably still on the item; it won't stop
  you again for that mod *while it stays on the item*. Once a Chaos Orb
  removes it, rolling it again counts as a new hit.

Left and right clicks *on the game window* are blocked. Your keyboard and
clicks on other windows still work. Closing the app removes the block.

Only the tooltip's **lowest section that contains mods** is checked (the
tooltip is split into sections by thin gold lines), because that's where
rolled mods are. Rune/augment lines, base stats and implicits above it are
ignored, and so is text-only stuff below it, like a jewel's "Place into an
allocated Jewel Socket..." or an amulet's flavour text. Holding Alt for tier
ranges is fine.

If your region cuts through the tooltip, the Scanner page and the sidebar
warn you; select the region again with some margin around the whole tooltip.

### Safety gate

With *Safety gate* on (the default), each click into the game holds back the
next left or right click until that roll has been read. A right click counts
as applying an orb when it lands on or next to the item; right-clicking an
orb in your stash doesn't hold anything up. It's usually 150–300 ms, so this
won't slow normal spamming much. It means you can't roll past a good item
before the scanner has seen it. If the tooltip doesn't change, for example
because you clicked something else, the gate opens after the "wait for
tooltip update" time.

### Hold Shift for me

When this option is on, the app holds Shift down while you're armed, so
the orb stays on your cursor. To keep it from getting in your way:

* It only holds Shift while **PoE2 is the active window**. Switch to anything
  else (this app, Discord, a browser) and it lets go, so your typing isn't
  affected.
* It lets go **the moment a target hits**, while the popup is up, when you
  disarm, and when the app closes (even if it crashes).
* If you press and release Shift yourself, it presses it again.

The sidebar shows "⇧ Holding Shift for you" while it's active.

### Roll log

The **Roll log** page lists every roll as text, newest at the bottom, with
hits in red. It follows new rolls live unless you've scrolled up.

* **Search:** type words like `spirit t1`, `hit` or `fire resistance`. Only
  rolls containing *all* the words are shown, with the matches highlighted.
  Enter / Shift+Enter (or the arrow buttons) jump between matches, and Esc
  clears the search.
* **Session:** look back at earlier sessions. **Hits only** and **Raw OCR
  text** filter or expand the list.
* Each session is saved as `data/logs/<date_time>/rolls.csv`. **Open folder**
  opens it.

## Tips and limits

* For speed, make the tooltip region just cover the modifier lines. Each
  read takes longer the more screen area it covers.

* Run the game in **Windowed Fullscreen** or **Windowed**. Exclusive
  fullscreen can't be captured and hides the alert.
* If you run PoE2 as administrator, run Chaos Champion as administrator too.
  Otherwise Windows won't let it block clicks into the game.
* Tiers come from the rolled numbers. Stats that add together can confuse
  this. For example, flat life from a hybrid prefix plus a life prefix shows
  as one summed line. When a target mod's numbers don't fit any single tier,
  it's marked `T?`. To be safe, it **always stops the roll** so you can check
  the item yourself.
* **Catalyst quality** is taken into account. If the tooltip shows a line
  like `Quality (Caster Modifiers): +40%`, the numbers on caster-tagged mods
  are boosted, rounded down (a T1 `+3 to Level of all Spell Skills` shows
  `+3` at 20% and `+4` at 40%). Their tiers are judged against the boosted
  ranges and marked with a `q` (e.g. `T1q`). Plain `Quality: +20%` on
  weapons and armour only changes base stats, so it's ignored.
* OCR uses Windows' built-in English text recognition. If scans come back
  empty, add *English (United States)* under Windows Settings → Language.
* Change the sound volume with the slider. Use **Test** to preview it.

## Sharing it

`build.bat` compiles the app with Nuitka into a single native
`dist\ChaosChampion.exe` (Python turned into C, no source or docstrings
inside), with the author details in its file properties. It needs
Visual Studio's C++ build tools. Ship the exe with `packaging\READ ME.txt`;
`dist\ChaosChampion-v1.4.3.zip` is that pair, ready to send.

The packaged exe keeps settings and logs in `%LOCALAPPDATA%\ChaosChampion`,
and downloads the Divine sound from FilterBlade on first use (it isn't
bundled). `ChaosChampion.exe --selftest` checks OCR and writes the result to
`selftest.txt` in that folder.

To change the name on the tag, edit `MADE_BY` in `app.py` and the
`--company-name` / `--copyright` lines in `build.bat`, then rebuild.
