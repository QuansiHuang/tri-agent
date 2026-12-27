"""Black-box queue tests with synthetic local files. No desktop hosts or model calls."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts"


class Dispatch(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="tri-dispatch-")
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.root = self.home / "简易 项目"
        self.root.mkdir()
        env = patch.dict(
            os.environ,
            LOCALAPPDATA=str(self.home / "local"),
            USERPROFILE=str(self.home),
            DSH_HOME=str(self.home / ".dsh"),
            HOME=str(self.home),
        )
        env.start()
        self.addCleanup(env.stop)
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import autodispatch as auto
        import desktop, handoff, tri_sessions

        self.a, self.d = auto, desktop
        base = Path(os.environ["LOCALAPPDATA"]) / "tri-agent"
        # Also isolate repeated cases when another suite already imported these modules.
        for module, field, path in (
            (tri_sessions, "HOME", self.home),
            (tri_sessions, "STATE", base / "v2"),
            (desktop, "HOME", base / "desktop"),
            (handoff, "STORE", base / "desktop/handoffs"),
            (auto, "ROOT", base / "v3"),
            (auto, "OUT", base / "v3/runs"),
        ):
            guard = patch.object(module, field, path)
            guard.start()
            self.addCleanup(guard.stop)
        self.ref = {}
        for k in ("dsh", "agy"):
            sid = ("session-" if k == "dsh" else "") + str(uuid.uuid4())
            self.ref[k] = {"title": "测试 " + k, "session": sid, "cwd": str(self.root)}
            self.beat(k)
        dsh = self.home / ".dsh"
        sid = self.ref["dsh"]["session"]
        (dsh / "sessions" / "sample" / sid).mkdir(parents=True)
        desktop.write(
            dsh / "storages/session_projcache/sessions" / (sid + ".json"),
            {
                "record": {
                    "identity": {"sessionId": sid, "cwd": str(self.root), "createdAt": 1700000000000},
                    "rows": {"title": {"val": "测试 dsh"}},
                }
            },
        )
        db = self.home / ".gemini/antigravity/conversation_summaries.db"
        db.parent.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute(
                """CREATE TABLE conversation_summaries (conversation_id, title,
                          last_modified_time, workspace_uris, status, not_fully_idle, parent_conversation_id)"""
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    self.ref["agy"]["session"],
                    "测试 agy",
                    1700000000000,
                    json.dumps([self.root.as_uri()]),
                    "IDLE",
                    0,
                    "",
                ),
            )
            conn.commit()
        self.binding = desktop.HOME / "projects" / tri_sessions.project_file("demo").name
        desktop.write(self.binding, {"project": "demo", "workers": self.ref})

    def beat(self, key, **fields):
        value = dict(key=key, version=3, available=True, at=self.a.now(), instance=str(uuid.uuid4()))
        value.update(fields)
        self.d.write(self.a.ROOT / (key + ".json"), value)
        return value

    def issue(self, tasks=None, key="dsh", project=None, check=False, **kwargs):
        plan = {key: dict(self.ref[key], task="检查交付")} if tasks is None else tasks
        return self.a.submit(
            SimpleNamespace(ttl=60, project=project, check=check), tasks=plan, **kwargs
        )

    def assert_no_work(self):
        for folder in (self.a.OUT, self.a.ROOT / "pending", self.root / ".tri-agent"):
            self.assertFalse(list(folder.glob("*")), folder.name)

    def reply(self, job, key="dsh", status="accepted", answer="done", **fields):
        row = job["workers"][key]
        receipt = dict(
            id=job["id"],
            key=key,
            instance=row["instance"],
            session=row["session"],
            started=self.a.now(),
            status=status,
        )
        receipt.update(fields)
        self.d.write(self.a.ROOT / "receipts" / (job["id"] + "-" + key + ".json"), receipt)
        if answer is not None:
            (Path(row["folder"]) / "reply.txt").write_text(
                row["token"] + "\n" + answer, encoding="utf-8"
            )

    def test_project_never_replaces_explicit_directory(self):
        for check in (True, False):
            tasks = {"dsh": {"cwd": str(self.home), "task": "test"}}
            with self.subTest(check=check), self.assertRaises(ValueError):
                self.issue(tasks, project="demo", check=check)
        self.assert_no_work()

    def test_project_rejects_a_different_explicit_binding(self):
        original = self.d.read(self.binding)
        original["workers"]["dsh"]["session"] = "session-" + str(uuid.uuid4())
        self.d.write(self.binding, original)
        with self.assertRaises(ValueError):
            self.issue(project="demo")
        self.assert_no_work()

    def test_plan_is_reusable_after_resolution(self):
        tasks = {"dsh": {"task": "test"}}
        result = self.issue(tasks, project="demo", check=True)
        self.assertTrue(result["ok"])
        self.assertEqual(tasks, {"dsh": {"task": "test"}})
        self.assertEqual(result["targets"]["dsh"]["cwd"], str(self.root))
        self.assert_no_work()

    def test_preflight_refuses_a_session_with_an_active_job(self):
        first = self.issue()
        with self.assertRaisesRegex(ValueError, first["id"]):
            self.issue(check=True)
        self.assertEqual([p.stem for p in self.a.OUT.glob("*.json")], [first["id"]])

    def test_independent_submissions_cannot_race_over_one_file(self):
        (self.root / "src.txt").write_text("source")
        self.issue({"agy": dict(self.ref["agy"], task="review", inputs=["src.txt"])})
        for dry_run in (True, False):
            with self.subTest(check=dry_run), self.assertRaises(ValueError):
                self.issue(
                    {"dsh": dict(self.ref["dsh"], task="edit", outputs=["SRC.txt"])}, check=dry_run
                )
        # Two readers may share the same file in separate processes.
        self.assertTrue(
            self.issue({"dsh": dict(self.ref["dsh"], task="read", inputs=["src.txt"])})["published"]
        )

    def test_pending_output_cannot_be_another_jobs_parent_directory(self):
        self.issue({"agy": dict(self.ref["agy"], task="edit", outputs=["subdir/file.py"])})
        with self.assertRaises(ValueError):
            self.issue({"dsh": dict(self.ref["dsh"], task="edit", outputs=["subdir"])})
        self.assertTrue(
            self.issue({"dsh": dict(self.ref["dsh"], task="edit", outputs=["subdir/other.py"])})[
                "published"
            ]
        )

    def test_receiver_health_explains_offline_state_and_invalid_clock(self):
        path = self.a.ROOT / "dsh.json"
        path.unlink()
        self.assertEqual(self.a.health("dsh").get("code"), "missing")
        path.write_text("{")
        self.assertEqual(self.a.health("dsh").get("code"), "invalid")
        for fields, reason in (
            ({"at": self.a.now() - 17000}, "stale"),
            ({"at": self.a.now() + 60000}, "clock_skew"),
            ({"at": float("nan")}, "invalid"),
            ({"version": 4}, "incompatible"),
            ({"instance": "not-a-session"}, "invalid"),
            ({"available": False}, "unavailable"),
        ):
            with self.subTest(fields=fields):
                self.beat("dsh", **fields)
                state = self.a.health("dsh")
                self.assertFalse(state["ready"])
                self.assertEqual(state.get("code"), reason)
                self.assertNotIn("instance", state)
        self.beat("dsh", routesLimit=4194304)
        info = self.a.health("dsh")
        self.assertTrue(info["ready"])
        self.assertEqual(info.get("routes_limit"), 4194304)
        self.beat("dsh", routesLimit=1 << 32)
        self.assertLessEqual(self.a.health("dsh")["routes_limit"], 4194304)
        self.assert_no_work()

    def test_route_capacity_checked_in_bytes_before_any_task_is_created(self):
        path = self.a.ROOT / "routes.json"
        routes = {
            "dsh": {
                ("session-" + str(uuid.uuid4())): {"title": "分析" * 50, "cwd": str(self.root)}
                for _ in range(150)
            }
        }
        self.d.write(path, routes)
        original = path.read_bytes()
        self.assertGreater(len(original), 64000)
        self.assertLess(len(original.decode("utf-8")), 64000)
        for check in (True, False):
            with self.subTest(check=check), self.assertRaisesRegex(ValueError, "路由"):
                self.issue(check=check)
        self.assert_no_work()
        self.assertEqual(path.read_bytes(), original)
        self.beat("dsh", routesLimit=4194304)
        self.beat("agy", routesLimit=4194304)
        self.assertTrue(self.issue(check=True)["ok"])
        self.assertTrue(self.issue()["published"])
        self.assertEqual(len(self.d.read(path)["dsh"]), 151)

    def test_invalid_routes_never_stage_work(self):
        path = self.a.ROOT / "routes.json"
        for malformed in ([], {"dsh": []}, {"other": {}}):
            self.d.write(path, malformed)
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError, "路由"):
                self.issue(check=True)
        self.assert_no_work()

    def test_dispatch_cutoff_never_exceeds_reply_deadline(self):
        import datetime as dt

        when = dt.datetime(2026, 8, 5, 8, 0, 2, 987000, tzinfo=dt.timezone.utc)
        with patch.object(self.a.handoff, "now", return_value=when), patch.object(
            self.a, "now", return_value=int(when.timestamp() * 1000)
        ):
            self.beat("dsh")
            job = self.a.submit(
                SimpleNamespace(ttl=30, project=None, check=False),
                tasks={"dsh": dict(self.ref["dsh"], task="work")},
            )
        cutoff = int(dt.datetime.fromisoformat(job["expires"]).timestamp() * 1000)
        self.assertLessEqual(job["deadline"], cutoff)
        request = self.d.read(self.a.ROOT / "pending" / (job["id"] + ".json"))
        self.assertEqual(request["until"], job["deadline"])

    def test_preflight_measures_the_complete_serialized_request(self):
        row = dict(self.ref["dsh"], title="新" * 24000, key="dsh")
        with patch.object(self.d, "resolve", return_value=row):
            self.beat("dsh", routesLimit=4194304)
            self.beat("agy", routesLimit=4194304)
            with self.assertRaisesRegex(ValueError, "长度|过长|容量"):
                self.issue(check=True)
        self.assert_no_work()

    def test_incompatible_or_too_long_review_is_rejected_before_staging(self):
        with self.assertRaises(ValueError):
            self.issue(review_text="wrong host")
        self.assert_no_work()
        with self.assertRaises(ValueError):
            self.issue(key="agy", review_text="字" * 3000, check=True)
        self.assert_no_work()

    def test_publication_failure_leaves_neither_orphans_nor_a_changed_route(self):
        original = {"agy": {}}
        self.d.write(self.a.ROOT / "routes.json", original)
        write = self.d.write

        def interrupt(path, data):
            if path.parent == self.a.ROOT / "pending":
                raise OSError("disk offline")
            write(path, data)

        with patch.object(self.d, "write", side_effect=interrupt), self.assertRaises(OSError):
            self.issue(key="agy", review_text="only for review")
        self.assert_no_work()
        self.assertEqual(self.d.read(self.a.ROOT / "routes.json"), original)

    def test_existing_run_and_receipt_identifiers_are_never_recycled(self):
        first = "a" * 10
        second = "b" * 10
        paths = [self.a.OUT / (first + ".json"), self.a.ROOT / "receipts" / (second + "-agy.json")]
        for ident, path in zip([first, second], paths):
            self.d.write(path, {"ok": True, "id": ident})
            with patch.object(
                self.a.handoff.secrets, "token_hex", side_effect=lambda n: ident if n == 5 else "1" * 12
            ):
                with self.subTest(id=ident), self.assertRaises(FileExistsError):
                    self.issue()
            self.assertEqual(self.d.read(path), {"ok": True, "id": ident})
        self.assertFalse(list((self.root / ".tri-agent").glob("*")))

    def test_failed_publish_after_cycle_checkpoint_can_be_reconciled(self):
        ids = []
        write = self.d.write

        def interrupt(path, data):
            if path.parent == self.a.ROOT / "pending":
                raise OSError("disk offline")
            write(path, data)

        with patch.object(self.d, "write", side_effect=interrupt), self.assertRaises(OSError):
            self.issue(before_publish=ids.append)
        self.assertEqual(len(ids), 1)
        job = self.d.read(self.a.OUT / (ids[0] + ".json"))
        self.assertFalse(job["published"])
        self.assertTrue(self.a.check(job))
        self.assertEqual(job["workers"]["dsh"]["delivery"], "failed")
        self.assertFalse(job["ok"])
        self.assertFalse(list((self.a.ROOT / "pending").glob("*")))

    def test_read_only_input_changes_block_single_and_parallel_success(self):
        spec = self.root / "spec.md"
        spec.write_text("criteria")
        tasks = {k: dict(v, task="review", inputs=["spec.md"]) for k, v in self.ref.items()}
        job = self.issue(tasks)
        spec.write_text("new criteria")
        for k in self.ref:
            self.reply(job, k)
        self.assertTrue(self.a.check(job))
        self.assertFalse(job["ok"])
        for worker in job["workers"].values():
            self.assertEqual(worker["status"], "blocked")
            self.assertEqual(worker.get("changed_inputs"), ["spec.md"])
        # A later restoration cannot turn the old review into an approval.
        spec.write_text("criteria")
        self.assertTrue(self.a.check(job))
        self.assertFalse(job["ok"])

    def test_in_place_output_is_not_mistaken_for_a_read_only_document(self):
        for name in ("data.txt", "terms.txt"):
            (self.root / name).write_text("before")
        job = self.issue(
            {
                "dsh": dict(
                    self.ref["dsh"],
                    task="update",
                    inputs=["data.txt", "terms.txt"],
                    outputs=["data.txt"],
                )
            }
        )
        (self.root / "data.txt").write_text("after")
        self.reply(job)
        self.assertTrue(self.a.check(job))
        self.assertTrue(job["ok"])
        (self.root / "terms.txt").unlink()
        self.a.check(job)
        self.assertFalse(job["ok"])
        self.assertEqual(job["workers"]["dsh"].get("changed_inputs"), ["terms.txt"])

    def test_reply_file_does_not_end_the_wait_before_receiver_acknowledgement(self):
        job = self.issue()
        self.reply(job, status="claim")
        self.assertFalse(self.a.check(job))
        self.assertFalse(job["ok"])
        self.assertTrue((self.a.ROOT / "pending" / (job["id"] + ".json")).is_file())
        self.reply(job, status="accepted")
        self.assertTrue(self.a.check(job))
        self.assertTrue(job["ok"])

    def test_malformed_and_future_receipts_are_not_success_or_crashes(self):
        job = self.issue()
        self.reply(job)
        path = self.a.ROOT / "receipts" / (job["id"] + "-dsh.json")
        good = self.d.read(path)
        for malformed in (
            [1],
            dict(good, status="complete"),
            dict(good, status=[]),
            dict(good, started=good["started"] + 15000),
            dict(good, finished=good["started"] - 1),
            {n: v for n, v in good.items() if n != "status"},
        ):
            with self.subTest(receipt=type(malformed).__name__):
                self.d.write(path, malformed)
                self.assertFalse(self.a.check(job))
                self.assertFalse(job["ok"])
                self.assertEqual(job["workers"]["dsh"]["delivery"], "pending")
        self.d.write(path, good)
        self.assertTrue(self.a.check(job))
        self.assertTrue(job["ok"])

    def test_failed_or_uncertain_receipt_ends_wait_without_accepting(self):
        for k, status in (("agy", "unconfirmed"), ("dsh", "failed")):
            job = self.issue(key=k)
            self.reply(job, key=k, status=status, answer=None)
            self.assertTrue(self.a.check(job))
            self.assertFalse(job["ok"])
            self.assertEqual(job["workers"][k]["delivery"], status)

    def close_request(self, job, **override):
        request = dict(job=job["id"], verified_idle=True, evidence="原任务已停止，已核实桌面回传")
        request.update(override)
        path = self.home / "close.json"
        self.d.write(path, request)
        with patch.object(
            sys, "argv", ["autodispatch.py", "--close", str(path)]
        ), contextlib.redirect_stdout(io.StringIO()) as out:
            result = self.a.main()
            self.assertEqual(result, 0)
            return json.loads(out.getvalue())

    def test_expiry_does_not_authorize_a_second_send(self):
        import datetime as dt

        job = self.issue()
        self.reply(job, status="unconfirmed", answer=None)
        self.a.check(job)
        later = self.a.handoff.now() + dt.timedelta(hours=1)
        with patch.object(self.a.handoff, "now", return_value=later):
            with self.assertRaisesRegex(ValueError, job["id"]):
                self.issue()
        for changes in (dict(verified_idle=1), dict(evidence=" "), dict(action="ok")):
            with self.assertRaises(ValueError):
                self.close_request(job, **changes)
        with self.assertRaisesRegex(ValueError, job["id"]):
            self.issue()
        receipt = self.close_request(job)
        self.assertTrue(receipt["closed"])
        self.assertFalse(receipt.get("published", False))
        old = self.d.read(self.a.OUT / (job["id"] + ".json"))
        self.assertTrue(old["verified_closed"])
        self.assertFalse(old["ok"])
        self.reply(old)
        self.a.check(old)
        self.assertFalse(old["ok"])
        self.assertNotEqual(self.issue()["id"], job["id"])

    def test_manual_closure_cannot_cancel_active_or_managed_work(self):
        for key, kwargs in (("dsh", {}), ("agy", {"before_publish": lambda j: None})):
            job = self.issue(key=key, **kwargs)
            if kwargs:
                self.reply(job, key=key, status="failed", answer=None)
                self.a.check(job)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.close_request(job)
            original = self.d.read(self.a.OUT / (job["id"] + ".json"))
            self.assertNotIn("verified_closed", original)

    def test_status_wait_releases_lock_between_polls_and_does_not_print_markers(self):
        job = self.issue()
        sampled = []

        def receive(_):
            if sampled:
                self.fail("unexpected second sleep")
            with self.a.sessions.hold("status/" + job["id"]):
                sampled.append(True)
                self.reply(job)

        with patch.object(
            sys, "argv", ["autodispatch.py", "--status", job["id"], "--wait", "3"]
        ), contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(
            io.StringIO()
        ), patch.object(
            self.a, "time", wraps=self.a.time
        ) as clock:
            clock.sleep.side_effect = receive
            self.assertEqual(self.a.main(), 0)
        self.assertTrue(sampled)
        result = json.loads(output.getvalue())
        self.assertTrue(result["ok"])
        self.assertNotIn(job["workers"]["dsh"]["token"], output.getvalue())
        self.assertEqual(result["workers"]["dsh"]["answer"], "done")

    def test_unverifiable_legacy_read_only_inputs_are_flagged(self):
        source = self.root / "spec.txt"
        source.write_text("before")
        job = self.issue({"dsh": dict(self.ref["dsh"], task="review", inputs=["spec.txt"])})
        job.pop("managed")
        job["workers"]["dsh"].pop("readonly")
        self.reply(job)
        source.write_text("changed")
        self.assertTrue(self.a.check(job))
        self.assertFalse(job["ok"])
        self.assertEqual(job["workers"]["dsh"].get("unverified_inputs"), ["spec.txt"])

    def test_health_distinguishes_loaded_receivers_without_exposing_instance_ids(self):
        info = self.beat("dsh", receiverVersion="3.2.0")
        with patch.object(sys, "argv", ["autodispatch.py", "--health"]), contextlib.redirect_stdout(
            io.StringIO()
        ) as out:
            self.assertEqual(self.a.main(), 0)
        visible = json.loads(out.getvalue())["receivers"]
        self.assertEqual(visible["dsh"].get("receiver_version"), "3.2.0")
        self.assertIsNone(visible["agy"].get("receiver_version"))
        self.assertNotIn(info["instance"], out.getvalue())


if __name__ == "__main__":
    unittest.main()
