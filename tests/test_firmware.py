import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import firmware


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        digest = hashlib.sha256(b"image").hexdigest()
        image = patch.dict(firmware.IMAGES, r5c=("https://example.invalid/board.img.gz", digest))
        image.start()
        self.addCleanup(image.stop)

    def test_verified_download_is_reusable(self):
        with patch.object(firmware, "urlopen", return_value=io.BytesIO(b"image")) as fetch:
            path = firmware.download("r5c", self.directory)
            self.assertEqual(path.read_bytes(), b"image")
            self.assertEqual(firmware.download("r5c", self.directory), path)
            fetch.assert_called_once()

    def test_bad_download_leaves_no_image(self):
        with patch.object(firmware, "urlopen", return_value=io.BytesIO(b"partial")):
            with self.assertRaisesRegex(ValueError, "checksum"):
                firmware.download("r5c", self.directory)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_file_appearing_during_download(self):
        path = self.directory / "board.img.gz"
        for concurrent in (b"existing", b"image"):
            with self.subTest(concurrent=concurrent):
                def fetch(*args, **kwargs):
                    path.write_bytes(concurrent)
                    return io.BytesIO(b"image")

                with patch.object(firmware, "urlopen", side_effect=fetch):
                    if concurrent == b"image":
                        self.assertEqual(firmware.download("r5c", self.directory), path)
                    else:
                        with self.assertRaisesRegex(ValueError, "already exists"):
                            firmware.download("r5c", self.directory)
                self.assertEqual(path.read_bytes(), concurrent)
                self.assertEqual(list(self.directory.iterdir()), [path])
                path.unlink()

    def test_different_existing_file_is_preserved(self):
        path = self.directory / "board.img.gz"
        path.write_bytes(b"existing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            firmware.download("r5c", self.directory)
        self.assertEqual(path.read_bytes(), b"existing")
