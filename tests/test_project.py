import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts.package_latest import FILES, SOURCE, build


class ProjectLayoutTests(unittest.TestCase):
    def test_archive_contains_only_runtime_files_and_launches_from_another_directory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / 'first.zip', root / 'second.zip'
            build(SOURCE, first)
            build(SOURCE, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            expected = {f'pi-desktop-deepseek/{name}' for name in FILES}
            with ZipFile(first) as archive:
                self.assertEqual(set(archive.namelist()), expected)
                self.assertIsNone(archive.testzip())
                archive.extractall(root)
            launcher = root / 'pi-desktop-deepseek' / 'desktop.py'
            # Malformed history invocation exits before writing any session files
            # or spawning Pi, but resolves all the bundled history dependencies.
            result = subprocess.run([sys.executable, '-B', str(launcher), '--history-runner'],
                                    cwd=root, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr.decode(errors='replace'))
            self.assertEqual(result.stderr, b'')

    def test_package_lists_every_runtime_module(self):
        modules = {(path.relative_to(SOURCE)).as_posix()
                   for path in (SOURCE / 'pi_desktop').rglob('*')
                   if path.is_file() and path.suffix in {'.py', '.ts'}}
        self.assertEqual(modules, {name for name in FILES if name.startswith('pi_desktop/')})
