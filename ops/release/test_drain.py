"""Synthetic container/state fixtures. No production Docker access."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import drain


class FakeDocker:
    def __init__(self):
        self.state = None
        self.calls = []
        self.fail = None
        self.clock = 0
        self.containers = {
            name: dict(
                id=letter * 64,
                running=True,
                status="running",
                paused=False,
                signal="",
                hostname="fixture",
                unsafe_remap=False,
            )
            for name, letter in (("beat", "a"), ("worker", "b"))
        }

    def inspect(self, name, deadline):
        return deepcopy(self.containers[name])

    def save(self, work, state):
        self.state = deepcopy(state)

    def command(self, args, deadline):
        self.calls.append(list(args))
        action = args[0]
        name = next(
            (name for name, info in self.containers.items() if info["id"] == args[-1]),
            None,
        )
        if action == "stop":
            assert name is not None
            assert args == ["stop", "--time=-1", self.containers[name]["id"]]
            assert self.state["containers"][name]["stop_requested"]
            if self.fail == name:
                raise drain.Pending("fixture warm stop pending")
            self.containers[name].update(running=False, status="exited")
        elif action == "start":
            assert name is not None
            assert not self.containers[name]["running"]
            assert self.state["containers"][name]["restart_requested"]
            self.containers[name].update(running=True, status="running")
        elif action == "exec":
            return json.dumps({"celery@fixture": [{"name": "celery"}]})
        else:
            raise AssertionError(args)
        return ""


class Drain(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDocker()
        self.patches = [
            patch("drain.protected_work", return_value=Path("/private/work")),
            patch(
                "drain.read_state", side_effect=lambda work: deepcopy(self.fake.state)
            ),
            patch("drain.save_state", side_effect=self.fake.save),
            patch("drain.inspect", side_effect=self.fake.inspect),
            patch("drain.command", side_effect=self.fake.command),
            patch("drain.time.monotonic", side_effect=lambda: self.fake.clock),
            patch("drain.time.sleep", side_effect=self.sleep),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def sleep(self, seconds):
        self.fake.clock += seconds

    def test_warm_stop_order_durable_state_and_ready_resume(self):
        state = drain.pause("/private/work", "beat", "worker")
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(
            self.fake.calls,
            [
                ["stop", "--time=-1", "a" * 64],
                ["stop", "--time=-1", "b" * 64],
            ],
        )
        state = drain.resume("/private/work", "beat", "worker")
        self.assertEqual(state["phase"], "resumed")
        starts = [args[-1] for args in self.fake.calls if args[0] == "start"]
        self.assertEqual(starts, ["b" * 64, "a" * 64])
        probe = next(args for args in self.fake.calls if args[0] == "exec")
        self.assertIn("active_queues", probe)
        self.assertIn("celery@fixture", probe)
        self.assertFalse(
            any(
                token in {"kill", "revoke", "purge", "SIGQUIT"}
                for args in self.fake.calls
                for token in args
            )
        )

    def test_originally_stopped_container_is_not_started(self):
        self.fake.containers["beat"].update(running=False, status="exited")
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        self.assertNotIn(["start", "a" * 64], self.fake.calls)
        self.assertNotIn(["stop", "--time=-1", "a" * 64], self.fake.calls)

    def test_external_start_of_originally_stopped_container_is_not_reported_as_paused(
        self,
    ):
        self.fake.containers["beat"].update(running=False, status="exited")
        original = self.fake.command

        def external_start(args, deadline):
            result = original(args, deadline)
            if args == ["stop", "--time=-1", "b" * 64]:
                self.fake.containers["beat"].update(running=True, status="running")
            return result

        with patch("drain.command", side_effect=external_start), self.assertRaisesRegex(
            drain.DrainError, "state changed"
        ):
            drain.pause("/private/work", "beat", "worker")
        self.assertNotEqual(self.fake.state["phase"], "paused")

    def test_external_start_of_originally_stopped_container_is_not_reported_as_resumed(
        self,
    ):
        self.fake.containers["beat"].update(running=False, status="exited")
        drain.pause("/private/work", "beat", "worker")
        self.fake.containers["beat"].update(running=True, status="running")
        with self.assertRaisesRegex(drain.DrainError, "state changed"):
            drain.resume("/private/work", "beat", "worker")
        self.assertNotEqual(self.fake.state["phase"], "resumed")

    def test_partial_beat_stop_failure_preserves_resume_information(self):
        self.fake.fail = "beat"
        with self.assertRaises(drain.Pending):
            drain.pause("/private/work", "beat", "worker")
        self.assertTrue(self.fake.state["containers"]["beat"]["stop_requested"])
        self.assertFalse(self.fake.state["containers"]["worker"]["stop_requested"])
        self.fake.containers["beat"].update(running=False, status="exited")
        drain.resume("/private/work", "beat", "worker")
        self.assertTrue(self.fake.containers["beat"]["running"])
        self.assertTrue(self.fake.containers["worker"]["running"])

    def test_worker_timeout_does_not_start_it_while_warm_stop_is_pending(self):
        self.fake.fail = "worker"
        with self.assertRaises(drain.Pending):
            drain.pause("/private/work", "beat", "worker")
        with self.assertRaises(drain.Pending):
            drain.resume("/private/work", "beat", "worker", timeout=3)
        self.assertFalse(any(args[0] == "start" for args in self.fake.calls))
        self.assertNotEqual(self.fake.state["phase"], "resumed")
        self.fake.containers["worker"].update(running=False, status="exited")
        drain.resume("/private/work", "beat", "worker")
        self.assertEqual(self.fake.state["phase"], "resumed")

    def test_resume_repeats_intent_if_daemon_never_received_the_stop(self):
        self.fake.fail = "worker"
        with self.assertRaises(drain.Pending):
            drain.pause("/private/work", "beat", "worker")
        self.fake.fail = None
        drain.resume("/private/work", "beat", "worker")
        self.assertEqual(self.fake.state["phase"], "resumed")
        self.assertEqual(self.fake.calls.count(["stop", "--time=-1", "b" * 64]), 2)

    def test_name_replacement_never_targets_the_replacement_container(self):
        original = self.fake.command

        def replace_before_stop(args, deadline):
            if args == ["stop", "--time=-1", "b" * 64]:
                self.fake.calls.append(args)
                self.fake.containers["worker"]["id"] = "c" * 64
                return ""
            return original(args, deadline)

        with patch(
            "drain.command", side_effect=replace_before_stop
        ), self.assertRaisesRegex(drain.DrainError, "replaced"):
            drain.pause("/private/work", "beat", "worker")
        self.assertTrue(self.fake.containers["worker"]["running"])
        self.assertIn(["stop", "--time=-1", "b" * 64], self.fake.calls)
        self.assertNotIn(["stop", "--time=-1", "c" * 64], self.fake.calls)

    def test_container_replacement_fails_before_any_start(self):
        drain.pause("/private/work", "beat", "worker")
        self.fake.containers["worker"]["id"] = "c" * 64
        with self.assertRaisesRegex(drain.DrainError, "replaced"):
            drain.resume("/private/work", "beat", "worker")
        self.assertFalse(any(args[0] == "start" for args in self.fake.calls))

    def test_repeated_pause_keeps_original_evidence_and_resume_is_idempotent(self):
        drain.pause("/private/work", "beat", "worker")
        saved = deepcopy(self.fake.state)
        with self.assertRaisesRegex(drain.DrainError, "already exists"):
            drain.pause("/private/work", "beat", "worker")
        self.assertEqual(self.fake.state, saved)
        drain.resume("/private/work", "beat", "worker")
        before = len([args for args in self.fake.calls if args[0] == "start"])
        drain.resume("/private/work", "beat", "worker")
        self.assertEqual(
            len([args for args in self.fake.calls if args[0] == "start"]), before
        )

    def test_missing_state_means_no_pause_effects_to_resume(self):
        self.assertIsNone(drain.resume("/private/work", "beat", "worker"))
        self.assertFalse(self.fake.calls)

    def test_recovery_restarts_workers_after_normal_resume_and_preserves_before(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        before = deepcopy(self.fake.state)
        self.fake.calls.clear()
        result = drain.recover("/private/work", "beat", "worker")
        self.assertEqual(result["recovery"]["before"], before)
        self.assertEqual(result["recovery"]["phase"], "complete")
        self.assertEqual(result["phase"], "resumed")
        self.assertEqual(
            [args for args in self.fake.calls if args[0] in ("stop", "start")],
            [
                ["stop", "--time=-1", "a" * 64],
                ["stop", "--time=-1", "b" * 64],
                ["start", "b" * 64],
                ["start", "a" * 64],
            ],
        )
        self.fake.calls.clear()
        again = drain.recover("/private/work", "beat", "worker")
        self.assertEqual(again["recovery"]["before"], before)
        self.assertFalse(any(args[0] in ("stop", "start") for args in self.fake.calls))

    def test_recovery_handles_a_partially_completed_normal_resume(self):
        drain.pause("/private/work", "beat", "worker")
        self.fake.containers["worker"].update(running=True, status="running")
        self.fake.state["phase"] = "resuming"
        self.fake.state["containers"]["worker"]["restart_requested"] = True
        before = deepcopy(self.fake.state)
        self.fake.calls.clear()
        result = drain.recover("/private/work", "beat", "worker")
        self.assertEqual(result["recovery"]["before"], before)
        self.assertIn(["stop", "--time=-1", "b" * 64], self.fake.calls)
        self.assertNotIn(["stop", "--time=-1", "a" * 64], self.fake.calls)
        self.assertEqual(result["phase"], "resumed")

    def test_completed_recovery_does_not_restart_an_operator_stopped_worker(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        drain.recover("/private/work", "beat", "worker")
        before = deepcopy(self.fake.state)
        self.fake.containers["worker"].update(running=False, status="exited")
        self.fake.calls.clear()
        with self.assertRaisesRegex(drain.DrainError, "running state changed"):
            drain.recover("/private/work", "beat", "worker")
        self.assertFalse(self.fake.calls)
        self.assertEqual(self.fake.state, before)

    def test_recovery_retry_continues_a_pending_warm_stop(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        before = deepcopy(self.fake.state)
        self.fake.fail = "worker"
        with self.assertRaises(drain.Pending):
            drain.recover("/private/work", "beat", "worker")
        self.assertEqual(self.fake.state["recovery"]["phase"], "stopping")
        self.assertEqual(self.fake.state["recovery"]["before"], before)
        self.fake.fail = None
        result = drain.recover("/private/work", "beat", "worker")
        self.assertEqual(result["recovery"]["phase"], "complete")
        self.assertEqual(result["recovery"]["before"], before)

    def test_recovery_retry_resuming_does_not_stop_a_recovered_worker_again(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        before = deepcopy(self.fake.state)
        original = self.fake.command

        def fail_beat_start(args, deadline):
            if args == ["start", "a" * 64]:
                raise drain.Pending("fixture startup pending")
            return original(args, deadline)

        with patch("drain.command", side_effect=fail_beat_start), self.assertRaises(
            drain.Pending
        ):
            drain.recover("/private/work", "beat", "worker")
        self.assertEqual(self.fake.state["recovery"]["phase"], "resuming")
        self.assertTrue(self.fake.containers["worker"]["running"])
        self.fake.calls.clear()
        result = drain.recover("/private/work", "beat", "worker")
        self.assertFalse(any(args[0] == "stop" for args in self.fake.calls))
        self.assertEqual(result["recovery"]["before"], before)
        self.assertEqual(result["recovery"]["phase"], "complete")

    def test_recovery_keeps_one_deadline_across_stop_and_resume(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        original = self.fake.command
        resume = drain.resume
        deadlines = []

        def elapsed(args, deadline):
            deadlines.append(deadline)
            self.fake.clock += 20
            return original(args, deadline)

        def preempted_resume(*args, **kwargs):
            self.fake.clock += 7
            return resume(*args, **kwargs)

        with patch("drain.command", side_effect=elapsed), patch(
            "drain.resume", side_effect=preempted_resume
        ):
            result = drain.recover("/private/work", "beat", "worker", timeout=150)
        self.assertEqual(set(deadlines), {150})
        self.assertEqual(result["recovery"]["phase"], "complete")

    def test_recovery_exhausted_budget_does_not_extend_time_to_resume(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        original = self.fake.command
        self.fake.calls.clear()

        def elapsed(args, deadline):
            result = original(args, deadline)
            if args == ["stop", "--time=-1", "b" * 64]:
                self.fake.clock = deadline
            return result

        with patch("drain.command", side_effect=elapsed), self.assertRaises(
            drain.Pending
        ):
            drain.recover("/private/work", "beat", "worker", timeout=150)
        self.assertFalse(any(args[0] == "start" for args in self.fake.calls))
        self.assertEqual(self.fake.state["recovery"]["phase"], "resuming")

    def test_recovery_rejects_changed_original_identity_without_effects(self):
        drain.pause("/private/work", "beat", "worker")
        drain.resume("/private/work", "beat", "worker")
        drain.recover("/private/work", "beat", "worker")
        self.fake.state["recovery"]["before"]["containers"]["worker"]["id"] = "c" * 64
        self.fake.calls.clear()
        with self.assertRaisesRegex(drain.DrainError, "identity"):
            drain.recover("/private/work", "beat", "worker")
        self.assertFalse(self.fake.calls)

    def test_bad_saved_identity_fails_closed(self):
        drain.pause("/private/work", "beat", "worker")
        self.fake.state["containers"]["worker"]["name"] = "other"
        with self.assertRaises(drain.DrainError):
            drain.resume("/private/work", "beat", "worker")


class Boundaries(unittest.TestCase):
    def test_cli_timeout_never_requests_forceful_container_termination(self):
        error = subprocess.TimeoutExpired("docker", 1)
        with patch("drain.time.monotonic", return_value=0), patch(
            "drain.subprocess.run", side_effect=error
        ) as run, self.assertRaises(drain.Pending):
            drain.command(["stop", "--time=-1", "worker"], 1)
        self.assertEqual(
            run.call_args.args[0], ["docker", "stop", "--time=-1", "worker"]
        )

    def test_inspect_rejects_unsafe_stop_or_malformed_response(self):
        good = FakeDocker().containers["worker"]
        cases = ["not-json", "[]"]
        for change in (
            {"signal": "SIGQUIT"},
            {"unsafe_remap": True},
            {"paused": True},
            {"id": "wrong"},
            {"status": "restarting"},
        ):
            cases.append(json.dumps(dict(good, **change)))
        for response in cases:
            with self.subTest(response=response), patch(
                "drain.command", return_value=response
            ), self.assertRaises(drain.DrainError):
                drain.inspect("worker", 1)
        with patch("drain.command", return_value=json.dumps(good)):
            self.assertEqual(drain.inspect("worker", 1), good)
        with patch("drain.command", return_value=json.dumps(dict(good, signal=None))):
            self.assertIsNone(drain.inspect("worker", 1)["signal"])
        self.assertIn('eq . "REMAP_SIGTERM=SIGQUIT"', drain.FORMAT)
        self.assertNotIn("{{json .Config.Env}}", drain.FORMAT)

    def test_oversized_or_failed_docker_response_is_not_exposed(self):
        for result in (
            SimpleNamespace(returncode=1, stdout="private failure"),
            SimpleNamespace(returncode=0, stdout="x" * 65537),
        ):
            with patch("drain.time.monotonic", return_value=0), patch(
                "drain.subprocess.run", return_value=result
            ), self.assertRaises(drain.DrainError) as error:
                drain.command(["inspect", "worker"], 1)
            self.assertNotIn("private", str(error.exception))

    @unittest.skipUnless(
        sys.platform == "linux" and os.getuid() == 0, "Linux root fixture"
    )
    def test_private_state_round_trip_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir(mode=0o700)
            self.assertEqual(drain.protected_work(work), work)
            link = root / "linked"
            link.symlink_to(work, target_is_directory=True)
            with self.assertRaises(drain.DrainError):
                drain.protected_work(link)
            drain.save_state(work, {"fixture": True})
            self.assertEqual(drain.read_state(work), {"fixture": True})
            self.assertEqual((work / drain.STATE).stat().st_mode & 0o777, 0o600)
            (work / drain.STATE).unlink()
            (work / drain.STATE).symlink_to(root / "missing")
            with self.assertRaises(OSError):
                drain.read_state(work)


if __name__ == "__main__":
    unittest.main()
