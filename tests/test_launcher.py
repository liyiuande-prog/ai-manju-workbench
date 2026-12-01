"""Launcher archive boundaries and selection of an existing compatible runtime."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import launch


class LauncherTests(unittest.TestCase):
    def test_runtime_archive_cannot_escape_destination(self):
        for name in ('../outside.exe', '/outside.exe', 'runtime/../../outside.exe'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as bundle:
                    bundle.writestr(name, 'not executable')
                    bundle.writestr('node/node.exe', 'not executable')
                stream.seek(0)
                with zipfile.ZipFile(stream) as bundle:
                    with self.assertRaisesRegex(RuntimeError, 'Unsafe'):
                        launch.safe_zip_extract(bundle, Path(folder))
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_runtime_archive_rejects_symlinks(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as bundle:
            link = zipfile.ZipInfo('node/node.exe')
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            bundle.writestr(link, '../../outside.exe')
        stream.seek(0)
        with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(stream) as bundle:
            with self.assertRaisesRegex(RuntimeError, 'symbolic'):
                launch.safe_zip_extract(bundle, Path(folder))

    def test_existing_runtime_needs_no_download(self):
        with patch.object(launch.shutil, 'which', return_value='existing-node'), \
                patch.object(launch, 'node_ok', return_value=True), \
                patch.object(launch.urllib.request, 'urlopen') as network:
            self.assertEqual(launch.prepare_node(), Path('existing-node'))
            network.assert_not_called()

    def test_arbitrary_download_destinations_are_rejected(self):
        with patch.object(launch.urllib.request, 'urlopen') as network:
            with self.assertRaisesRegex(RuntimeError, 'Unexpected'):
                launch.download('https://example.invalid/runtime.zip', Path('unused'))
            network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
