"""Video-call camera on Linux: V4L2 through ffmpeg.

core/call_video.py enumerates and captures cameras with DirectShow (-f dshow).
On Linux this enumerates /sys/class/video4linux/video* (filtering out metadata
nodes via v4l2-ctl when available) and captures with ffmpeg's -f v4l2 input.
"""

import glob
import logging
import os
import re
import shutil
import subprocess
import threading
import time

FRAMERATES = ("30", "25", "15")


def camera_names(listing_output):
    """Parse camera names from ``v4l2-ctl --list-devices`` output or plain lines."""
    names = []
    lines = (listing_output or "").splitlines()
    if any(line.startswith(("\t/dev/video", "  /dev/video")) for line in lines):
        current_name = None
        has_dev = False
        for line in lines:
            stripped = line.strip()
            if not stripped:
                current_name = None
                has_dev = False
                continue
            if line[:1].isspace() and stripped.startswith("/dev/video"):
                if current_name and not has_dev:
                    names.append(current_name)
                    has_dev = True
            elif stripped.endswith(":"):
                current_name = stripped[:-1].strip()
                has_dev = False
        return names
    for line in lines:
        m = re.search(r"(/dev/video\d+)", line)
        if m:
            names.append(m.group(1))
    return names


def _sysfs_cameras():
    devices = []
    for path in sorted(glob.glob("/dev/video*")):
        name = os.path.basename(path)
        index_path = f"/sys/class/video4linux/{name}/index"
        try:
            with open(index_path, encoding="utf-8") as fh:
                if fh.read().strip() != "0":
                    continue
        except OSError:
            pass
        label_path = f"/sys/class/video4linux/{name}/name"
        label = path
        try:
            with open(label_path, encoding="utf-8", errors="replace") as fh:
                raw = fh.read().strip()
                if raw:
                    label = raw
        except OSError:
            pass
        devices.append((label, path))
    return devices


def _device_map():
    return dict(_sysfs_cameras())


def list_camera_devices(ffmpeg):
    v4l2_ctl = shutil.which("v4l2-ctl")
    if v4l2_ctl:
        try:
            listed = subprocess.run(
                [v4l2_ctl, "--list-devices"],
                capture_output=True, text=True, errors="replace", timeout=5,
            )
            parsed = camera_names(listed.stdout)
            if parsed:
                return parsed
        except Exception:
            pass
    return [label for label, _path in _sysfs_cameras()]


def _resolve_device_path(preferred_name):
    cameras = _sysfs_cameras()
    if not cameras:
        return None, None
    if preferred_name:
        for label, path in cameras:
            if preferred_name in (label, path):
                return label, path
        if preferred_name.startswith("/dev/video") and os.path.exists(preferred_name):
            return preferred_name, preferred_name
    return cameras[0]


def capture_command(ffmpeg, device_path, framerate):
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "v4l2", "-framerate", str(framerate), "-i", device_path, "-an",
        "-vf", "fps=10,scale=640:360:force_original_aspect_ratio=decrease",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "7", "-",
    ]


def start(self, preferred_name=""):
    if not self.ffmpeg:
        raise RuntimeError("FFmpeg is required for camera capture")
    label, device_path = _resolve_device_path(preferred_name)
    if not device_path:
        raise RuntimeError("No camera found")
    logging.info("[camera_linux] camera selected: %s (%s)", label, device_path)
    for rate in FRAMERATES:
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.process = subprocess.Popen(
            capture_command(self.ffmpeg, device_path, rate),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.thread = threading.Thread(target=self._run, daemon=True, name="camera_linux")
        self.thread.start()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.ready.wait(0.1) or self.process.poll() is not None:
                break
        if self.ready.is_set():
            logging.info("[camera_linux] capturing at %s fps", rate)
            return
        self.stop()
    raise RuntimeError("Camera did not produce video frames")


def install():
    from core import call_video
    call_video.camera_names = camera_names
    call_video.list_camera_devices = list_camera_devices
    call_video.CameraCapture.start = start
