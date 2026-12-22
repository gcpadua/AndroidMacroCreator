# Android Macro Creator

A cross-platform (Linux & Windows) Python + Tkinter desktop application to automate repetitive farming in Android games via **ADB** — no `scrcpy` or root access required.

## Features

- **Pure ADB Integration (Linux & Windows)**
  - Streams your phone screen via `adb exec-out screencap` (automatically benchmarking raw framebuffer vs. PNG per device for fastest refresh, with automatic fallback).
  - Sends taps, swipes, and key events over standard ADB (`adb shell input`).
  - Automatically discovers `adb` / `adb.exe` on `PATH` and common Android SDK folders, or lets you pick a custom `adb` executable path.
- **Automatic Waiting-for-Device Screen**
  - Detects when ADB is missing, no device is plugged in, a device is `unauthorized` (waiting for you to tap **Allow** on the phone), or `offline`.
  - Displays a step-by-step USB Debugging setup guide and automatically opens the workspace as soon as an authorized phone connects.
- **Tab 1 — Create Macros (Two Modes)**
  1. **Live Recorder**: Click or drag directly on the live phone preview in Tkinter. Every touch is sent live to your Android device while recording coordinates and exact delays between actions. Edit labels, delays, reorder, or test individual steps before saving.
  2. **Scripted Builder (Screen Match & If-Else)**: Capture reference screenshots from your phone, click the target tap location, optionally draw a custom Match Region (ROI), adjust the similarity threshold, test similarity live against the current phone screen, and add **If / Else** conditional branches for popups or buttons that do not appear every run.
- **Tab 2 — Run Macros**
  - Left side: Saved macro list with **Infinite Loop (`∞`)** or **Repeat N times** controls.
  - Right side: Live phone screen preview (with optional Last Tap / Next Tap overlays) and a bottom **Timeline Bar** displaying **Last Tap**, live match/wait progress, **Next Tap**, and **Pause / Resume** + **Stop** buttons.

---

## Requirements

- **Python 3.10+** (with Tkinter enabled)
- **ADB** (Android Platform Tools)
- Python packages:
  - `Pillow`
  - `numpy`

---

## Installation

### 1. Install ADB

- **Linux (Debian / Ubuntu):**
  ```bash
  sudo apt install adb python3-tk
  ```
- **Linux (Arch / CachyOS):**
  ```bash
  sudo pacman -S android-tools tk
  ```
- **Windows:**
  1. Download [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools) and extract it (e.g. `C:\platform-tools`).
  2. Add that folder to your system `PATH` (or select `adb.exe` using the **Browse ADB Executable...** button inside the app).
  3. Install your phone manufacturer's USB driver if Windows does not recognize the device.

### 2. Install Python Dependencies

```bash
pip install -r requirements.txt
```

*(On Arch/CachyOS or system-managed Python environments, you can alternatively install `python-pillow` and `python-numpy` via your package manager or use a virtual environment `python -m venv .venv`.)*

---

## Running the App

```bash
python main.py
```

*(On Linux, use `python3 main.py` if `python` is not aliased.)*

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## Project Structure

```text
AndroidMacroCreator/
├── main.py                      # Application entry point
├── requirements.txt             # Python dependencies (Pillow, numpy)
├── src/
│   ├── config.py                # Cross-platform config persistence
│   ├── adb/
│   │   ├── client.py            # Cross-platform ADB CLI wrapper & screencap decoders
│   │   └── stream.py            # Background ScreenStream & async InputDispatcher
│   ├── core/
│   │   ├── models.py            # Macro, RecordedStep, ScriptStep (with If-Else), ROI
│   │   ├── matcher.py           # Pure NumPy visual similarity engine (MAD + block SSIM)
│   │   ├── storage.py           # Filesystem storage for macros and reference screenshots
│   │   └── runner.py            # Background execution engine (loops, pause/stop, timeline)
│   └── ui/
│       ├── theme.py             # Dark ttk theme & cross-platform scrolling helpers
│       ├── connection_view.py   # Waiting-for-device screen & step-by-step ADB guide
│       ├── creator_tab.py       # Tab 1: Live Recorder + Scripted If-Else Builder
│       ├── runner_tab.py        # Tab 2: Macro Runner + Live Screen + Timeline Bar
│       ├── app.py               # Main application window & device monitor
│       └── widgets/
│           ├── screen_canvas.py # Aspect-ratio phone canvas (tap/swipe/ROI/overlays)
│           └── timeline_bar.py  # Last Tap / Progress / Next Tap + Pause & Stop bar
└── tests/                       # Automated unit test suite
```
