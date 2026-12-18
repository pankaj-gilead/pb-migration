"""Use the local Windows OCR engine to recognize a rendered PDF page."""

import io
import subprocess
from pathlib import Path


def image_to_string(image):
    with io.BytesIO() as data:
        image.save(data, format="PNG")
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-NonInteractive",
                "-File", str(Path(__file__).with_suffix(".ps1")),
            ],
            input=data.getvalue(),
            capture_output=True,
        )
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Windows OCR failed: {error}")
    return result.stdout.decode("utf-8")
