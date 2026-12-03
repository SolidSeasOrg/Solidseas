"""The video extension's helper: frames to an animated GIF or an MP4 (``docs/EXTENSIONS.md``
sections 6 and 9).

It runs as a program of its own in the extension's package, beside the ffmpeg the package
carries, and speaks the helpers' JSON lines (:mod:`solidseas.helpers`): a ready line, then
``encode`` and ``shutdown`` requests. ``encode`` takes the folder the core rendered the
frames into (``frame00000.png`` on), the frame rate, the format and a plain file name, and
writes that file into the folder the core gave it for the result, never over a file; the
core moves it to where the person chose. For MP4 it takes the first H.264 encoder its
ffmpeg has of Windows' own (``h264_mf``) and OpenH264, else MPEG-4 part 2, so the package
needs no GPL encoder. H.264 is given a bitrate for the frame size and rate: ffmpeg's own
default, 200 kbit/s, blurs a 720p or 1080p clip and leaves trails behind the parts that move.

``SOLIDSEAS_FFMPEG`` names the ffmpeg to use from a source checkout or a test. The packaged
helper ignores it and runs only the ffmpeg beside it, the one whose SHA-256 the core checked
before it started the helper: any program of the person's could set the variable.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

PROTOCOL = 1
FRAME_PATTERN = "frame%05d.png"
_NAME = re.compile(r"[A-Za-z0-9 ._()+\-]{1,120}\.(gif|mp4)")
_PREFERRED = ("h264_mf", "libopenh264", "mpeg4")
_BITS_PER_PIXEL = 0.1  # of each frame, for H.264: a ceiling, as flat colours need far less
_MIN_BITRATE = 1_000_000
_H264_HIGH = "100"  # h264_mf takes the profile only as its number


def ffmpeg_path() -> str:
    """The ffmpeg to run: beside the packaged helper, or ``SOLIDSEAS_FFMPEG`` (module notes),
    else beside this module, from a source checkout."""
    frozen = getattr(sys, "frozen", False)
    env = None if frozen else os.environ.get("SOLIDSEAS_FFMPEG")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(sys.executable if frozen else __file__))
    return os.path.join(here, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")


def _encoder(ffmpeg: str) -> str:
    try:
        listed = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        listed = ""
    names = {
        line.split()[1] for line in listed.splitlines() if len(line.split()) > 1 and line.startswith(" V")
    }
    return next((e for e in _PREFERRED if e in names), "mpeg4")


def _frame_size(frames: str) -> tuple[int, int] | None:
    """The first frame's width and height, from its PNG header; None when it cannot be read."""
    try:
        with open(os.path.join(frames, FRAME_PATTERN % 0), "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def _bitrate(frames: str, fps: int) -> int:
    """Bits a second for H.264: :data:`_BITS_PER_PIXEL` of every frame (1080p when the frames
    cannot be read), at least :data:`_MIN_BITRATE`."""
    width, height = _frame_size(frames) or (1920, 1080)
    return max(_MIN_BITRATE, round(width * height * fps * _BITS_PER_PIXEL))


class Refused(ValueError):
    pass


def encode(args: dict) -> dict:
    frames, out_dir, name = args.get("frames"), args.get("out_dir"), args.get("name")
    fps, fmt = args.get("fps"), args.get("format")
    if not isinstance(frames, str) or not os.path.isdir(frames):
        raise Refused("frames is the folder the frames are in")
    if not isinstance(out_dir, str) or not os.path.isdir(out_dir):
        raise Refused("out_dir is the folder to write into")
    if not isinstance(name, str) or not _NAME.fullmatch(name) or os.path.basename(name) != name:
        raise Refused("name is a plain .gif or .mp4 file name")
    if fmt not in ("gif", "mp4") or not name.lower().endswith("." + fmt):
        raise Refused("format is gif or mp4, as the name ends")
    if isinstance(fps, bool) or not isinstance(fps, int) or not 5 <= fps <= 60:
        raise Refused("fps is a whole number from 5 to 60")
    target = os.path.join(out_dir, name)
    if os.path.lexists(target):
        raise Refused(f"{name} is already there")
    ffmpeg = ffmpeg_path()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-framerate", str(fps)]
    # ffmpeg reads the input as a pattern, in which a % of the folder's own (a Windows user
    # name may have one) must be written %%.
    command += ["-i", os.path.join(frames.replace("%", "%%"), FRAME_PATTERN)]
    if fmt == "gif":
        encoder = "gif"
        command += ["-filter_complex", "[0:v]split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0"]
    else:
        encoder = _encoder(ffmpeg)
        command += ["-c:v", encoder, "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        if encoder == "mpeg4":
            command += ["-q:v", "3"]
        else:
            command += ["-b:v", str(_bitrate(frames, fps))]
            if encoder == "h264_mf":
                command += ["-profile:v", _H264_HIGH]
    command.append(target)
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0 or not os.path.isfile(target):
        raise Refused(
            "ffmpeg could not write the clip: " + (done.stderr.strip()[-400:] or f"code {done.returncode}")
        )
    return {"path": target, "bytes": os.path.getsize(target), "encoder": encoder}


def main() -> int:  # pragma: no cover - runs as the helper's own process
    out = sys.stdout

    def say(message: dict) -> None:
        out.write(json.dumps(message) + "\n")
        out.flush()

    say({"event": "ready", "protocol": PROTOCOL, "helper": "video", "operations": ["encode", "shutdown"]})
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            say({"id": None, "ok": False, "error": {"code": "invalid_request", "message": "not JSON"}})
            continue
        rid, op = message.get("id"), message.get("op")
        if op == "shutdown":
            say({"id": rid, "ok": True, "result": {}})
            return 0
        if op != "encode":
            say({"id": rid, "ok": False, "error": {"code": "unknown_op", "message": f"no operation {op!r}"}})
            continue
        try:
            say({"id": rid, "ok": True, "result": encode(message.get("args") or {})})
        except Refused as exc:
            say({"id": rid, "ok": False, "error": {"code": "refused", "message": str(exc)}})
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = ["FRAME_PATTERN", "PROTOCOL", "Refused", "encode", "ffmpeg_path", "main"]
