# 🗂️ Desktop Panel

A fast, keyboard-driven desktop launcher for Windows — inspired by Linux's Rofi.  
Press **Win+Space**, type to filter, hit Enter. That's it.

![Demo placeholder](screenshots/panel.png)

---

## ✨ Features

### Core
- **Win+Space** to open/close instantly from anywhere
- Fuzzy search across your Desktop folders in real time
- Usage-based sorting — files you open more float to the top
- Animated glide highlight, smooth scroll
- List view and Grid (card) view — toggle with **Ctrl+G**
- System tray icon with Windows autostart toggle

### Images & GIFs
- Built-in image viewer — open images without leaving the panel
- Navigate between images with **← →** arrow keys
- Full GIF support — plays animated GIFs natively
- Panel reopens at the exact file you were on when you close the viewer

### Videos
- Right-click any video → **"Add to Queue"**
- A **▶ Open** button appears in the top bar showing queue count
- Sends the full queue to VLC in one shot
- Panel waits for VLC to close, then reopens at the last video in the queue
- Right-click a queued video → **"Remove from Queue"**

### Music
- Click any audio file → floating **Mini Player** appears in the corner
- Reads album art from ID3 / FLAC tags automatically
- Shows folder name as artist
- Controls: play/pause, previous, next, seek bar, volume
- Auto-advances to next track when song ends
- Keyboard: **Space** play/pause, **← →** tracks, **↑ ↓** volume
- Drag to reposition, double-click to collapse
- Panel stays open while music plays

### Supported formats
| Type   | Formats |
|--------|---------|
| Image  | jpg, jpeg, png, webp, bmp, tif, tiff, gif |
| Video  | mp4, mkv, avi, mov, wmv, webm, m4v, flv, mpg, mpeg, mts, 3gp, ts |
| Audio  | mp3, flac, ogg, wav, aac, m4a, wma, opus, aiff, ape |

---

## ⌨️ Keyboard Shortcuts

| Key | Action |
|-----|--------|
| Win+Space | Open / close panel |
| ↑ ↓ | Navigate items |
| Enter | Open selected item |
| Backspace | Go up one folder |
| Ctrl+G | Toggle list / grid view |
| Escape | Close panel |

---

## 🚀 Getting Started

### Option A — Download the EXE (easiest)
1. Go to [Releases](../../releases) and download `DesktopPanel.exe`
2. Run it — on first launch it will automatically install the required libraries (internet connection needed, one time only)
3. A setup window will appear showing progress; when it finishes the panel starts
4. Press **Win+Space** to open the panel

> VLC is recommended for the video queue feature. Download from [videolan.org](https://www.videolan.org/)

### Option B — Run from source
```bash
pip install PySide6
python desktop_panel.py
```

---

## 🔧 Configuration

Open `desktop_panel.py` in a text editor and find the config block near the top:

```python
ROOTS = [os.path.expanduser("~/Desktop")]   # folders to index
PANEL_SIZE = (620, 358)                     # panel width × height
VIEW_GRID = False                           # True = card view by default
GLIDE_MS = 0                               # selection animation speed (0 = instant)
WHEEL_PX = 80                              # scroll speed
```

---

## 🏗️ Build EXE yourself

You need Python installed. Then:

```
double-click build_exe.bat
```

The script will:
1. Create an isolated virtual environment (`.venv_build`)
2. Install PyInstaller + PySide6
3. Compile `DesktopPanel.exe` into the `dist/` folder

---

## 📋 Requirements

- Windows 10 / 11
- Internet connection on first launch (for auto-install)
- VLC (optional, for video queue)

---

## 📄 License

MIT — free to use, modify and distribute. Credit appreciated but not required.

---

## 🙏 Credits

Built by **mrcoffeee124**  
Inspired by [Rofi](https://github.com/davatorium/rofi) (Linux launcher)
