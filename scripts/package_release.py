"""Build a local, reproducible Windows source ZIP from an explicit runtime allowlist."""
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

SOURCE = Path(__file__).resolve().parents[1]
FILES = (
    "README.md",
    "desktop.py",
    "pi_desktop/__init__.py",
    "pi_desktop/app.py",
    "pi_desktop/instances.py",
    "pi_desktop/local_files.ts",
    "pi_desktop/paths.py",
    "pi_desktop/features/chat/mascot.py",
    "pi_desktop/features/chat/mathtext.py",
    "pi_desktop/features/diary/tool.ts",
    "pi_desktop/features/history/runner.py",
    "pi_desktop/features/memory/tool.ts",
    "pi_desktop/features/reminders/tool.ts",
    "pi_desktop/features/setup/profile.py",
    "pi_desktop/features/setup/wizard.py",
    "pi_desktop/features/voice/language.py",
    "pi_desktop/features/voice/stt.py",
    "pi_desktop/features/voice/tool.ts",
    "pi_desktop/features/voice/tts.py",
    "pi_desktop/features/voice/wake.py",
    "pi_desktop/integrations/pi/cli.py",
    "pi_desktop/integrations/pi/desktop_tools.ts",
    "pi_desktop/integrations/pi/rpc.py",
    "pi_desktop/integrations/windows/hotkey.py",
    "pi_desktop/integrations/windows/winh.py",
)


def build(source: Path, output: Path) -> None:
    source = source.resolve(strict=True)
    payload = {}
    for name in FILES:
        path = source / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f"Release input must be a regular file inside the source folder: {name}")
        payload[name] = path.read_bytes().replace(b"\r\n", b"\n")
        payload[name].decode("utf-8")  # The release contains only reviewed text files.

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
            for name in sorted(payload):
                entry = ZipInfo(f"pi-desktop/{name}", (2020, 1, 1, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, payload[name], compress_type=ZIP_DEFLATED)
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    destination = SOURCE / "dist" / "pi-desktop-deepseek-windows.zip"
    build(SOURCE, destination)
    print(destination)
