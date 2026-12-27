"""Offline Windows task-file checks in a disposable profile."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


class ScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory(prefix="tri-scope-")
        cls.addClassCleanup(work.cleanup)
        cls.home = Path(work.name).resolve()
        scripts = Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        cls.addClassCleanup(sys.path.remove, str(scripts))
        profile = patch.dict(
            os.environ,
            HOME=str(cls.home),
            USERPROFILE=str(cls.home),
            LOCALAPPDATA=str(cls.home / "data"),
            DSH_HOME=str(cls.home / ".dsh"),
        )
        profile.start()
        cls.addClassCleanup(profile.stop)
        import autodispatch

        cls.auto = autodispatch
        for path in (autodispatch.ROOT, autodispatch.handoff.STORE, autodispatch.sessions.STATE):
            if not path.is_relative_to(cls.home):
                raise RuntimeError("Tests need an isolated profile")

    def setUp(self):
        self.root = self.home / self._testMethodName
        self.root.mkdir()

    def test_windows_segments(self):
        for rel in (
            "new/CON/file",
            "new/LpT².txt/file",
            "new/aux .log/file",
            "new/COM1.md",
            "new/CONOUT$/file",
            "new/part./file",
            "new/part /file",
            "new/doc.",
            "new/doc ",
            "new/doc/",
            "new/doc/.",
            "new/?.txt",
            "new/a|b",
            "new/a<b",
            "new/a>b",
            'new/a"b',
            "new/*.txt",
            "new/file:stream",
            "new/../other",
            "new/\ud800",
            "new/" + "📝" * 128,
        ):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                self.auto.scoped_file(self.root, rel)
        for rel in ("中文 目录/计划 草案.txt", r".\项目\COM10.txt", "auxiliary/read.me"):
            self.assertEqual(self.auto.scoped_file(self.root, rel), (self.root / rel, None))

    def test_management_subtrees(self):
        for rel in (
            "nested/.TRI-agent/job/reply.txt",
            "nested/.git/config",
            "data/tri-agent/v2/project.json",
            "data/tri-agent/v3/routes.json",
            "data/tri-agent/desktop/handoffs/job.json",
        ):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                self.auto.scoped_file(self.home, rel)
        for rel in ("nested/.tri-agent-docs/guide.md", "other/tri-agent/README.md"):
            self.assertEqual(self.auto.scoped_file(self.home, rel), (self.home / rel, None))

    def test_output_parents(self):
        (self.root / "file").write_bytes(b"existing")
        for rel in ("file/child.txt", "file/sub/child.txt"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                self.auto.scoped_file(self.root, rel)
        with self.assertRaises(ValueError):
            self.auto.scoped_file(self.root / "gone", "child.txt")
        rel = "new/sub/child.txt"
        self.assertEqual(self.auto.scoped_file(self.root, rel), (self.root / rel, None))
        self.assertFalse((self.root / "new").exists())

    def test_junction_parent(self):
        import _winapi

        target = self.root / "target"
        target.mkdir()
        link = self.root / "junction"
        _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(link.rmdir)
        with self.assertRaises(ValueError):
            self.auto.scoped_file(self.root, "junction/new.txt")
        target.rmdir()
        with self.assertRaises(ValueError):
            self.auto.scoped_file(self.root, "junction/new.txt")

    def test_file_directory_collisions(self):
        rows = {key: {"cwd": self.root} for key in ("agy", "dsh")}
        for parent, child in (("Result", "result/sub/file.txt"), (r"out\file.txt", "OUT")):
            for split in (True, False):
                tasks = {"agy": {"outputs": [parent]}, "dsh": {}}
                tasks["dsh" if split else "agy"].setdefault("outputs", []).append(child)
                with self.subTest(parent=parent, split=split), self.assertRaises(ValueError):
                    self.auto.scope(rows, tasks)
        tasks = {"agy": {"outputs": ["out", "docs/a"]}, "dsh": {"outputs": ["out2/result", "docs/b"]}}
        self.assertEqual(list(self.auto.scope(rows, tasks)["agy"]["outputs"]), ["out", "docs/a"])

    def test_duplicate_references_and_in_place_edits(self):
        folder = self.root / "src"
        folder.mkdir()
        (folder / "a.txt").write_bytes(b"original")
        rows = {"dsh": {"cwd": self.root}}
        name = "src/a.txt"
        for spec in (
            {"inputs": [name, name]},
            {"inputs": [name, "./src/a.txt"]},
            {"outputs": [name, name]},
            {"outputs": ["new/a", r"NEW\a"]},
            {"inputs": [name], "outputs": [r"SRC\a.txt"]},
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                self.auto.scope(rows, {"dsh": spec})
        spec = {"inputs": [name], "outputs": [name]}
        rules = self.auto.scope(rows, {"dsh": spec})
        self.assertEqual(
            rules["dsh"], {"inputs": [name], "outputs": {name: hashlib.sha256(b"original").hexdigest()}}
        )
        rows["agy"] = {"cwd": folder}
        shared = {"dsh": {"inputs": [name]}, "agy": {"inputs": ["A.txt"]}}
        self.assertEqual(self.auto.scope(rows, shared)["agy"]["inputs"], ["A.txt"])
        shared["dsh"] = spec
        with self.assertRaises(ValueError):
            self.auto.scope(rows, shared)

    def test_digest_changes(self):
        from contextlib import contextmanager
        from unittest.mock import Mock

        path = self.root / "source.txt"
        original_open = Path.open
        for when in ("before_open", "while_reading", "after_close", "short_read"):
            path.write_bytes(b"original")
            replacement = self.root / "replacement"
            replacement.write_bytes(b"modified")
            stamp = path.stat().st_mtime_ns
            os.utime(replacement, ns=(stamp, stamp))

            @contextmanager
            def changing_open(target, mode):
                if when == "before_open":
                    replacement.replace(target)
                with original_open(target, mode) as stream:

                    def read(size):
                        if when == "short_read":
                            return b""
                        chunk = stream.read(size)
                        if chunk == b"original" and when == "while_reading":
                            with original_open(target, "ab") as writer:
                                writer.write(b"!")
                        return chunk

                    wrapper = Mock(wraps=stream)
                    wrapper.read.side_effect = read
                    yield wrapper
                if when == "after_close":
                    replacement.replace(target)

            with self.subTest(when=when), patch.object(Path, "open", changing_open):
                with self.assertRaises(ValueError):
                    self.auto.scoped_file(self.root, path.name)

    def test_digest_stable_files(self):
        path = self.root / "file.bin"
        for data in (b"", b"x" * (1024 * 1024 + 1)):
            path.write_bytes(data)
            self.assertEqual(
                self.auto.scoped_file(self.root, path.name), (path, hashlib.sha256(data).hexdigest())
            )
        os.link(path, self.root / "second.bin")
        with self.assertRaises(ValueError):
            self.auto.scoped_file(self.root, path.name)


if __name__ == "__main__":
    unittest.main()
