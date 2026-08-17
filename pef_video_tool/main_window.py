from __future__ import annotations

import shutil
import sys
import tempfile
import time
import uuid
from enum import Enum, auto
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QIntValidator, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

DEFAULT_OUTPUT_DIR = Path.cwd() / "recordings"
DEFAULT_FPS = 30.0
TIMER_INTERVAL_MS = 33  # ~30 FPS UI/capture loop
COUNTDOWN_SECONDS = 5
QUALITY_720P = (1280, 720)
QUALITY_1080P = (1920, 1080)


def format_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    return f"{minutes}:{secs:02d}"


class State(Enum):
    IDLE = auto()
    COUNTDOWN = auto()
    RECORDING = auto()
    REVIEW = auto()


class MainWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PEF-Video-Tool")
        self.resize(900, 700)

        self.state = State.IDLE
        self.capture: cv2.VideoCapture | None = None
        self.writer: cv2.VideoWriter | None = None
        self.playback_capture: cv2.VideoCapture | None = None
        self.temp_video_path: Path | None = None
        self.record_start_time: float | None = None
        self.seconds_limit: float = 0.0
        self.frame_w = 640
        self.frame_h = 480
        self.fps = DEFAULT_FPS
        self.supports_1080p = False

        self.is_playing = False
        self.frames_written = 0
        self.playback_total_frames = 0
        self._user_scrubbing = False
        self._resume_after_scrub = False
        self.countdown_remaining = 0

        self._build_ui()
        self.update_controls()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.on_timer)
        self.open_camera(self.camera_index_spin.value())
        self.timer.start(TIMER_INTERVAL_MS)

        self.countdown_timer = QTimer(self)
        self.countdown_timer.timeout.connect(self.on_countdown_tick)

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        self.video_label = QLabel("Connecting to camera…")
        self.video_label.setAlignment(Qt.AlignCenter)
        self.video_label.setMinimumSize(640, 480)
        self.video_label.setStyleSheet("background-color: lightgreen; color: white;")
        layout.addWidget(self.video_label, stretch=1)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        # Playback controls (progress bar + play/pause/reset), used during review
        progress_row = QHBoxLayout()
        self.playback_slider = QSlider(Qt.Horizontal)
        self.playback_slider.setRange(0, 0)
        self.playback_slider.sliderPressed.connect(self.on_slider_pressed)
        self.playback_slider.sliderReleased.connect(self.on_slider_released)
        self.playback_slider.valueChanged.connect(self.on_slider_value_changed)
        progress_row.addWidget(self.playback_slider, stretch=1)
        self.time_label = QLabel("0:00 / 0:00")
        progress_row.addWidget(self.time_label)
        layout.addLayout(progress_row)

        playback_buttons_row = QHBoxLayout()
        self.play_pause_btn = QPushButton("Play")
        self.play_pause_btn.clicked.connect(self.on_play_pause_clicked)
        playback_buttons_row.addWidget(self.play_pause_btn)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.clicked.connect(self.on_reset_clicked)
        playback_buttons_row.addWidget(self.reset_btn)
        playback_buttons_row.addStretch(1)
        layout.addLayout(playback_buttons_row)

        # Camera controls
        camera_row = QHBoxLayout()
        camera_row.addWidget(QLabel("Camera index:"))
        self.camera_index_spin = QSpinBox()
        self.camera_index_spin.setRange(0, 9)
        camera_row.addWidget(self.camera_index_spin)
        self.reconnect_btn = QPushButton("Reconnect Camera")
        self.reconnect_btn.clicked.connect(self.on_reconnect_clicked)
        camera_row.addWidget(self.reconnect_btn)
        camera_row.addStretch(1)
        layout.addLayout(camera_row)

        # Recording quality
        quality_row = QHBoxLayout()
        quality_row.addWidget(QLabel("Recording quality:"))
        self.quality_720_radio = QRadioButton("720p")
        self.quality_1080_radio = QRadioButton("1080p")
        self.quality_720_radio.setChecked(True)
        self.quality_group = QButtonGroup(self)
        self.quality_group.addButton(self.quality_720_radio)
        self.quality_group.addButton(self.quality_1080_radio)
        quality_row.addWidget(self.quality_720_radio)
        quality_row.addWidget(self.quality_1080_radio)
        quality_row.addStretch(1)
        layout.addLayout(quality_row)
        self.quality_720_radio.toggled.connect(self.on_quality_changed)
        self.quality_1080_radio.toggled.connect(self.on_quality_changed)

        # Recording controls
        record_row = QHBoxLayout()
        self.record_btn = QPushButton("Record")
        self.record_btn.clicked.connect(self.on_record_clicked)
        record_row.addWidget(self.record_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.on_stop_clicked)
        record_row.addWidget(self.stop_btn)

        record_row.addWidget(QLabel("Video seconds:"))
        self.seconds_edit = QLineEdit("10")
        self.seconds_edit.setValidator(QIntValidator(1, 3600, self))
        self.seconds_edit.setMaximumWidth(80)
        record_row.addWidget(self.seconds_edit)
        record_row.addStretch(1)
        layout.addLayout(record_row)

        timer_row = QHBoxLayout()
        self.timer_checkbox = QCheckBox("Timer")
        self.timer_checkbox.setToolTip(
            f"Count down {COUNTDOWN_SECONDS} seconds (with a beep each second) before recording starts."
        )
        timer_row.addWidget(self.timer_checkbox)
        timer_row.addStretch(1)
        layout.addLayout(timer_row)

        # Review / save controls
        save_group = QGroupBox("Review && Save")
        save_layout = QVBoxLayout(save_group)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output folder:"))
        self.output_dir_edit = QLineEdit(str(DEFAULT_OUTPUT_DIR))
        output_row.addWidget(self.output_dir_edit)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self.on_browse_clicked)
        output_row.addWidget(self.browse_btn)
        save_layout.addLayout(output_row)

        filename_row = QHBoxLayout()
        filename_row.addWidget(QLabel("File name:"))
        self.filename_edit = QLineEdit()
        self.filename_edit.setPlaceholderText("e.g. bathroom/video-1")
        filename_row.addWidget(self.filename_edit)
        save_layout.addLayout(filename_row)

        button_row = QHBoxLayout()
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self.on_save_clicked)
        button_row.addWidget(self.save_btn)

        self.discard_btn = QPushButton("Discard")
        self.discard_btn.clicked.connect(self.on_discard_clicked)
        button_row.addWidget(self.discard_btn)
        button_row.addStretch(1)
        save_layout.addLayout(button_row)

        layout.addWidget(save_group)

    # --------------------------------------------------------------- camera

    def open_camera(self, index: int) -> bool:
        if self.capture is not None:
            self.capture.release()
            self.capture = None

        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        capture = cv2.VideoCapture(index, backend)
        if not capture.isOpened():
            self.set_status(f"Could not open camera index {index}.", error=True)
            self.capture = None
            self.supports_1080p = False
            self.update_controls()
            return False

        self.capture = capture
        self.supports_1080p = self._probe_1080p_support(capture)
        if not self.supports_1080p and self.quality_1080_radio.isChecked():
            self.quality_720_radio.setChecked(True)
        self._apply_selected_quality()
        self.update_controls()
        self.set_status(f"Camera {index} connected ({self.frame_w}x{self.frame_h} @ {self.fps:.0f}fps).")
        return True

    def _probe_1080p_support(self, capture: cv2.VideoCapture) -> bool:
        width, height = QUALITY_1080P
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        actual_w = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_h = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        return actual_w == width and actual_h == height

    def _apply_selected_quality(self) -> None:
        if self.capture is None:
            return
        width, height = QUALITY_1080P if self.quality_1080_radio.isChecked() else QUALITY_720P
        self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        fps = self.capture.get(cv2.CAP_PROP_FPS)
        self.frame_w = int(self.capture.get(cv2.CAP_PROP_FRAME_WIDTH)) or width
        self.frame_h = int(self.capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) or height
        self.fps = fps if fps and fps > 1 else DEFAULT_FPS

    def on_quality_changed(self, checked: bool) -> None:
        if not checked:
            return
        self._apply_selected_quality()
        label = "1080p" if self.quality_1080_radio.isChecked() else "720p"
        self.set_status(f"Recording quality set to {label} ({self.frame_w}x{self.frame_h}).")

    # ---------------------------------------------------------------- timer

    def on_timer(self) -> None:
        if self.state in (State.IDLE, State.COUNTDOWN, State.RECORDING):
            if self.capture is None:
                return
            ok, frame = self.capture.read()
            if not ok:
                return

            if self.state == State.RECORDING:
                self.writer.write(frame)
                self.frames_written += 1
                elapsed = time.monotonic() - self.record_start_time
                remaining = max(0.0, self.seconds_limit - elapsed)
                self.set_status(f"Recording… {remaining:0.1f}s remaining")
                if elapsed >= self.seconds_limit:
                    self.stop_recording()

            self.show_frame(frame)

        elif self.state == State.REVIEW:
            if self.playback_capture is None or not self.is_playing:
                return
            ok, frame = self.playback_capture.read()
            if not ok:
                self.playback_capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self.playback_capture.read()
                if not ok:
                    return
            self.show_frame(frame)
            frame_index = int(self.playback_capture.get(cv2.CAP_PROP_POS_FRAMES)) - 1
            self.update_slider_position(max(0, frame_index))

    def show_frame(self, frame) -> None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, channels = rgb.shape
        image = QImage(rgb.data, width, height, channels * width, QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(image).scaled(
            self.video_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.video_label.setPixmap(pixmap)

    # -------------------------------------------------------------- actions

    def on_reconnect_clicked(self) -> None:
        if self.state != State.IDLE:
            self.set_status("Stop recording/review before reconnecting the camera.", error=True)
            return
        self.open_camera(self.camera_index_spin.value())

    def on_record_clicked(self) -> None:
        if self.state != State.IDLE:
            return
        if self.capture is None or not self.capture.isOpened():
            self.set_status("No camera connected.", error=True)
            return

        seconds_text = self.seconds_edit.text().strip()
        if not seconds_text or not seconds_text.isdigit() or int(seconds_text) <= 0:
            self.set_status("Enter a valid number of seconds before recording.", error=True)
            return
        self.seconds_limit = float(seconds_text)

        if self.timer_checkbox.isChecked():
            self.start_countdown()
        else:
            self.start_recording_now()

    def start_countdown(self) -> None:
        self.countdown_remaining = COUNTDOWN_SECONDS
        self.state = State.COUNTDOWN
        self.beep()
        self.set_status(f"Recording starts in {self.countdown_remaining}…")
        self.update_controls()
        self.countdown_timer.start(1000)

    def on_countdown_tick(self) -> None:
        self.countdown_remaining -= 1
        if self.countdown_remaining > 0:
            self.beep()
            self.set_status(f"Recording starts in {self.countdown_remaining}…")
        else:
            self.countdown_timer.stop()
            self.start_recording_now()

    def cancel_countdown(self) -> None:
        self.countdown_timer.stop()
        self.state = State.IDLE
        self.set_status("Countdown cancelled.")
        self.update_controls()

    def start_recording_now(self) -> None:
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self.temp_video_path = Path(tempfile.gettempdir()) / f"pef_video_tool_{uuid.uuid4().hex}.mp4"
        writer = cv2.VideoWriter(str(self.temp_video_path), fourcc, self.fps, (self.frame_w, self.frame_h))
        if not writer.isOpened():
            self.set_status("Failed to start recording (could not open video writer).", error=True)
            self.temp_video_path = None
            self.state = State.IDLE
            self.update_controls()
            return

        self.writer = writer
        self.frames_written = 0
        self.record_start_time = time.monotonic()
        self.state = State.RECORDING
        self.set_status("Recording…")
        self.update_controls()

    def on_stop_clicked(self) -> None:
        if self.state == State.COUNTDOWN:
            self.cancel_countdown()
        elif self.state == State.RECORDING:
            self.stop_recording()

    def stop_recording(self) -> None:
        if self.writer is not None:
            self.writer.release()
            self.writer = None
        self.double_beep()
        self.enter_review()

    def beep(self) -> None:
        QApplication.beep()

    def double_beep(self) -> None:
        self.beep()
        QTimer.singleShot(150, self.beep)

    def enter_review(self) -> None:
        self.state = State.REVIEW
        self.playback_capture = cv2.VideoCapture(str(self.temp_video_path))
        self.playback_total_frames = max(1, self.frames_written)
        self.playback_slider.blockSignals(True)
        self.playback_slider.setRange(0, max(0, self.playback_total_frames - 1))
        self.playback_slider.setValue(0)
        self.playback_slider.blockSignals(False)
        self.is_playing = True
        self.play_pause_btn.setText("Pause")
        self.update_playback_time_label(0)
        self.set_status("Recording stopped. Review the video below before saving.")
        self.update_controls()

    def on_discard_clicked(self) -> None:
        if self.state != State.REVIEW:
            return
        self._release_playback()
        self._delete_temp_video()
        self.state = State.IDLE
        self._reset_playback_ui()
        self.set_status("Discarded. Live preview resumed.")
        self.update_controls()

    def on_browse_clicked(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Select output folder", self.output_dir_edit.text().strip() or str(DEFAULT_OUTPUT_DIR)
        )
        if directory:
            self.output_dir_edit.setText(directory)

    def on_save_clicked(self) -> None:
        if self.state != State.REVIEW or self.temp_video_path is None:
            return

        filename_text = self.filename_edit.text().strip()
        if not filename_text:
            self.set_status("Enter a file name before saving.", error=True)
            return

        rel_path = Path(filename_text)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            self.set_status("File name must be a relative path inside the output folder.", error=True)
            return
        rel_path = rel_path.with_suffix(".mp4")

        output_dir_text = self.output_dir_edit.text().strip() or str(DEFAULT_OUTPUT_DIR)
        output_dir = Path(output_dir_text).expanduser()
        dest_path = output_dir / rel_path

        if dest_path.exists():
            reply = QMessageBox.question(
                self,
                "Overwrite file?",
                f"{dest_path} already exists. Overwrite it?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        try:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.set_status(f"Could not create folder {dest_path.parent}: {exc}", error=True)
            return

        self._release_playback()

        try:
            shutil.move(str(self.temp_video_path), str(dest_path))
        except OSError as exc:
            self.set_status(f"Failed to save video: {exc}", error=True)
            return

        self.temp_video_path = None
        self.state = State.IDLE
        self._reset_playback_ui()
        self.set_status(f"Saved to {dest_path}")
        self.filename_edit.clear()
        self.update_controls()

    # ------------------------------------------------------------- playback

    def on_play_pause_clicked(self) -> None:
        if self.state != State.REVIEW:
            return
        self.is_playing = not self.is_playing
        self.play_pause_btn.setText("Pause" if self.is_playing else "Play")

    def on_reset_clicked(self) -> None:
        if self.state != State.REVIEW or self.playback_capture is None:
            return
        self.seek_to_frame(0)
        self.is_playing = True
        self.play_pause_btn.setText("Pause")

    def on_slider_pressed(self) -> None:
        if self.state != State.REVIEW:
            return
        self._user_scrubbing = True
        self._resume_after_scrub = self.is_playing
        self.is_playing = False

    def on_slider_released(self) -> None:
        if self.state != State.REVIEW:
            return
        self._user_scrubbing = False
        if self._resume_after_scrub:
            self.is_playing = True
            self.play_pause_btn.setText("Pause")

    def on_slider_value_changed(self, value: int) -> None:
        if self.state != State.REVIEW or not self._user_scrubbing:
            return
        self.seek_to_frame(value)

    def seek_to_frame(self, frame_index: int) -> None:
        if self.playback_capture is None:
            return
        self.playback_capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = self.playback_capture.read()
        if ok:
            self.show_frame(frame)
        self.update_slider_position(frame_index)

    def update_slider_position(self, frame_index: int) -> None:
        self.playback_slider.blockSignals(True)
        self.playback_slider.setValue(min(frame_index, self.playback_slider.maximum()))
        self.playback_slider.blockSignals(False)
        self.update_playback_time_label(frame_index)

    def update_playback_time_label(self, frame_index: int) -> None:
        current_seconds = frame_index / self.fps if self.fps else 0.0
        total_seconds = self.playback_total_frames / self.fps if self.fps else 0.0
        self.time_label.setText(f"{format_time(current_seconds)} / {format_time(total_seconds)}")

    def _reset_playback_ui(self) -> None:
        self.is_playing = False
        self.play_pause_btn.setText("Play")
        self.playback_slider.blockSignals(True)
        self.playback_slider.setRange(0, 0)
        self.playback_slider.setValue(0)
        self.playback_slider.blockSignals(False)
        self.time_label.setText("0:00 / 0:00")

    # --------------------------------------------------------------- helpers

    def _release_playback(self) -> None:
        if self.playback_capture is not None:
            self.playback_capture.release()
            self.playback_capture = None

    def _delete_temp_video(self) -> None:
        if self.temp_video_path is not None and self.temp_video_path.exists():
            try:
                self.temp_video_path.unlink()
            except OSError:
                pass
        self.temp_video_path = None

    def set_status(self, message: str, error: bool = False) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(
            "color: #ff5555; font-weight: bold;"
            if error
            else "color: #39ff14; font-weight: bold;"
        )

    def update_controls(self) -> None:
        idle = self.state == State.IDLE
        countdown = self.state == State.COUNTDOWN
        recording = self.state == State.RECORDING
        review = self.state == State.REVIEW

        self.record_btn.setEnabled(idle)
        self.stop_btn.setEnabled(recording or countdown)
        self.save_btn.setEnabled(review)
        self.discard_btn.setEnabled(review)
        self.seconds_edit.setEnabled(idle)
        self.timer_checkbox.setEnabled(idle)
        self.camera_index_spin.setEnabled(idle)
        self.reconnect_btn.setEnabled(idle)
        self.quality_720_radio.setEnabled(idle)
        self.quality_1080_radio.setEnabled(idle and self.supports_1080p)
        self.playback_slider.setEnabled(review)
        self.play_pause_btn.setEnabled(review)
        self.reset_btn.setEnabled(review)

    # ---------------------------------------------------------------- close

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.countdown_timer.stop()
        if self.writer is not None:
            self.writer.release()
        self._release_playback()
        if self.capture is not None:
            self.capture.release()
        if self.state == State.REVIEW:
            self._delete_temp_video()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
