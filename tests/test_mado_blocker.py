"""Mado's ad blocker: loaded only when in place, and a download that fails its hash is refused."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class Blocker(unittest.TestCase):
    def test_loaded_only_when_present(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"KUHAKU_MADO_DATA": d}):
                import importlib

                import browser_engine as be

                be = importlib.reload(be)
                with mock.patch.object(be.subprocess, "Popen") as popen:
                    arg = next(a for a in be.flags(100, 100, 0, 0) if a.startswith("--load-extension="))
                    self.assertNotIn("ublock", arg)
                    popen.assert_called_once()
                (be.BLOCKER).mkdir(parents=True)
                (be.BLOCKER / "manifest.json").write_text("{}")
                arg = next(a for a in be.flags(100, 100, 0, 0) if a.startswith("--load-extension="))
                self.assertIn(str(be.BLOCKER), arg)

    def test_hash_mismatch_refused(self):
        import browser_engine as be

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"not the release"

        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch.object(be, "BLOCKER", Path(d) / "ublock-lite-x"),
                mock.patch("urllib.request.urlopen", return_value=R()),
            ):
                with self.assertRaises(ValueError):
                    be.fetch_blocker()
            self.assertFalse((Path(d) / "ublock-lite-x").exists())


if __name__ == "__main__":
    unittest.main()
