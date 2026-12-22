# Android Macro Creator

A cross-platform (Linux & Windows) Python + Tkinter desktop application to automate repetitive farming in Android games via **ADB** with optional **scrcpy + FFmpeg** low-latency hardware streaming (~30 FPS video and ~10–30 ms touch injection).

## Features

- **Ultra-Low-Latency Streaming & Touch Control (Linux & Windows)**
  - **Primary Engine (`scrcpy-server` + `ffmpeg`)**: Automatically pushes `scrcpy-server` over ADB (auto-detecting any scrcpy 2.x–5.x version), streams hardware-encoded H.264 video at up to 30 FPS directly inside Tkinter (with seamless portrait/landscape rotation), and injects taps, swipes, and key events over scrcpy's persistent binary control socket (~10–30 ms latency).
  - **Automatic Pure-ADB Fallback**: If `scrcpy` or `ffmpeg` is not installed, seamlessly falls back to pure ADB (`adb exec-out screencap` + `adb shell input`).
  - Automatically discovers `adb`, `scrcpy-server`, and `ffmpeg` on `PATH` and common installation directories on both Linux and Windows.
- **Automatic Waiting-for-Device Screen**
  - Detects when ADB is missing, no device is plugged in, a device is `unauthorized` (waiting for you to tap **Allow** on the phone), or `offline`.
  - Displays a step-by-step USB Debugging setup guide and automatically opens the workspace as soon as an authorized phone connects.
- **Tab 1 — Create Macros (Two Modes)**
  1. **Live Recorder**: Click or drag directly on the live phone preview in Tkinter. Every touch is sent live to your Android device while recording coordinates and exact delays between actions. Edit labels, delays, reorder, or test individual steps before saving.
  2. **Scripted Builder (Screen Match, If / Else, If Held & While Loops)**: Capture reference screenshots from your phone, click the target tap location, optionally draw a custom Match Region (ROI), adjust the similarity threshold, test similarity live against the current phone screen, and structure logic with:
     - **Wait & Tap**: Waits for a matching screen and taps the chosen target.
     - **If / Else** & **If Held**: Conditional branches supporting both instant matching and **Hold (s)** duration (either verifying a reference screen stays matched continuously for N seconds, or **Screen Unchanged / Static** mode to detect when animations stop at the end of a battle).
     - **If OCR Region**: Reads text or numbers from a custom drawn screen region (ROI), parses numbers (including `50,000`, `12.5K`, `1.2M`) or compares strings (`contains`, `equals`, etc.), and branches into `IF` / `ELSE` — with a **Test OCR Live** button right in the editor.
     - **While Loop**: Enters when its condition matches (like an `If`), executes its loop body, and re-checks the condition at the end to repeat or continue to the next step (with optional max-iteration cap and hold duration).
     - **Stop Macro**: Cleanly stops the entire macro (including infinite or remaining loops) and marks the run **Completed** — ideal inside an **If OCR** branch to stop farming automatically once a target score is reached.
- **Tab 2 — Run Macros**
  - Left side: Saved macro list with **Infinite Loop (`∞`)** or **Repeat N times** controls.
  - Right side: Live phone screen preview (with optional Last Tap / Next Tap overlays) and a bottom **Timeline Bar** displaying **Last Tap**, live match/wait progress, **Next Tap**, and **Pause / Resume** + **Stop** buttons.

---

## Quick Start (Plug-and-Play Releases)

