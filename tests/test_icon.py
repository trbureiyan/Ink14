import json
import os
from pathlib import Path
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "ink14app" / "ink14.ico"


def test_icon_contains_all_sizes():
    assert ICON.is_file()
    data = ICON.read_bytes()
    assert struct.unpack_from("<3H", data) == (0, 1, 7)
    for index, size in enumerate((16, 24, 32, 48, 64, 128, 256)):
        width, height, _, _, _, depth, length, offset = struct.unpack_from(
            "<4B2H2I", data, 6 + index * 16
        )
        assert (width or 256, height or 256, depth) == (size, size, 32)
        png = data[offset:offset + length]
        assert len(png) == length
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack_from(">IIBB", png, 16) == (size, size, 8, 6)


def test_window_uses_application_icon(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", """
import sys
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMainWindow
from ink14app.engine import Engine
from ink14app.gui import show

def inspect(qt):
    window = next(w for w in qt.topLevelWidgets() if isinstance(w, QMainWindow))
    assert not qt.windowIcon().isNull(), "Application icon missing"
    assert not window.windowIcon().pixmap(16, 16).isNull(), "Window icon missing"
    window.close()
    return 0

QApplication.exec = inspect
raise SystemExit(show(Engine(Path(sys.argv[1]) / "test.sqlite3")))
""", str(tmp_path)],
        cwd=ROOT, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_installer_reports_icon_destination():
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "& ./install.ps1 -DryRun | ConvertTo-Json -Compress"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan.get("Icon") == str(Path(plan["App"]) / "ink14app" / "ink14.ico")


def test_icon_is_ink_on_a_paper_tile():
    from PySide6.QtGui import QImage

    data = ICON.read_bytes()
    for index in range(7):
        length, offset = struct.unpack_from("<2I", data, 6 + index * 16 + 8)
        image = QImage.fromData(data[offset:offset + length], "PNG")
        size = image.width()
        edge = image.pixelColor(size // 2, 0)
        assert edge.alpha() == 255 and edge.lightness() > 200, f"{size}px: sin fondo"
        assert image.pixelColor(0, 0).alpha() < 128, f"{size}px: esquinas sin redondear"
        assert any(image.pixelColor(x, y).blue() - image.pixelColor(x, y).red() > 80
                   for x in range(size) for y in range(size)), f"{size}px: sin tinta"
