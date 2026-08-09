# PEF-Video-Tool

Python Video Recorder for PEF-Fall-Detector

A desktop tool (built for Windows, runs on macOS/Linux too) for recording
short clips from a connected USB camera, reviewing them before saving, and
organizing them into folders by name.

This tool was built to record videos for the research paper "A Physics-Informed Edge Framework for Explainable Markerless Fall Detection Using MediaPipe Landmarks" being developed at ULACIT

## Features

- Live preview of the connected USB camera.
- **Record** / **Stop** buttons to capture a clip.
- **Video seconds** field auto-stops recording after the given number of seconds.
- After stopping, the clip plays back in an embedded viewer so you can review
  it before deciding to keep it, with a progress bar (current / total time)
  plus **Play/Pause** and **Reset** buttons, and a draggable seek bar.
- **File name** field accepts a relative path (e.g. `bathroom/video-1`); the
  `.mp4` extension is added automatically and any missing folders (e.g.
  `bathroom/`) are created automatically under the output folder.
- **Save** writes the file; **Discard** throws the clip away and returns to
  the live preview.

## How it works

The app is a single [PySide6](https://doc.qt.io/qtforpython/) window
([pef_video_tool/main_window.py](pef_video_tool/main_window.py)) driven by
one `QTimer` that ticks roughly every 33ms (~30 FPS). What that tick does
depends on which of three states the app is in:

| State       | What the timer tick does                                                                 |
| ----------- | ----------------------------------------------------------------------------------------- |
| `IDLE`      | Reads a frame from the camera (`cv2.VideoCapture`) and displays it.                       |
| `RECORDING` | Reads a frame, writes it to a temp `.mp4` via `cv2.VideoWriter`, and displays it.          |
| `REVIEW`    | Reads a frame from the recorded temp file and displays it (unless playback is paused).    |

Step by step:

1. **Capture** — On launch, [`open_camera()`](pef_video_tool/main_window.py)
   opens the selected camera index with OpenCV (DirectShow backend on
   Windows, default backend elsewhere) and reads its native resolution/FPS.
2. **Record** — Clicking **Record** validates the **Video seconds** field,
   opens a `cv2.VideoWriter` pointed at a temp file in the OS temp directory
   (`mp4v` codec), and switches state to `RECORDING`. Every tick writes the
   current camera frame to that file. The recording auto-stops once the
   elapsed time reaches **Video seconds**, or immediately when **Stop** is
   clicked.
3. **Review** — Stopping releases the writer and opens the temp file with a
   second `cv2.VideoCapture` for playback, switching state to `REVIEW`. The
   video auto-plays and loops; the **Play/Pause**, **Reset**, and seek-bar
   controls all operate on this playback capture without touching the camera.
4. **Save** — Clicking **Save** takes the **File name** field (e.g.
   `bathroom/video-1`), forces a `.mp4` extension, resolves it under
   **Output folder**, creates any missing parent folders
   (`Path.mkdir(parents=True, exist_ok=True)`), and moves the temp file to
   that destination. If a file already exists there, you're asked to confirm
   the overwrite. **Discard** instead deletes the temp file and returns to
   `IDLE` without saving.

The camera is only actively read from during `IDLE`/`RECORDING`; during
`REVIEW` it's left untouched so the live feed resumes instantly after you
Save or Discard.

## Requirements

- Python 3.11 (developed and tested with `Python 3.11.15`)
- A connected USB camera
- Windows (primary target platform; the capture backend also runs on
  macOS/Linux for development, but is tuned for Windows via DirectShow)

## Setup guide

These steps take you from a fresh clone to a running app.

### 1. Clone the repository

```bash
git clone https://github.com/<your-org>/PEF-Video-Tool.git
cd PEF-Video-Tool
```

### 2. Create a virtual environment

**macOS / Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
```

**Windows (PowerShell):**

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

**Windows (cmd.exe):**

```cmd
python -m venv venv
venv\Scripts\activate.bat
```

Once activated, your prompt is prefixed with `(venv)`, e.g.:

```
(venv) juanzamora@Juans-MacBook-Pro PEF-Video-Tool %
```

Confirm you're running a supported Python version:

```bash
python -V
# Python 3.11.15
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

This installs [`opencv-python`](https://pypi.org/project/opencv-python/) (USB
camera capture + video encode/decode) and
[`PySide6`](https://pypi.org/project/PySide6/) (the GUI).

### 4. Run the tool

```bash
python main.py
```

The main window opens with a live camera preview. See **Usage** below for
recording a clip.

### 5. Deactivate when done

```bash
deactivate
```

## Usage

1. Launch the app; the live camera feed appears in the preview window.
2. Set **Video seconds** (how long the recording should last before it
   auto-stops) and, optionally, the **Output folder**.
3. Click **Record** to start capturing. Click **Stop** at any time, or let it
   auto-stop when the configured number of seconds elapses.
4. The recorded clip plays back on loop in the same viewer. Use **Play/Pause**
   to control playback, drag the progress bar to scrub to a specific point,
   or click **Reset** to jump back to the start and replay — review it before
   deciding what to do next.
5. Enter a **File name**, e.g. `bathroom/video-1` (subfolders are created
   automatically if they don't exist), then click **Save** to write
   `bathroom/video-1.mp4` into the output folder. Click **Discard** instead to
   drop the clip and return to the live preview.