Download the latest standalone binary from [GitHub Releases](https://github.com/gcpadua/AndroidMacroCreator/releases) — **no Python, ADB, scrcpy, or FFmpeg installation required**:

- **Windows**: Download `AndroidMacroCreator-<version>-windows-x64.exe` and double-click it.
- **Linux**: Download `AndroidMacroCreator-<version>-linux-x86_64.AppImage`, make it executable (`chmod +x AndroidMacroCreator-*.AppImage`), and run it.

Every release build bundles:
- **ADB** (`adb.exe` + USB DLLs on Windows / `adb` on Linux)
- **`scrcpy-server`** (hardware H.264 streaming & instant binary touch control)
- **Built-in FFmpeg H.264 decoder (`PyAV` / `libavcodec`)** in-process (zero external `ffmpeg` binary required)
- **Built-in OCR engine (`RapidOCR` / ONNX PP-OCRv4)** in-process for **If OCR Region** (zero external `tesseract` required; falls back to system `tesseract` when running from source)

---

## Requirements (Running from Source)

- **Python 3.10+** (with Tkinter enabled)
- **ADB** (Android Platform Tools)
- **scrcpy** (provides `scrcpy-server`) and **PyAV** (`pip install av`) or **FFmpeg** — *strongly recommended* for low-latency (~30 FPS) streaming and instant touch injection (automatic pure-ADB fallback works without them)
- Python packages:
  - `Pillow`
  - `numpy`
  - `av` *(optional when running from source if `ffmpeg` CLI is installed; bundled in release builds)*

---

## Installation

### 1. Install ADB, scrcpy, and FFmpeg

- **Linux (Debian / Ubuntu):**
  ```bash
  sudo apt install adb scrcpy ffmpeg python3-tk
  ```
- **Linux (Arch / CachyOS):**
  ```bash
  sudo pacman -S android-tools scrcpy ffmpeg tk
  ```
- **Windows:**
  1. Download the official [scrcpy Windows release](https://github.com/Genymobile/scrcpy/releases) (it bundles `adb.exe`, `scrcpy.exe`, and `scrcpy-server` together!) and extract it to e.g. `C:\scrcpy` (or add it to your `PATH`).
  2. Download [FFmpeg for Windows](https://www.gyan.dev/ffmpeg/builds/) and add its `bin` folder (containing `ffmpeg.exe`) to your `PATH` (or place `ffmpeg.exe` in `C:\ffmpeg\bin\`).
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

In the top bar you will see a green **`● scrcpy H.264 (30 FPS)`** badge when low-latency mode is active, or an amber **`● ADB Fallback`** badge if running without `scrcpy`/`ffmpeg`.

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## Building Standalone Plug-and-Play Binaries

Pre-built **Windows (`.exe`)** and **Linux (`AppImage`)** binaries (including bundled **ADB**, **`scrcpy-server`**, and in-process **PyAV / FFmpeg H.264** decoding) are automatically published on the [GitHub Releases](https://github.com/gcpadua/AndroidMacroCreator/releases) page whenever a new version tag (`v*`) is pushed.

During build, [`scripts/fetch_vendor.py`](scripts/fetch_vendor.py) automatically downloads pinned official `Genymobile/scrcpy` binaries (`adb` + `scrcpy-server`) into `vendor/<platform>/` (ignored by Git so the repository stays lightweight) and bundles them alongside `PyAV`.

### Build Windows `.exe` Locally

```powershell
.\scripts\build_windows.ps1
```

Or manually:

```bash
pip install -r requirements-build.txt
python scripts/build_windows.py --clean
```

Output: `dist/AndroidMacroCreator-<version>-windows-x64.exe`

*(When running the packaged `.exe`, `config.json` and `macros/` are persisted in `%APPDATA%\AndroidMacroCreator`.)*

### Build Linux `AppImage` Locally

```bash
pip install -r requirements-build.txt
./scripts/build_linux_appimage.sh
```

Output: `dist/AndroidMacroCreator-<version>-linux-x86_64.AppImage`

*(When running the packaged `AppImage`, `config.json` and `macros/` are persisted in `~/.local/share/AndroidMacroCreator`.)*

### Automated GitHub Releases

To publish a new version automatically:

1. Bump `__version__` in `src/__init__.py` and commit your changes.
2. Tag and push the release:
   ```bash
   git tag v1.1.0
   git push origin main --tags
   ```
3. GitHub Actions ([`.github/workflows/release.yml`](.github/workflows/release.yml)) will automatically run the test suite, build both the Windows `.exe` and Linux `.AppImage`, generate `SHA256SUMS.txt`, and create a GitHub Release with all artifacts attached.

You can also trigger a manual build anytime via **Actions → Build & Release → Run workflow**.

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
│   │   ├── scrcpy.py            # Low-latency scrcpy-server H.264 stream & binary touch socket
│   │   └── stream.py            # ScreenStream (scrcpy + ADB fallback) & async InputDispatcher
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
│       ├── app.py               # Main application window, device monitor, 30 FPS UI loop
│       └── widgets/
│           ├── screen_canvas.py # Flicker-free aspect-ratio phone canvas (tap/swipe/ROI/overlays)
│           └── timeline_bar.py  # Last Tap / Progress / Next Tap + Pause & Stop bar
└── tests/                       # Automated unit test suite
```
