"""Read a single local video using the bundled FFmpeg. No source files are changed."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import subprocess
from threading import Event
from time import monotonic

from PIL import Image


FFMPEG = Path(__file__).resolve().parent / "assets" / "ffmpeg.exe"
_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,asf,flv,ogg"
_EMPTY = (None, 0.0, 0, 0, None)
_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _local_file(path: Path) -> bool:
    if os.name == "nt":
        # Reject UNC and mapped drives before checking files. Do not traverse
        # links/junctions to network shares or hydrate cloud placeholders.
        import ctypes
        if not re.fullmatch(r"[a-zA-Z]:", path.drive) or ":" in str(path)[2:]:
            return False
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            return False
        for part in (*reversed(path.parents), path):
            if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
    return path.is_file()


def _capture_date(log: str) -> str | None:
    # iPhone's QuickTime local date is more specific than container creation_time.
    for key in (r"com\.apple\.quicktime\.creationdate", "creation_time", "date"):
        for raw in re.findall(rf"^\s*{key}\s*:\s*([^\r\n]+)", log, re.I | re.M):
            raw = raw.strip()
            if not re.match(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d", raw):
                continue
            try:
                when = datetime.fromisoformat(raw)
                if when.year <= 1904:
                    continue
                if key == "creation_time" and when.tzinfo:
                    when = when.astimezone()
                return when.strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OSError, OverflowError):
                continue
    return None


def _metadata(log: str):
    header = log.partition("Stream mapping:")[0]
    duration = 0.0
    match = re.search(r"Duration:\s*(\d{1,6}):(\d\d):(\d\d(?:\.\d+)?)", header)
    if match:
        hours, minutes, seconds = match.groups()
        duration = 3600 * int(hours) + 60 * int(minutes) + float(seconds)
    # showinfo runs after display rotation and before the preview is scaled.
    dims = re.search(r"\[Parsed_showinfo_[^]]+\][^\r\n]*?\bs:(\d{1,6})x(\d{1,6})\b", log)
    if not dims:
        dims = re.search(r"Video:[^\r\n]*?\b(\d{1,6})x(\d{1,6})\b", header)
    width, height = map(int, dims.groups()) if dims else (0, 0)
    return duration, width, height, _capture_date(header)


def _read_cover(command, cancel, env):
    # Only the single-frame cover task needs prompt pause/stop. Keep one decoder
    # in flight, use little CPU, and never retain FFmpeg diagnostic output.
    if cancel.is_set():
        return b""
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0), env=env,
    ) as process:
        deadline = monotonic() + 8
        while not cancel.is_set() and monotonic() < deadline:
            try:
                return process.communicate(timeout=0.12)[0]
            except subprocess.TimeoutExpired:
                continue
        process.kill()
        process.communicate()
        return b""


def probe_video(path: Path, *, cover_only: Event | None = None) -> tuple[Image.Image | None, float, int, int, str | None]:
    """Return the first decodable RGB preview, seconds, displayed size and date."""
    try:
        path = Path(os.path.abspath(path))
        if not _local_file(path):
            return _EMPTY
        cover = cover_only is not None
        extra = ["-analyzeduration", "500000", "-probesize", "1048576", "-fpsprobesize", "0",
                 "-max_probe_packets", "128", "-skip_estimate_duration_from_pts", "1"] if cover else []
        scale = "scale='min(768,iw)':'min(768,ih)':force_original_aspect_ratio=decrease"
        command = [
            str(FFMPEG), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "quiet" if cover else "info",
            "-protocol_whitelist", "file", "-format_whitelist", _FORMATS,
            "-max_streams", "64", "-max_pixels", "67108864", "-threads", "1", "-filter_threads", "1", *extra,
            "-i", str(path), "-map", "0:V:0", "-an", "-sn", "-dn", "-frames:v", "1",
            "-vf", scale if cover else "showinfo," + scale,
            "-map_metadata", "-1", "-pix_fmt", "rgb24", "-c:v", "png", "-threads", "1",
            "-f", "image2pipe", "pipe:1",
        ]
        env = {k: v for k, v in os.environ.items() if k != "FFREPORT"}
        if cover:
            data = _read_cover(command, cover_only, env)
            metadata = _EMPTY[1:]
        else:
            result = subprocess.run(
                command, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                creationflags=_WINDOW, env=env,
            )
            data = result.stdout
            metadata = _metadata(result.stderr.decode("utf-8", errors="replace"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return _EMPTY
    frame = None
    if data:
        try:
            with Image.open(BytesIO(data), formats=["PNG"]) as picture:
                frame = picture.convert("RGB")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            pass
    return frame, *metadata
