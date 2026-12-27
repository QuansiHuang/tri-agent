"""在独立临时配置中验证历史查询，全程不接触真实队列或桌面。"""
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


def setUpModule():
    global ov, c, home
    tmp = tempfile.TemporaryDirectory(prefix="tri-overview-")
    unittest.addModuleCleanup(tmp.cleanup)
    home = Path(tmp.name).resolve()
    env = patch.dict(
        os.environ,
        USERPROFILE=str(home),
        HOME=str(home),
        LOCALAPPDATA=str(home / "local"),
        APPDATA=str(home / "roaming"),
        DSH_HOME=str(home / ".dsh"),
        CODEX_HOME=str(home / "codex"),
        TEMP=str(home),
        TMP=str(home),
        ANTIGRAVITY_EXECUTABLE_DATA_DIR="",
        TRI_AGENT_DSH_EXE="",
    )
    env.start()
    unittest.addModuleCleanup(env.stop)
    sys.path.insert(
        0, str(Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills/tri-dispatch/scripts")
    )
    import overview as ov

    c = ov.cycle
    if not all(
        path.is_relative_to(home)
        for path in (
            c.BASE,
            c.auto.ROOT,
            c.auto.OUT,
            c.handoff.STORE,
            c.sessions.STATE,
            c.sessions.HOME,
        )
    ):
        raise RuntimeError("拒绝使用外部目录")


class Overview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=home)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module, name, value in (
            (c, "BASE", self.root / "cycles"),
            (c.auto, "OUT", self.root / "runs"),
        ):
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)

    def state(self, i, phase="implement", project=None):
        target = dict(title="SECRET-TITLE", session="SECRET-SESSION", cwd=str(self.root))
        state = dict(
            id=f"{i:016x}",
            updated=f"2026-06-01T00:00:{i:02d}+00:00",
            phase=phase,
            project=project,
            ttl=60,
            goal="SECRET-GOAL",
            criteria=["SECRET-CHECK"],
            inputs=[],
            outputs=[],
            baseline={},
            review_files=[],
            targets={key: target.copy() for key in c.ROLES},
            job_binding=1,
            rounds=[dict(round=1)],
        )
        return state

    def write(self, state):
        c.desktop.write(c.BASE / (state["id"] + ".json"), state)
        return state["id"]

    def tree(self):
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in self.root.rglob("*")
        }

    def query(self, *args):
        before = self.tree()
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), patch.object(
            c, "advance", side_effect=AssertionError
        ), patch.object(c.auto, "check", side_effect=AssertionError), patch.object(
            c.desktop, "write", side_effect=AssertionError
        ):
            self.assertEqual(ov.main(list(args)), 0)
        self.assertEqual(before, self.tree())
        raw = stream.getvalue()
        for private in ("SECRET", self.root.name):
            self.assertNotIn(private, raw)
        return json.loads(raw)

    def test_empty_then_recent_uses_recorded_instant(self):
        self.assertEqual(self.query()["cycles"], [])
        self.assertFalse(c.BASE.exists())
        earlier = self.state(1, project="SECRET-project")
        earlier["updated"] = "2026-06-01T07:59:58+08:00"
        self.write(earlier)
        newest = self.write(self.state(2))
        result = self.query("--limit", "1")
        self.assertEqual(result["matched"], 2)
        self.assertEqual([row["id"] for row in result["cycles"]], [newest])
        self.assertEqual(result["cycles"][0]["phase"], "implement")

    def test_bad_history_isolated(self):
        valid = self.write(self.state(1))
        self.write(self.state(2, "SECRET-invalid"))
        (c.BASE / "ffffffffffffffff.json").write_text("{")
        (c.BASE / "SECRET.json").write_text("[]")
        wrong = self.state(3)
        wrong["updated"] = "2026-06-01T00:00:03"
        self.write(wrong)
        result = self.query()
        self.assertEqual([row["id"] for row in result["cycles"]], [valid])
        self.assertEqual(result["skipped"], 3)

    def populated(self, i, phase, project=None):
        state = self.state(i, phase, project)
        turn = state["rounds"][0]
        for role in c.ROLES:
            turn[role + "_job"] = f"{i * 10 + c.ROLES.index(role):010x}"
            turn[role + "_prompt"] = c.build(state, role)["task"]
            if phase in ("waiting_" + role, "blocked"):
                return state
            turn[role + "_answer"] = "SECRET-reply"
            if role == "dsh":
                turn["snapshot"] = {}
                if phase == "review":
                    return state
        if phase in ("accepted", "paused"):
            turn["codex"] = dict(
                action="accept" if phase == "accepted" else "pause",
                review_job=turn["agy_job"],
                assessment="SECRET-verdict",
                unresolved=[],
                checks=[dict(criterion=1, passed=True, evidence="SECRET-evidence")],
            )
        return state

    def test_exact_filters_before_page(self):
        name = "SECRET-one"
        previous = self.write(self.state(1, project=name))
        paused = self.write(self.populated(2, "paused", name))
        self.write(self.populated(3, "accepted", name))
        self.write(self.state(4, project=name.upper()))
        self.write(self.state(5, project=name + "-child"))
        self.write(self.state(6))
        first = self.query("--unfinished", "--project", name, "--limit", "1")
        self.assertEqual(first["matched"], 2)
        self.assertEqual(first["cycles"][0]["id"], paused)
        second = self.query("--unfinished", "--project", name, "--offset", "1")
        self.assertEqual([x["id"] for x in second["cycles"]], [previous])
        self.assertEqual(self.query("--phase", "accepted")["matched"], 1)
        self.assertEqual(self.query("--phase", "implement", "--project", name)["matched"], 1)

    def invalid(self, *args):
        stderr = io.StringIO()
        with self.assertRaises(SystemExit) as error, contextlib.redirect_stderr(stderr):
            ov.main(list(args))
        self.assertEqual(error.exception.code, 2)
        self.assertNotIn("SECRET", stderr.getvalue())

    def test_filters_reject_ambiguous_queries(self):
        self.invalid("--phase", "SECRET-invalid")
        self.invalid("--phase", "accepted", "--unfinished")
        self.invalid("--project", " ")
        self.invalid("--offset", "-1")
        self.invalid("--lim", "3")
        self.invalid("--limit", "101")

    def test_interruption_triage_and_budget(self):
        self.write(self.populated(1, "accepted"))
        self.write(self.populated(2, "judge"))
        self.write(self.populated(3, "waiting_agy"))
        self.write(self.state(4))
        blocked = self.populated(5, "blocked")
        blocked["reason"] = "SECRET-interruption"
        self.write(blocked)
        paused = self.populated(6, "paused")
        paused["max_rounds"] = 1
        self.write(paused)
        rows = self.query("--interrupted")["cycles"]
        self.assertEqual([row["phase"] for row in rows], ["paused", "blocked"])
        self.assertEqual(rows[0]["next"], "verify_idle_and_extend_budget")
        self.assertEqual(rows[0]["remaining_rounds"], 0)
        self.assertEqual(rows[0]["last_role"], "agy")
        self.assertEqual(rows[1]["next"], "verify_idle_before_recovery")
        self.assertIsNone(rows[1]["remaining_rounds"])
        self.assertEqual(rows[1]["last_role"], "dsh")
        self.assertEqual(
            [row["next"] for row in self.query()["cycles"][2:]],
            ["check_before_dispatch", "check_original_job", "verify_and_decide", "complete"],
        )
        self.invalid("--interrupted", "--phase", "judge")

    def waiting(self, i, role="dsh", seconds=0):
        state = self.populated(i, "waiting_" + role)
        self.write(state)
        ident = state["rounds"][0][role + "_job"]
        expires = self.now + dt.timedelta(seconds=seconds)
        worker = dict(state["targets"][role], token="SECRET-token", root=str(self.root))
        job = dict(
            id=ident,
            ok=False,
            published=True,
            managed=True,
            deadline=0,
            expires=expires.isoformat(),
            created=(expires - dt.timedelta(seconds=60)).isoformat(),
            workers={role: worker},
            cycle=dict(id=state["id"], round=1, role=role),
        )
        return c.auto.OUT / (ident + ".json"), job

    def test_expired_does_not_imply_recovery_or_republication(self):
        self.now = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
        for i, seconds in enumerate((-1, 0, 1, -1, -1, -1), 1):
            path, job = self.waiting(i, "agy" if i == 2 else "dsh", seconds)
            if i == 4:
                job["cycle"]["id"] = "0" * 16
            if i == 5:
                job.update(published=False, publication_error="not_published")
            if i == 6:
                job["ok"] = True
            c.desktop.write(path, job)
        self.waiting(7)
        with patch.object(c.handoff, "now", return_value=self.now):
            rows = self.query()["cycles"]
            self.assertEqual(
                [r["job_state"] for r in rows],
                [
                    "unknown",
                    "result_recorded",
                    "not_published",
                    "unknown",
                    "waiting",
                    "expired",
                    "expired",
                ],
            )
            expired = self.query("--expired")
            self.assertEqual(expired["matched"], 2)
            self.assertEqual(expired["cycles"][0]["last_role"], "agy")
            self.assertTrue(all(row["next"] == "check_original_job" for row in expired["cycles"]))
            self.assertEqual(self.query("--interrupted")["matched"], 0)
        self.invalid("--expired", "--interrupted")

    def test_detail_tracks_criteria_review_reuse_and_legacy(self):
        state = self.populated(1, "paused", "SECRET-project")
        del state["job_binding"]
        first = state["rounds"][0]
        first["codex"]["checks"][0]["passed"] = False
        first["codex"]["unresolved"] = ["SECRET-issue"]
        first["recovery"] = dict(
            action="review", job=first["agy_job"], verified_idle=True, evidence="SECRET-verified"
        )
        second = self.populated(2, "accepted")["rounds"][0]
        second.update(round=2, dsh_job=first["dsh_job"])
        del second["dsh_prompt"]
        state.update(phase="accepted")
        state["rounds"].append(second)
        second["agy_prompt"] = c.build(state, "agy")["task"]
        uid = self.write(state)
        detail = self.query("--detail", uid)
        self.assertEqual(detail["id"], uid)
        self.assertEqual(detail["criteria"], 1)
        self.assertEqual(detail["history"][0]["failed"], [1])
        self.assertEqual(detail["history"][0]["open_issues"], 1)
        self.assertEqual(detail["history"][0]["recovery"], "review")
        self.assertEqual(detail["history"][1]["passed"], [1])
        self.assertEqual(detail["history"][1]["decision"], "accept")
        self.assertTrue(detail["history"][1]["reused_implementation"])
        self.assertEqual(detail["binding"], "legacy")
        self.assertNotIn(first["agy_job"], json.dumps(detail))
        self.assertEqual(self.query("--diagnose")["matched"], 0)

    def test_detail_pending_or_missing(self):
        uid = self.write(self.populated(1, "judge"))
        detail = self.query("--detail", uid)
        self.assertIsNone(detail["history"][0]["decision"])
        self.assertIsNone(detail["history"][0]["passed"])
        self.assertEqual(detail["binding"], "linked")
        self.invalid("--detail", uid, "--project", "SECRET")
        self.invalid("--detail", "../SECRET")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ov.main(["--detail", "f" * 16]), 1)
        self.assertEqual(json.loads(out.getvalue()), {"error": "history_unavailable"})

    def test_compare_historical_materials_without_disclosing_names(self):
        state = self.populated(1, "accepted")
        names = ["SECRET-spec.txt", "SECRET-output.txt"]
        state.update(inputs=names[:1], outputs=names[1:], review_files=names)
        for name in names:
            (self.root / name).write_text("original")
        state["baseline"] = c.snapshot(state)
        turn = state["rounds"][0]
        turn["snapshot"] = c.snapshot(state)
        for role in c.ROLES:
            turn[role + "_prompt"] = c.build(state, role)["task"]
        uid = self.write(state)
        args = ("--detail", uid, "--materials", str(self.root))
        self.assertEqual(self.query(*args)["materials"]["status"], "current")
        (self.root / names[0]).unlink()
        (self.root / names[1]).write_text("different")
        result = self.query(*args)
        self.assertEqual(result["phase"], "accepted")
        self.assertEqual(
            result["materials"], dict(status="changed", total=2, missing=1, modified=1, unknown=0)
        )
        with patch.object(c.auto, "scoped_file", side_effect=AssertionError):
            self.assertNotIn("materials", self.query("--detail", uid))
            wrong = self.query("--detail", uid, "--materials", str(home))
            self.assertEqual(wrong["materials"]["status"], "unavailable")
        with patch.object(c.auto, "scoped_file", side_effect=PermissionError("SECRET")):
            unreadable = self.query(*args)["materials"]
            self.assertEqual((unreadable["status"], unreadable["unknown"]), ("unavailable", 2))

    def test_materials_need_explicit_workspace_and_acceptance(self):
        uid = self.write(self.populated(1, "accepted"))
        args = ("--materials", str(self.root))
        self.assertEqual(self.query("--detail", uid, *args)["materials"]["status"], "text_only")
        uid = self.write(self.populated(2, "paused"))
        self.assertEqual(self.query("--detail", uid, *args)["materials"]["status"], "not_accepted")
        self.invalid("--materials", str(self.root))
        self.invalid("--detail", uid, "--materials", ".")

    def test_diagnostics_span_projects_and_do_not_leak_other_ids(self):
        a = self.populated(1, "waiting_dsh", "SECRET-a")
        b = self.populated(2, "waiting_dsh", "SECRET-b")
        b["rounds"][0]["dsh_job"] = a["rounds"][0]["dsh_job"]
        own, other = self.write(a), self.write(b)
        self.write(self.state(3))
        result = self.query("--diagnose")
        self.assertEqual(result["matched"], 2)
        self.assertEqual([r["id"] for r in result["cycles"]], [other, own])
        filtered = self.query("--diagnose", "--project", "SECRET-a")
        self.assertEqual(filtered["matched"], 1)
        self.assertNotIn(other, json.dumps(filtered))
        self.assertNotIn(a["rounds"][0]["dsh_job"], json.dumps(filtered))
        self.assertEqual(
            set(filtered["cycles"][0]["issues"]),
            {"duplicate_job", "shared_wait_session", "job_unverified"},
        )

    def test_diagnostics_distinguish_bad_records_and_normal_history(self):
        valid = self.write(self.populated(1, "accepted"))
        invalid = self.write(self.state(2, "SECRET-invalid"))
        self.now = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
        path, job = self.waiting(3, seconds=30)
        job.update(published=False, publication_error="not_published")
        c.desktop.write(path, job)
        result = self.query("--diagnose")
        self.assertNotIn(valid, json.dumps(result))
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["matched"], 2)
        rows = {row["id"]: row["issues"] for row in result["cycles"]}
        self.assertEqual(rows[invalid], ["invalid_history"])
        self.assertEqual(rows[job["cycle"]["id"]], ["not_published"])
        self.invalid("--diagnose", "--detail", valid)

    def test_isolated_cli_diagnostics_use_local_profile(self):
        import subprocess

        state = self.populated(9, "waiting_agy")
        path = c.auto.ROOT / "cycles" / (state["id"] + ".json")
        c.desktop.write(path, state)
        self.addCleanup(path.unlink)
        before = {p: p.stat().st_mtime_ns for p in c.auto.ROOT.rglob("*")}
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", ov.__file__, "--diagnose"],
            cwd=self.root,
            capture_output=True,
            encoding="utf8",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
            check=True,
        )
        self.assertEqual(proc.stderr, "")
        self.assertNotIn("SECRET", proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["cycles"][0]["issues"], ["job_unverified"])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in c.auto.ROOT.rglob("*")})


if __name__ == "__main__":
    unittest.main()
