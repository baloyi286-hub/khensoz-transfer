"""Direct-to-Windows GoPro webcam capture using FFmpeg DirectShow.

This path never issues a GoPro shutter command or writes to the camera SD card.
Requires GoPro Webcam (or another DirectShow video source) to be available.
"""
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path


def ffmpeg_executable():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def capture_devices():
    cmd = [ffmpeg_executable(), "-hide_banner", "-list_devices", "true",
           "-f", "dshow", "-i", "dummy"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    output = proc.stderr + "\n" + proc.stdout
    devices = []
    in_video = False
    for line in output.splitlines():
        if "DirectShow video devices" in line:
            in_video = True
        elif "DirectShow audio devices" in line:
            in_video = False
        elif in_video:
            match = re.search(r'"([^"]+)"', line)
            if match and "Alternative name" not in line:
                name = match.group(1)
                if name not in devices:
                    devices.append(name)
    return devices


class GoProLiveRecorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.target = None
        self.partial = None
        self.started = None
        self.stderr_lines = []
        self.stderr_thread = None

    def start(self, device, folder):
        if not device:
            raise ValueError("Select a video source first")
        if "\n" in device or "\r" in device:
            raise ValueError("Invalid video source")
        folder = Path(folder).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        with self.lock:
            if self.process is not None:
                raise RuntimeError("A live recording is already running")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            target = folder / ("GoPro-Live-" + stamp + ".mp4")
            index = 1
            while target.exists() or target.with_suffix(".recording.mp4").exists():
                target = folder / ("GoPro-Live-" + stamp + "-" + str(index) + ".mp4")
                index += 1
            partial = target.with_suffix(".recording.mp4")
            cmd = [ffmpeg_executable(), "-hide_banner", "-nostdin", "-y",
                   "-f", "dshow", "-rtbufsize", "256M",
                   "-i", "video=" + device,
                   "-map", "0:v:0", "-an",
                   "-c:v", "libx264", "-preset", "veryfast",
                   "-pix_fmt", "yuv420p", "-crf", "20",
                   "-movflags", "+faststart", str(partial)]
            self.stderr_lines = []
            process = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.process = process
            self.target = target
            self.partial = partial
            self.started = time.monotonic()
            self.stderr_thread = threading.Thread(
                target=self._read_stderr, args=(process,), daemon=True)
            self.stderr_thread.start()
        # Detect immediate failures (e.g. virtual camera not running).
        time.sleep(2)
        if process.poll() is not None:
            message = "\n".join(self.stderr_lines[-12:])
            with self.lock:
                self.process = None
            raise RuntimeError("Video capture could not start: " + message[-1200:])
        return str(target)

    def _read_stderr(self, process):
        try:
            for line in iter(process.stderr.readline, b""):
                decoded = line.decode("utf-8", "replace").strip()
                if decoded:
                    self.stderr_lines.append(decoded)
                    self.stderr_lines[:] = self.stderr_lines[-35:]
        finally:
            process.stderr.close()

    def progress(self):
        with self.lock:
            process, partial, started = self.process, self.partial, self.started
        if process is None:
            return None
        return {
            "running": process.poll() is None,
            "seconds": int(time.monotonic() - started),
            "bytes": partial.stat().st_size if partial.exists() else 0,
            "error": "\n".join(self.stderr_lines[-8:]) if process.poll() else "",
        }

    def stop(self):
        with self.lock:
            process = self.process
            if process is None:
                raise RuntimeError("No live recording is running")
        if process.poll() is None:
            try:
                process.communicate(input=b"q\n", timeout=25)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if self.stderr_thread is not None:
            self.stderr_thread.join(timeout=2)
        with self.lock:
            self.process = None
            target, partial = self.target, self.partial
        if process.returncode != 0 or not partial.exists() or partial.stat().st_size == 0:
            raise RuntimeError("Live recording did not finish correctly. " +
                               "\n".join(self.stderr_lines[-10:])[-1400:])
        os.replace(partial, target)
        return str(target)
