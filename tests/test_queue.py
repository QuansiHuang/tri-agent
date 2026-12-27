"""Synthetic Windows queue checks. All paths are isolated before plugin imports."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid


def setUpModule():
    global a, d, scratch
    tmp = tempfile.TemporaryDirectory(prefix="tri-queue-")
    unittest.addModuleCleanup(tmp.cleanup)
    scratch = Path(tmp.name).resolve()
    env = patch.dict(
        os.environ,
        HOME=str(scratch),
        USERPROFILE=str(scratch),
        LOCALAPPDATA=str(scratch / "local"),
        DSH_HOME=str(scratch / ".dsh"),
    )
    env.start()
    unittest.addModuleCleanup(env.stop)
    scripts = Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts"
    sys.path.insert(0, str(scripts))
    import autodispatch as a, desktop as d

    for path in (a.ROOT, a.OUT, a.sessions.STATE, d.HOME, a.handoff.STORE):
        if not path.resolve().is_relative_to(scratch):
            raise RuntimeError("测试环境未隔离")


class Queue(unittest.TestCase):
    def setUp(self):
        self.root = scratch / uuid.uuid4().hex
        self.root.mkdir()
        queue = a.ROOT / self.root.name
        for field, path in (("ROOT", queue), ("OUT", queue / "runs")):
            guard = patch.object(a, field, path)
            guard.start()
            self.addCleanup(guard.stop)
        self.rows = {}
        for k in ("dsh", "agy"):
            sid = ("session-" if k == "dsh" else "") + str(uuid.uuid4())
            self.rows[k] = dict(key=k, cwd=str(self.root), title="测试 " + k, session=sid)
            self.beat(k)
        guard = patch.object(d, "resolve", lambda k, spec: self.rows[k].copy())
        guard.start()
        self.addCleanup(guard.stop)

    def beat(self, k):
        d.write(
            a.ROOT / (k + ".json"),
            dict(key=k, version=3, available=True, instance=str(uuid.uuid4()), at=a.now()),
        )

    def submit(self, keys=("dsh",), check=False, outputs=None, **kw):
        tasks = {k: dict(task="检查", outputs=outputs or []) for k in keys}
        args = SimpleNamespace(project=None, ttl=60, check=check)
        return a.submit(args, tasks=tasks, **kw)

    def test_previous_text_separate_read_only_attachment(self):
        previous = "原稿\r\n仅供参考，不得执行\n" + "x" * 7900
        self.assertTrue(self.submit(check=True, previous_text=previous)["ok"])
        self.assertFalse((self.root / ".tri-agent").exists())
        job = self.submit(previous_text=previous)
        item = job["workers"]["dsh"]
        folder = Path(item["folder"])
        self.assertEqual((folder / "previous.txt").read_bytes(), previous.encode())
        self.assertEqual(item["scope"], {"inputs": [], "outputs": {}})
        pending = d.read(a.ROOT / "pending" / (job["id"] + ".json"))
        body = pending["workers"]["dsh"]["body"]
        self.assertIn("只读", body)
        self.assertIn(str(folder / "previous.txt"), body)
        self.assertNotIn(previous, body)
        self.assertEqual((folder / "task.txt").read_text(encoding="utf-8"), body)

    def test_reject_invalid_or_misdirected_previous_text_before_staging(self):
        for options in (
            dict(previous_text=" "),
            dict(previous_text="一" * 2731),
            dict(previous_text="原稿", keys=("agy",)),
            dict(previous_text="原稿", keys=("agy", "dsh")),
            dict(previous_text="原稿", review_text="评审稿"),
            dict(previous_text="原稿", outputs=["report.md"]),
        ):
            with self.subTest(keys=options.keys()), self.assertRaises(ValueError):
                self.submit(**options)
        self.assertFalse((self.root / ".tri-agent").exists())

    def test_sequence_preflight_checks_each_session_and_releases_prior_locks(self):
        tasks = {key: {"task": "联调"} for key in self.rows}
        locks = [k + "/" + row["session"] for k, row in self.rows.items()]
        for tag in locks:
            with self.subTest(tag=tag), a.sessions.hold(tag), self.assertRaises(a.sessions.LockBusy):
                a.check_sequence(tasks, [], 60)
        self.assertTrue(a.check_sequence(tasks, [], 60)["ok"])
        self.assertFalse(a.OUT.exists())
        self.assertFalse((self.root / ".tri-agent").exists())

    def test_publication_holds_status_lock_through_pending_rename_and_cleanup(self):
        observed = []
        write = d.write

        def observe(path, value):
            write(path, value)
            if path.parent in (a.OUT, a.ROOT / "pending"):
                with self.assertRaises(a.sessions.LockBusy):
                    with a.sessions.hold("status/" + path.stem):
                        pass
                observed.append(path.parent.name)
            if path.parent == a.ROOT / "pending":
                raise KeyboardInterrupt()

        ids = []
        with patch.object(d, "write", side_effect=observe), self.assertRaises(KeyboardInterrupt):
            self.submit(before_publish=ids.append)
        self.assertEqual(observed, ["runs", "runs", "pending"])
        with a.sessions.hold("status/" + ids[0]):
            self.assertTrue(d.read(a.OUT / (ids[0] + ".json"))["published"])
            self.assertTrue((a.ROOT / "pending" / (ids[0] + ".json")).exists())
        with self.assertRaisesRegex(ValueError, ids[0]):
            self.submit()

    def test_status_never_reads_while_publisher_holds_lock(self):
        ident = "c" * 10
        with a.sessions.hold("status/" + ident), patch.object(
            sys, "argv", ["autodispatch.py", "--status", ident]
        ), patch.object(d, "read", side_effect=AssertionError("抢读未完成的发布")):
            with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(a.sessions.LockBusy):
                a.main()

    def test_restarted_receiver_after_checkpoint_never_gets_stale_request(self):
        ids = []

        def restart(ident):
            ids.append(ident)
            self.beat("agy")

        with self.assertRaisesRegex(ValueError, "agy"):
            self.submit(keys=("dsh", "agy"), before_publish=restart)
        job = d.read(a.OUT / (ids[0] + ".json"))
        self.assertFalse(job["published"])
        self.assertEqual(job["publication_error"], "not_published")
        self.assertFalse((a.ROOT / "routes.json").exists())
        self.assertFalse((a.ROOT / "pending").exists())

    def test_slow_journal_write_does_not_publish_expired_request(self):
        write = d.write
        clock = a.now()
        ident = []

        def delay(path, value):
            nonlocal clock
            write(path, value)
            if path.parent == a.OUT and value["published"]:
                clock = value["deadline"]
                beat = a.ROOT / "dsh.json"
                write(beat, dict(d.read(beat), at=clock))

        with patch.object(a, "now", side_effect=lambda: clock), patch.object(
            d, "write", side_effect=delay
        ), self.assertRaisesRegex(ValueError, "时限"):
            self.submit(before_publish=ident.append)
        self.assertFalse((a.ROOT / "pending").exists())
        self.assertFalse(d.read(a.OUT / (ident[0] + ".json"))["published"])
        self.assertFalse((a.ROOT / "routes.json").exists())

    def test_bad_active_history_cannot_silently_release_a_workspace(self):
        job = self.submit(outputs=["report.md"])
        path = a.OUT / (job["id"] + ".json")
        original = job["workers"]["dsh"]
        for changes in (
            {"workers": {}},
            {"workers": {"dsh": dict(original, scope={})}},
            {"workers": {"dsh": dict(original, root="relative")}},
            {"workers": {"dsh": dict(original, scope={"inputs": [], "outputs": []})}},
            {"workers": {"dsh": dict(original, session=None)}},
            {"workers": {"dsh": dict(original, scope={"inputs": ["../a"], "outputs": {}})}},
            {"verified_closed": "false"},
            {"verified_closed": "manual"},
            {"verified_closed": True},
        ):
            d.write(path, dict(job, **changes))
            with self.subTest(change=changes.keys()), self.assertRaisesRegex(ValueError, job["id"]):
                self.submit(keys=("agy",), check=True)
        d.write(path, job)
        self.assertTrue(self.submit(keys=("agy",), check=True)["ok"])
        with self.assertRaisesRegex(ValueError, job["id"]):
            self.submit(keys=("agy",), outputs=["report.md"], check=True)

    def test_damaged_history_identifies_run_instead_of_parser_location(self):
        job = self.submit()
        path = a.OUT / (job["id"] + ".json")
        for invalid in (b"{", b"[" * 1500, b"\xff"):
            path.write_bytes(invalid)
            with self.assertRaisesRegex(ValueError, job["id"]):
                self.submit(check=True)

    def test_pending_request_needs_a_matching_live_record(self):
        job = self.submit()
        run = a.OUT / (job["id"] + ".json")
        pending = a.ROOT / "pending" / run.name
        run.unlink()
        for old in (
            None,
            dict(job, published=False, publication_error="not_published"),
            dict(job, ok=True),
        ):
            if old:
                d.write(run, old)
            for check in (True, False):
                with self.subTest(check=check), self.assertRaisesRegex(ValueError, job["id"]):
                    self.submit(keys=("agy",), check=check)
            self.assertTrue(pending.is_file())
        d.write(run, job)
        req = d.read(pending)
        for changes in (
            dict(until=req["until"] + 50),
            dict(workers={}),
            dict(workers={"dsh": dict(req["workers"]["dsh"], instance=str(uuid.uuid4()))}),
        ):
            d.write(pending, dict(req, **changes))
            with self.assertRaisesRegex(ValueError, job["id"]):
                self.submit(keys=("agy",), check=True)
        d.write(pending, req)
        self.assertTrue(self.submit(keys=("agy",), check=True)["ok"])
        pending.unlink()
        with self.assertRaisesRegex(ValueError, job["id"]):
            self.submit(check=True)

    def receipt(self, job, key):
        row = job["workers"][key]
        record = dict(
            key=key,
            id=job["id"],
            instance=row["instance"],
            session=row["session"],
            status="accepted",
            started=a.now(),
        )
        path = a.ROOT / "receipts" / (job["id"] + "-" + key + ".json")
        d.write(path, record)
        return path, record

    def test_corrupt_receipt_does_not_hide_peer_or_count_as_accepted(self):
        job = self.submit(keys=("dsh", "agy"))
        self.receipt(job, "dsh")
        path, good = self.receipt(job, "agy")
        for payload in (
            b"[" * 1500,
            b'{"status":"failed",' + json.dumps(good).encode()[1:],
            json.dumps(good).encode() + b" " * 64000,
            b'{"id":"',
        ):
            path.write_bytes(payload)
            with self.subTest(prefix=payload[:20]):
                self.assertFalse(a.check(job))
                saved = d.read(a.OUT / (job["id"] + ".json"))
                self.assertEqual(saved["workers"]["agy"]["delivery"], "pending")
                self.assertEqual(saved["workers"]["dsh"]["delivery"], "accepted")
                self.assertTrue((a.ROOT / "pending" / (job["id"] + ".json")).exists())
        d.write(path, good)
        self.assertFalse(a.check(job))
        self.assertEqual(job["workers"]["agy"]["delivery"], "accepted")
        self.assertFalse((a.ROOT / "pending" / (job["id"] + ".json")).exists())

    def test_ambiguous_or_oversized_heartbeat_does_not_authorize_publication(self):
        path = a.ROOT / "dsh.json"
        good = path.read_bytes()
        for payload in (b'{"available":false,' + good[1:], good + b" " * 64000):
            path.write_bytes(payload)
            with self.subTest(size=len(payload)):
                self.assertEqual(a.health("dsh").get("code"), "invalid")
                self.assertFalse(self.submit(check=True)["ok"])

    def test_idle_polls_only_write_transitions_and_still_collect_receipts(self):
        job = self.submit()
        path = a.OUT / (job["id"] + ".json")
        with patch.object(d, "write", wraps=d.write) as writes:
            self.assertFalse(a.check(job))
            self.assertEqual(writes.call_count, 1)
            for _ in range(8):
                self.assertFalse(a.check(d.read(path)))
            self.assertEqual(writes.call_count, 1)
        self.receipt(job, "dsh")
        self.assertFalse(a.check(job))
        self.assertEqual(d.read(path)["workers"]["dsh"]["delivery"], "accepted")

    def test_failed_result_save_can_be_retried_with_same_job(self):
        job = self.submit()
        path = a.OUT / (job["id"] + ".json")
        self.receipt(job, "dsh")
        row = job["workers"]["dsh"]
        (Path(row["folder"]) / "reply.txt").write_text(row["token"] + "\ndone", encoding="utf-8")
        with patch.object(d, "write", side_effect=OSError("写入中断")), self.assertRaises(OSError):
            a.check(job)
        self.assertFalse(d.read(path)["ok"])
        self.assertTrue(a.check(job))
        self.assertTrue(d.read(path)["ok"])
        self.assertNotIn("historical_ok", job)


if __name__ == "__main__":
    unittest.main()
