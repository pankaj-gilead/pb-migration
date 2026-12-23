"""Use the local Windows OCR engine to recognize a rendered PDF page.

By default each page starts windows_ocr.ps1 in a new PowerShell process.
When PVA_OCR_PERSISTENT=1 (set by the SharePoint processor), one long-lived
PowerShell process per Python process (windows_ocr_server.ps1, same engine and
recognition calls) handles all pages, avoiding ~0.5 s start-up per page. Any
failure of the persistent process falls back to the per-page method.
"""

import atexit
import io
import os
import struct
import subprocess
import threading
from pathlib import Path

_SCRIPT = Path(__file__).with_suffix(".ps1")
_SERVER_SCRIPT = Path(__file__).with_name("windows_ocr_server.ps1")
_server = None
_server_lock = threading.Lock()


def _png_bytes(image):
    with io.BytesIO() as data:
        image.save(data, format="PNG")
        return data.getvalue()


def _one_shot(png):
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive",
            "-File", str(_SCRIPT),
        ],
        input=png,
        capture_output=True,
    )
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Windows OCR failed: {error}")
    return result.stdout.decode("utf-8")


def _read_exact(stream, size):
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise EOFError("OCR server closed its output")
        data += chunk
    return data


def _stop_server():
    global _server
    process, _server = _server, None
    if process is not None and process.poll() is None:
        try:
            process.stdin.write(struct.pack("<i", 0))
            process.stdin.flush()
            process.wait(timeout=5)
        except Exception:
            process.kill()


def _persistent(png):
    global _server
    with _server_lock:
        if _server is None or _server.poll() is not None:
            _server = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(_SERVER_SCRIPT)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            atexit.register(_stop_server)
        try:
            _server.stdin.write(struct.pack("<i", len(png)) + png)
            _server.stdin.flush()
            status = _read_exact(_server.stdout, 1)[0]
            length = struct.unpack("<i", _read_exact(_server.stdout, 4))[0]
            text = _read_exact(_server.stdout, length).decode("utf-8")
        except Exception:
            _stop_server()
            raise
    if status:
        raise RuntimeError(f"Windows OCR failed: {text}")
    return text


def image_to_string(image):
    png = _png_bytes(image)
    if os.environ.get("PVA_OCR_PERSISTENT") == "1":
        try:
            return _persistent(png)
        except (OSError, EOFError, ValueError, struct.error):
            pass  # persistent process unavailable: use the per-page method
    return _one_shot(png)
