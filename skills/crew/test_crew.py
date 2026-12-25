"""python3 -m unittest test_crew   (in this folder)."""
import json
import atexit
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ["CREW_STATE"] = tempfile.mkdtemp(prefix="crew-test-")
atexit.register(shutil.rmtree, os.environ["CREW_STATE"], True)
import crew  # noqa: E402

PLAN = """
project = "{repo}"
rules = "decisions.md"
[[milestone]]
id = "A"
title = "First"
goal = "g"
parallel = true
  [[milestone.task]]
  id = "A-T1"
  title = "one"
  check = "test -f a.txt"
  [[milestone.task]]
  id = "A-T2"
  title = "two"
  check = "test -f a2.txt"
[[milestone]]
id = "B"
title = "Second"
goal = "g"
parallel = true
  [[milestone.task]]
  id = "B-T1"
  title = "one"
  check = "test -f b.txt"
[[milestone]]
id = "C"
title = "Third"
goal = "g"
after = ["A", "B"]
  [[milestone.task]]
  id = "C-T1"
  title = "one"
  check = "test -f c.txt"
"""


def ms(*rows):
    return [{"id": i, "parallel": p, "after": a} for i, p, a in rows]


class Plan(unittest.TestCase):
    def load(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
            f.write(text)
            f.flush()
            return crew.load_plan(f.name)

    def test_good(self):
        plan = self.load(PLAN.format(repo="/tmp"))
        self.assertEqual([m["parallel"] for m in plan["milestone"]], [True, True, False])

    def test_all_mistakes_named(self):
        bad = PLAN.replace('"A-T2"', '"A-T1"').replace('["A", "B"]', '["Z"]').replace('check = "test -f b.txt"', "")
        with self.assertRaises(crew.Problem) as e:
            self.load(bad)
        for part in ("A-T1", "'Z' is not an earlier", "B-T1: needs a title and a check"):
            self.assertIn(part, str(e.exception))


class Order(unittest.TestCase):
    def go(self, plan, elsewhere=0, **states):
        return crew.startable(plan, {m["id"]: states.get(m["id"], "waiting") for m in plan}, elsewhere)

    def test_sequential(self):
        p = ms(("A", False, []), ("B", False, []))
        self.assertEqual(self.go(p), ["A"])
        self.assertEqual(self.go(p, A="working"), [])
        self.assertEqual(self.go(p, A="passed"), ["B"])

    def test_parallel_at_most_two(self):
        p = ms(("A", True, []), ("B", True, []), ("C", True, []), ("D", True, ["A"]), ("E", False, []))
        self.assertEqual(self.go(p), ["A", "B"])
        self.assertEqual(self.go(p, 1), ["A"])
        self.assertEqual(self.go(p, A="accepted", B="merging"), ["C"])
        self.assertEqual(self.go(p, A="passed", B="passed", C="passed", D="working"), [])
        self.assertEqual(self.go(p, A="passed", B="passed", C="passed", D="passed"), ["E"])

    def test_alone_means_alone(self):
        p = ms(("A", False, []), ("B", True, []))
        self.assertEqual(self.go(p, A="working"), [])
        self.assertEqual(self.go(p, A="passed"), ["B"])

    def test_needs_stops_new_ones(self):
        self.assertEqual(self.go(ms(("A", True, []), ("B", True, [])), A="needs"), [])


class Evidence(unittest.TestCase):
    T = [{"id": "M1-T1", "check": "x"}, {"id": "M1-T12", "check": "y"}]

    def st(self, found=(), builders=(), checks=(), guesses=None):
        found = [{"merge": False, "ids": set(), **c} for c in found]
        return crew.task_states(self.T, found, list(builders), list(checks), guesses or {})["M1-T1"]

    def test_states(self):
        c, b = {"sha": "2", "ids": {"M1-T1"}}, {"id": "b", "title": "M1-T1: it", "running": True}
        self.assertEqual(self.st(), ("waiting", False))
        self.assertEqual(self.st(builders=[{**b, "title": "M1-T12: other"}]), ("waiting", False))
        self.assertEqual(self.st(builders=[b]), ("working", False))
        self.assertEqual(self.st([c]), ("committed", False))
        self.assertEqual(self.st([c], checks=[{"cmd": "x", "sha": "2", "code": 0}]), ("done", False))
        self.assertEqual(self.st([c], checks=[{"cmd": "y", "sha": "2", "code": 0}]), ("committed", False))
        newer = [{"sha": "3"}, c, {"sha": "1"}]
        self.assertEqual(self.st(newer, checks=[{"cmd": "x", "sha": "1", "code": 0}])[0], "committed")
        self.assertEqual(self.st(newer, checks=[{"cmd": "x", "sha": "3", "code": 0}])[0], "done")
        self.assertEqual(self.st(newer, checks=[{"cmd": "x", "sha": "2", "code": 0},
                                                {"cmd": "x", "sha": "3", "code": 1}])[0], "failed")

    def test_guess_is_never_done_alone(self):
        found, g = [{"sha": "2"}], {"2": "M1-T1"}
        self.assertEqual(self.st(found, guesses=g), ("committed", True))
        self.assertEqual(self.st(found, guesses=g, checks=[{"cmd": "x", "sha": "2", "code": 0}]), ("done", False))


class Limit(unittest.TestCase):
    def test_pause_once(self):
        with mock.patch.object(crew, "alert") as a:
            crew.set_limit(time.time() - 500)
            self.assertIsNone(crew.get_limit())
            crew.set_limit(time.time() + 3600)
            crew.set_limit(time.time() + 3600)
            crew.set_limit(None)
            self.assertAlmostEqual(crew.get_limit(), time.time() + 3660, delta=5)
            self.assertEqual(a.call_count, 1)
        os.remove(f"{crew.STATE}/limit.json")


class WholeRun(unittest.TestCase):
    """The run loop on a real git repo and remote, with pretend chats."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="crew-repo-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo, self.said, self.told, self.alerts = f"{self.tmp}/repo", {}, [], []
        self.sh(f"git init -q --bare {self.tmp}/origin.git -b main && git init -q {self.repo} -b main", self.tmp)
        self.sh("git config user.email t@example.com && git config user.name t && echo x > x && git add . && "
                f"git commit -qm x && git remote add origin {self.tmp}/origin.git && git push -qu origin main")
        os.makedirs(f"{self.tmp}/plan")
        with open(f"{self.tmp}/plan/plan.toml", "w") as f:
            f.write(PLAN.format(repo=self.repo))
        subprocess.run(["rm", "-rf", f"{crew.STATE}/runs"], check=True)
        for name, fake in {
            "check_project": lambda p, clean=True: None, "sessions": dict, "stop_chat": lambda *a: None, "cost_of": lambda s: 1.0,
            "launch": lambda name, *a: (name[0], name[0]), "chat_state": lambda sid, live: ("idle", None),
            "alert": lambda t, x: self.alerts.append(t), "builders_of": lambda *a: [], "main_path": lambda sid: sid,
            "guess_task": lambda tasks, what: tasks[0]["id"],
            "resume_chat": lambda j, s, text, cwd: (self.told.append((s, text)), (j, s))[1],
            "transcript": lambda sid: mock.Mock(last=self.said.get(sid), open={}),
        }.items():
            p = mock.patch.object(crew, name, fake)
            p.start()
            self.addCleanup(p.stop)
        crew.cmd_start(f"{self.tmp}/plan/plan.toml")
        self.folder = crew.running()[0][0]
        self.run_ = crew.Run(self.folder)

    def sh(self, cmd, cwd=None):
        return subprocess.run(["bash", "-ec", cmd], cwd=cwd or self.repo, check=True, text=True, capture_output=True).stdout.strip()

    def say(self, sid, text, **more):
        self.said[sid] = {"uuid": os.urandom(4).hex(), "at": time.time(), "text": text, "limit": False, **more}

    def step(self, until=None):
        for _ in range(100):
            self.run_.step({}, 0)
            if until is None or until():
                return
            time.sleep(0.1)
        self.fail(f"never got there: {self.run_.states()} {self.told}")

    def m(self, mid):
        return self.run_.d["milestones"][mid]

    def commit(self, mid, name, ids):
        self.sh(f"echo {mid} > {name} && git add . && git commit -qm 'add {name}' -m 'Task: {ids}'", self.m(mid)["cwd"])

    def test_parallel_then_dependent(self):
        self.step()
        self.assertEqual(self.run_.states(), {"A": "working", "B": "working", "C": "waiting"})
        self.commit("A", "a.txt", "A-T1")
        self.say("A", "RESULT: PASS\nall good")
        self.step(lambda: self.told)
        self.assertIn("no commit names A-T2", self.told[0][1])
        self.commit("A", "wrong.txt", "A-T2")
        self.say("A", "RESULT: PASS")
        self.step(lambda: len(self.told) > 1)
        self.assertIn("the check of A-T2 fails", self.told[1][1])
        self.commit("A", "a2.txt", "A-T2")
        self.say("A", "RESULT: PASS")
        self.step(lambda: self.m("A")["state"] == "passed")
        self.assertIn("a2.txt", self.sh("git ls-tree --name-only origin/main"))
        self.assertFalse(os.path.exists(self.m("A")["cwd"]))
        # B started before A was merged: it takes A's work in, and its check runs again on the result
        self.sh("echo b > b.txt && git add . && git commit -qm 'no id'", self.m("B")["cwd"])
        self.say("B", "RESULT: PASS")
        self.step(lambda: self.m("B")["state"] == "passed")
        self.assertEqual({c["cmd"] for c in crew.read_checks(self.folder) if c["sha"] == self.m("B")["end"]}, {"test -f b.txt"})
        self.step(lambda: self.m("C")["state"] == "working")
        self.assertEqual(self.m("C")["cwd"], self.repo)
        self.commit("C", "c.txt", "C-T1")
        self.say("C", "RESULT: PASS")
        self.step(lambda: self.told[-1][0] == "C")
        self.assertIn("not pushed", self.told[-1][1])
        self.sh("git push -q")
        self.say("C", "RESULT: PASS")
        self.step(lambda: self.run_.d["status"] == "finished")
        self.assertEqual(self.alerts, ["Crew: A passed", "Crew: B passed", "Crew: C passed", "Crew: run finished"])

    def test_forgotten_background_command_does_not_hold_the_run(self):
        self.step()
        with mock.patch.object(crew, "chat_state", lambda sid, live: ("busy", None)):
            for name in ("a.txt", "a2.txt"):
                self.commit("A", name, "A-T1, A-T2")
            self.say("A", "RESULT: PASS")
            self.step()
            self.assertEqual(self.m("A")["state"], "working")
            self.said["A"]["at"] -= crew.LEFTOVER + 1
            self.step(lambda: self.m("A")["state"] == "passed")

    def test_queue(self):
        plan = f"{self.tmp}/plan/plan.toml"
        for _ in range(3):
            crew.cmd_start(plan)
        first, second, third = (f for f, _ in crew.queued())
        status = lambda f: crew.read_json(f"{f}/run.json")["status"]  # noqa: E731
        with mock.patch.object(crew, "chat_row", lambda sid, live, title=None: {"state": "idle"}):
            feed = crew.feed()
        self.assertEqual([q["id"] for q in feed["queued"]], [os.path.basename(f) for f in (first, second, third)])
        self.assertEqual([m["id"] for m in feed["queued"][0]["milestones"]], list(self.run_.d["milestones"]))
        self.assertEqual(len(feed["runs"]), 1)
        crew.start_queued()
        self.assertEqual(status(first), "queued")
        crew.cmd_unqueue(os.path.basename(second))
        self.run_.d["status"] = "finished"
        self.run_.save()
        with mock.patch.object(crew, "check_project", mock.Mock(side_effect=crew.Problem("dirty"))):
            crew.start_queued()
            crew.start_queued()
        self.assertEqual((status(first), status(second), status(third)), ("queued", "removed", "queued"))
        self.assertEqual(self.alerts, ["Crew: a queued plan needs you"])
        crew.start_queued()
        self.assertEqual((status(first), status(third)), ("running", "queued"))
        crew.cmd_end()
        crew.start_queued()
        run = crew.Run(first)
        run.step({}, 0)
        crew.start_queued()
        self.assertEqual((status(first), status(third)), ("ended", "removed"))

    def test_conflict_goes_back_to_the_chat(self):
        self.step()
        for mid, name in (("A", "a2.txt"), ("A", "a.txt"), ("B", "b.txt")):
            self.commit(mid, name, f"{mid}-T1, {mid}-T2")
            self.sh(f"echo {mid} > shared && git add . && git commit -qm s -m 'Task: {mid}-T1'", self.m(mid)["cwd"]) \
                if name != "a2.txt" else None
            self.say(mid, "RESULT: PASS")
        self.step(lambda: "passed" in self.run_.states().values() and self.told)  # either may merge first
        self.assertIn("conflicts with your branch", self.told[0][1])
        self.assertEqual(self.sh("git status --porcelain", self.m(self.told[0][0])["cwd"]), "")

    def test_same_problem_twice_needs_the_user(self):
        self.step()
        for _ in range(2):
            self.say("A", "RESULT: PASS")
            self.step()
            self.step()
        self.assertEqual(self.m("A")["state"], "needs")
        self.assertEqual(self.alerts, ["Crew: A needs you"])
        crew.append(f"{self.folder}/control", {"do": "resume", "accept": True})
        self.step(lambda: self.m("A")["state"] == "accepted")

    def test_limit_then_continue(self):
        self.step()
        self.say("A", "", limit=True, until=time.time() + 3600)
        self.step()
        self.assertIsNotNone(crew.get_limit())
        self.step()
        self.assertEqual(self.told, [])
        os.remove(f"{crew.STATE}/limit.json")
        self.step()
        self.assertIn("limit has reset", self.told[0][1])

    def test_stop_is_judged(self):
        for decision, state in (("continue", "accepted"), ("pause", "needs")):
            with self.subTest(decision), mock.patch.object(crew, "ask", lambda *a, **k: [
                    "echo", json.dumps({"structured_output": {"decision": decision, "reason": "because"}})]):
                mid = "A" if decision == "continue" else "B"
                self.step(lambda: self.m(mid)["state"] == "working")
                self.say(mid, "RESULT: STOP\ntarget missed")
                self.step(lambda: self.m(mid)["state"] == state)
                self.assertIn("because", self.m(mid)["why"])

    def test_check_refuses_a_dirty_tree(self):
        self.step()
        task = self.run_.plan["A"]["task"][0]
        self.sh("echo a > a.txt", self.m("A")["cwd"])
        with self.assertRaisesRegex(crew.Problem, "commit first"):
            crew.run_check(self.folder, self.run_.d, "A", task)


if __name__ == "__main__":
    unittest.main()
