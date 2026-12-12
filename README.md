# Desktop Cat 🐈‍⬛

A little tuxedo cat that lives on your Windows desktop. It walks along the top of your taskbar, runs, jumps, sits, grooms, plays with its toy mouse, stretches, naps on the taskbar, and chases your mouse cursor. It also climbs up onto your open windows and wanders along their title bars.

The cat floats above every app with a transparent background. It has no window and no taskbar button, it never takes keyboard focus, and clicks pass straight through to whatever is underneath, except when you click on the cat itself.

## Start it
1. Install **Python 3.9 or newer** from https://www.python.org/downloads/ and tick **"Add Python to PATH"** during setup.
2. Unzip this folder anywhere, for example `Documents\DesktopCat`.
3. Double-click **run_cat.bat**. The first launch installs PySide6, which takes about a minute. After that the cat drops in from the top of the screen.

Optional: run **build_exe.bat** to make a standalone `dist\DesktopCat.exe` that runs without Python.

## Playing with the cat
| Action | What happens |
|---|---|
| Click the cat | It hops, meows, and sometimes plays |
| Double-click | It sits and purrs, with hearts |
| Drag | Picks it up. Let go to drop it, or flick to toss it |
| Wiggle the cursor near it | It may chase the cursor and pounce, or jump up at it if it's above |
| Leave the mouse alone for ~90 s | It curls up and naps on the taskbar |
| Drag a window it's standing on | It rides along. Close, minimise or cover that window and it drops down |
| Click a sleeping cat | It wakes up and stretches |
| Right-click the cat, or the tray icon | Menu |

## Exploring your windows
Now and then the cat picks an open window and gets onto its top edge. It jumps straight up if the window is low enough, or climbs the side edge if it's tall. Once up, it walks, sits or naps there, and jumps or walks off the edge to get back down. If it falls past a window, it can land on that window's top.

Maximised and fullscreen windows are ignored, so it won't sit on top of a game or a video. Window edges hidden behind other windows don't count either. You can switch this off with **Explore windows** in the menu.

The cat has an energy level. Running and playing make it tired, and a tired cat naps more often.

## Menu (tray icon near the clock, or right-click the cat)
- **Size**: Small, Medium, or Large
- **Call the cat**: it appears at your cursor. Double-clicking the tray icon does the same.
- **Sleep / Wake up**
- **Pause**: freezes it in place
- **Chase the cursor**: turn cursor chasing on or off
- **Explore windows**: turn window climbing on or off
- **Start with Windows**
- **Quit**

Settings are remembered between launches.

## Files
- `desktop_cat.py`: the app
- `cat_assets/`: animation frames cut from the sprite sheet, plus `frames.json` and `anchors.json`
- `sprite_sheet.webp`: the source sprite sheet (10 columns x 8 rows: idle, walk, run, sit, sleep, jump, play, stretch)
- `extract_sprites.py`: re-cuts the sheet into `cat_assets/` (`python extract_sprites.py sprite_sheet.webp`; needs numpy, scipy and Pillow)
- `cat.ico`: icon
