"""Build a deterministic source ZIP without copying any local runtime config."""

from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

SOURCE = Path(__file__).resolve().parents[1]
FILES = (
    "README.md",
    "desktop.py",
    "assets/pi-icon.ico",
    "assets/pi-icon.png",
    "pi_desktop/__init__.py",
    "pi_desktop/kernel/app.py",
    "pi_desktop/kernel/instances.py",
    "pi_desktop/kernel/paths.py",
    "pi_desktop/features/chat/mascot.py",
    "pi_desktop/features/chat/mascot_move.py",
    "pi_desktop/features/chat/mathtext.py",
    "pi_desktop/features/history/runner.py",
    "pi_desktop/features/voice/language.py",
    "pi_desktop/features/voice/stt.py",
    "pi_desktop/features/voice/tts.py",
    "pi_desktop/features/voice/wake.py",
    "pi_desktop/integrations/pi/desktop_tools.ts",
    "pi_desktop/integrations/pi/rpc.py",
    "pi_desktop/integrations/windows/hotkey.py",
    "pi_desktop/integrations/windows/window_focus.py",
    "skills/excalidraw-diagram/SKILL.md",
    "skills/excalidraw-diagram/scripts/mindmap.template.js",
    "skills/playwright-real-chrome/SKILL.md",
    "skills/playwright-real-chrome/scripts/pw.sh",
    "skills/qq-messaging/SKILL.md",
)


def build(source: Path, output: Path) -> None:
    source = source.resolve(strict=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        tmp = Path(handle.name)
    try:
        with ZipFile(tmp, "w", compression=ZIP_DEFLATED) as archive:
            for name in sorted(FILES):
                path = source / name
                if path.resolve(strict=True) != path or not path.is_file():
                    raise ValueError(f"Expected a regular project file: {name}")
                data = path.read_bytes()
                if path.suffix not in {".ico", ".png"}:
                    data = data.decode("utf-8").replace("\r\n", "\n").encode("utf-8")
                entry = ZipInfo(f"pi-desktop-deepseek/{name}", (2020, 1, 1, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    destination = SOURCE / "dist" / "pi-desktop-deepseek-latest-windows.zip"
    build(SOURCE, destination)
    print(destination)
