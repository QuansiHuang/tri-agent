"""工作区与回传的离线回归，仅使用 Windows 临时目录。"""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch


class MaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="tri-files-"))).resolve()
        stack.enter_context(
            patch.dict(
                os.environ,
                USERPROFILE=str(home),
                HOME=str(home),
                LOCALAPPDATA=str(home / "local"),
                APPDATA=str(home / "roaming"),
                DSH_HOME=str(home / "dsh-data"),
                CODEX_HOME=str(home / "codex-data"),
            )
        )
        stack.enter_context(patch.dict(sys.modules))
        for name in ("autodispatch", "desktop", "handoff", "tri_sessions"):
            sys.modules.pop(name, None)
        stack.enter_context(patch.object(sys, "path", sys.path[:]))
        scripts = Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        import autodispatch as auto

        for folder in (auto.ROOT, auto.handoff.STORE, auto.sessions.STATE, auto.sessions.HOME):
            if not folder.is_relative_to(home):
                raise RuntimeError("测试配置未隔离")
        cls.home = home
        cls.auto = auto
        cls.h = auto.handoff

    def setUp(self):
        self.root = self.home / self._testMethodName
        self.root.mkdir()

    def test_management_directories_outside_default_locations(self):
        for label in ("DSH_HOME", "CODEX_HOME"):
            managed = Path(os.environ[label])
            managed.mkdir()
            (managed / "session.json").write_bytes(b"synthetic")
            for base in (self.home, managed):
                for name in ("session.json", "new/auth.json"):
                    rel = str((managed / name).relative_to(base))
                    with self.subTest(label=label, rel=rel), self.assertRaises(ValueError):
                        self.auto.scoped_file(base, rel)
            sibling = managed.name + "-docs/index.md"
            self.assertEqual(self.auto.scoped_file(self.home, sibling), (self.home / sibling, None))

    def test_credential_files_never_reach_the_reader(self):
        for name in (
            ".env.local",
            ".ENV.production.local",
            ".git-credentials",
            ".npmrc",
            ".pypirc",
            "_netrc",
            ".netrc",
            ".aws/credentials",
        ):
            path = self.root / "src" / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"dummy")
            with self.subTest(name=name), patch.object(Path, "open") as reader:
                reader.side_effect = AssertionError("不应读取凭据")
                with self.assertRaises(ValueError):
                    self.auto.scoped_file(self.root, "src/" + name)
                reader.assert_not_called()
                with self.assertRaises(ValueError):
                    self.auto.scoped_file(self.root, "new/" + name)
        for name in (".env.example", ".env.template", ".env.sample", ".environment", "npmrc.md"):
            self.assertEqual(self.auto.scoped_file(self.root, name), (self.root / name, None))

    def test_missing_output_cannot_turn_into_a_windows_short_name(self):
        # 在启用短文件名的卷上，派发新建的 .tri-agent 可以占用 TRI-AG~1。
        for rel in ("tri-ag~1/task.txt", "out/GIT~2/config", "out/REPORT~1.TXT", "a/资~1.txt"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                self.auto.scoped_file(self.root, rel)
        for rel in ("release~draft.md", "file~1.long", "docs/subfolder~1.txt"):
            self.assertEqual(self.auto.scoped_file(self.root, rel), (self.root / rel, None))
        literal = self.root / "file~1.txt"
        literal.write_bytes(b"literal")
        self.assertIsNotNone(self.auto.scoped_file(self.root, literal.name)[1])

    def test_in_place_and_shared_reads_must_agree(self):
        path = self.root / "shared.txt"
        original = self.auto.scoped_file
        for editable in (True, False):
            rows = {"agy": {"cwd": self.root}}
            tasks = {"agy": {"inputs": [path.name]}}
            if editable:
                tasks["agy"]["outputs"] = [path.name]
            else:
                rows["dsh"] = {"cwd": self.root}
                tasks["dsh"] = {"inputs": [path.name.upper()]}
            snapshots = {"prior": {"keep": "unchanged"}}
            path.write_bytes(b"before")

            def changing(root, rel):
                result = original(root, rel)
                path.write_bytes(b"after")
                return result

            with self.subTest(editable=editable), patch.object(
                self.auto, "scoped_file", side_effect=changing
            ):
                with self.assertRaisesRegex(ValueError, "变化"):
                    self.auto.scope(rows, tasks, input_snapshots=snapshots)
                self.assertEqual(snapshots, {"prior": {"keep": "unchanged"}})
            rules = self.auto.scope(rows, tasks, input_snapshots=snapshots)
            digest = snapshots["agy"][path.name]
            if editable:
                self.assertEqual(rules["agy"]["outputs"][path.name], digest)
            else:
                self.assertEqual(snapshots["dsh"][path.name.upper()], digest)

    def handoff(self, keys=("agy",)):
        tasks = {key: {"task": "合成样例"} for key in keys}
        session = str(uuid.uuid4())
        rows = {
            key: {
                "title": key,
                "session": ("session-" if key == "dsh" else "") + session,
                "cwd": str(self.root),
            }
            for key in keys
        }
        job = self.h.submit(SimpleNamespace(ttl=60), prepared=tasks, locked=rows)
        row = job["workers"]["agy"]
        return job, row, Path(row["folder"]) / "reply.txt"

    def test_handoff_validation_precedes_all_receipts(self):
        job, row, reply = self.handoff(("agy", "dsh"))
        reply.write_bytes((row["token"] + "\nOK").encode())
        created = datetime.fromisoformat(job["created"])
        for changes in ({"token": ""}, {"status": "unknown"}, {"session": None}):
            sample = deepcopy(job)
            sample["workers"]["dsh"].update(changes)
            before = deepcopy(sample)
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.h.check(sample)
                self.assertEqual(sample, before)
        for ttl in (29, 901):
            sample = deepcopy(job)
            sample["expires"] = (created + timedelta(seconds=ttl)).isoformat()
            with self.subTest(ttl=ttl), self.assertRaises(ValueError):
                self.h.check(sample)
        for change in (None, "无时区", (created - timedelta(days=1)).isoformat()):
            sample = deepcopy(job)
            sample["workers"]["agy"].update(status="received", answer="OK", changed=change)
            with self.subTest(stamp=change), self.assertRaises(ValueError):
                self.h.check(sample)
        self.assertFalse(self.h.check(job))
        self.assertEqual(row["answer"], "OK")
        reply.unlink()
        self.assertFalse(self.h.check(job))
        self.assertEqual(row["answer"], "OK")

    def test_redirected_workspace_cannot_supply_a_reply(self):
        import _winapi

        for when in ("before", "settling"):
            base = self.home / self._testMethodName / when
            self.root = base / "workspace"
            self.root.mkdir(parents=True)
            job, row, reply = self.handoff()
            reply.write_bytes((row["token"] + "\nOK").encode())
            stamp = reply.stat().st_mtime_ns

            def redirect(*args):
                # 保留原文件号和内容，只替换工作区的上级目录。
                moved = base.with_name(when + "-moved")
                base.rename(moved)
                _winapi.CreateJunction(str(moved), str(base))
                self.addCleanup(base.rmdir)

            if when == "before":
                redirect()
            with self.subTest(when=when), patch.object(
                self.h.time, "sleep", side_effect=redirect if when == "settling" else None
            ), patch.object(self.h.time, "time_ns", return_value=stamp):
                with self.assertRaises(ValueError):
                    self.h.check(job)
                self.assertNotIn("answer", row)

    def test_equal_size_rewrite_with_same_timestamp_is_retried(self):
        job, row, reply = self.handoff()
        header = (row["token"] + "\n").encode()
        reply.write_bytes(header + b"success")
        before = reply.stat()

        def rewrite(delay):
            reply.write_bytes(header + b"BLOCKED")
            os.utime(reply, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = reply.stat()
            self.assertTrue(os.path.samestat(before, after))
            self.assertEqual(before.st_size, after.st_size)
            self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)

        with patch.object(self.h.time, "sleep", side_effect=rewrite), patch.object(
            self.h.time, "time_ns", return_value=before.st_mtime_ns
        ):
            self.assertFalse(self.h.check(job))
        self.assertEqual(row["status"], "waiting")
        self.assertNotIn("answer", row)
        self.assertTrue(self.h.check(job))
        self.assertEqual(row["answer"], "BLOCKED")

    def test_reply_requires_a_real_first_line_and_text_body(self):
        job, row, reply = self.handoff()
        token = row["token"]
        for content in (
            "\n" + token + "\nOK",
            " " + token + "\nOK",
            token + "\t\nOK",
            token + "\vOK",
            token + "\x1eOK",
            token + "\u2028OK",
            token + "\nOK\x00junk",
            token + "\n\ufeffBLOCKED",
            token + "\n**\u200bBLOCKED**",
        ):
            with self.subTest(content=repr(content)):
                reply.write_bytes(content.encode())
                sample = deepcopy(job)
                self.assertFalse(self.h.check(sample))
                self.assertEqual(sample["workers"]["agy"]["status"], "invalid")
                self.assertNotIn("answer", sample["workers"]["agy"])
        reply.write_bytes(("\ufeff" + token + "\r\nX\r\n\t中文").encode())
        self.assertTrue(self.h.check(job))
        self.assertEqual(row["answer"], "X\n\t中文")


if __name__ == "__main__":
    unittest.main()
