"""Check which executable the optional observer recognises. Never start the observer."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = (
    Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts/focus_watch.py"
)


class FocusConfig(unittest.TestCase):
    def identify(self, path):
        spec = importlib.util.spec_from_file_location("observer", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        def image(handle, flags, buf, n):
            buf.value = str(path)
            return True

        with patch.multiple(
            mod,
            process=lambda *args: 1,
            openproc=lambda *args: 1,
            image=image,
            close=lambda *args: True,
            getowner=lambda *args: 0,
            classname=lambda *args: 0,
            styles=lambda *args: 0,
            iconic=lambda *args: False,
        ):
            return mod.describe(1)["app"]

    def test_preserve_custom_location_without_putting_it_in_source(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
            os.environ.pop("TRI_AGENT_DSH_EXE", None)
            config = Path(folder) / "tri-agent/focus/dsh-path.txt"
            config.parent.mkdir(parents=True)
            old = Path(folder) / "开发工具/DeepSeek Harness.exe"
            config.write_text(str(old) + "\n", encoding="utf-8-sig")
            self.assertEqual(self.identify(old), "dsh")
            override = Path(folder) / "new/DeepSeek Harness.exe"
            os.environ["TRI_AGENT_DSH_EXE"] = str(override)
            self.assertEqual(self.identify(override), "dsh")
            self.assertEqual(self.identify(old), "other")

    def test_unusable_path_does_not_identify_an_unrelated_application(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
            os.environ.pop("TRI_AGENT_DSH_EXE", None)
            config = Path(folder) / "tri-agent/focus/dsh-path.txt"
            config.parent.mkdir(parents=True)
            for val in ("relative.exe", "abc\nx", str(Path(folder) / "other.exe")):
                config.write_text(val, encoding="utf8")
                self.assertEqual(self.identify(val), "other")
                self.assertEqual(
                    self.identify(Path(folder) / "Programs/DeepSeek Harness/DeepSeek Harness.exe"),
                    "dsh",
                )


if __name__ == "__main__":
    unittest.main()
