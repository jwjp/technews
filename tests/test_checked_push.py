"""Run the automation steps of both workflows against a local repository and a fake GitHub."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

# With core.fsmonitor in the user's settings every temporary repository would leave a git process behind.
os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0="false")
ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") if os.name != "nt" else next(
    (str(path) for path in [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"] if path.exists()), None)

# Answers like gh. Files in FAKE hold the state, so every process sees the same run.
FAKE_GH = '''
import json, os, pathlib, subprocess, sys
state = pathlib.Path(os.environ["FAKE"]); plan = json.loads((state / "plan.json").read_text())
args = sys.argv[1:]
with open(state / "calls.txt", "a") as stream: stream.write(" ".join(args) + "\\n")
def take(name):
    if plan.get(name, 0) > 0:
        plan[name] -= 1; (state / "plan.json").write_text(json.dumps(plan)); return True
def git(*command): return subprocess.run(["git", "--git-dir", plan["origin"], *command], capture_output=True, text=True, check=True).stdout.strip()
if args[:2] == ["workflow", "run"]:
    if take("dispatch_errors"): sys.exit("HTTP 502")
    branch = args[args.index("--ref") + 1]
    (state / "run.json").write_text(json.dumps({"sha": git("rev-parse", branch), "polls": 0}))
    if take("main_moves"):
        tree = git("rev-parse", "main^{tree}")
        new = git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit-tree", tree, "-p", "main", "-m", "other")
        git("update-ref", "refs/heads/main", new)
    if not take("dispatch_silent"): print("https://github.com/o/r/actions/runs/77")
    sys.exit()
path = args[3]
run = json.loads((state / "run.json").read_text()) if (state / "run.json").exists() else None
if "/statuses/" in path:
    if take("status_errors"): sys.exit("HTTP 503")
    (state / "status.txt").write_text(path); print('{"state": "success"}'); sys.exit()
if "/workflows/" in path:
    if take("list_empty") or not run: print('{"workflow_runs": []}'); sys.exit()
    print(json.dumps({"workflow_runs": [{"id": 77, "head_sha": run["sha"]}]})); sys.exit()
if take("api_errors"): sys.exit("HTTP 500")
if take("api_empty"): sys.exit()
run["polls"] += 1; (state / "run.json").write_text(json.dumps(run))
done = run["polls"] > 1
print(json.dumps({"status": "completed" if done else "in_progress",
    "conclusion": (None if take("no_conclusion") else plan.get("conclusion", "success")) if done else None,
    "head_sha": plan.get("sha", run["sha"]), "event": "workflow_dispatch", "path": ".github/workflows/browser.yml",
    "html_url": "https://github.com/o/r/actions/runs/77"}))
'''


def step(workflow, name):
    """The shell text of one step, as the runner would run it."""
    text = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
    body = text.split(f"- name: {name}\n", 1)[1].split("run: |\n", 1)[1]
    lines = []
    for line in body.splitlines():
        if line.strip() and len(line) - len(line.lstrip()) < 10:
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


@unittest.skipUnless(BASH and shutil.which("git"), "needs bash and git")
class CheckedPushTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.origin, self.work, self.fake = self.dir / "origin.git", self.dir / "work", self.dir / "fake"
        self.fake.mkdir()
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.dir)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=self.dir)
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false")):
            self.git("config", key, value)
        (self.work / "scripts").mkdir()
        (self.work / "site/data").mkdir(parents=True)
        source = (ROOT / "scripts/checked_push.py").read_text(encoding="utf-8")
        source = re.sub(r"^POLL_SECONDS = 5$", "POLL_SECONDS = 0.05", source, flags=re.M)
        source = re.sub(r"^FIND_SECONDS = 90$", "FIND_SECONDS = 2", source, flags=re.M)
        source = source.replace("min(2 ** number, 20)", "0.05")
        if os.name == "nt":
            # Windows does not start a shell script by its name.
            source = source.replace('"gh", ', f'{sys.executable!r}, {str(self.fake / "gh.py")!r}, ')
        (self.work / "scripts/checked_push.py").write_text(source, encoding="utf-8")
        # Stands in for the real request, whose rules have their own tests.
        (self.work / "scripts/manage_subscription.py").write_text(
            "from pathlib import Path\np = Path('sources.json')\n"
            "if 'new' not in p.read_text(): p.write_text('[\"new\"]')\n", encoding="utf-8")
        for name in ("sources.json", "site/data/candidates.json", "site/data/source_catalog.json"):
            (self.work / name).write_text("[]", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "start")
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "-u", "origin", "main")
        self.start = self.main()
        (self.fake / "gh.py").write_text(FAKE_GH, encoding="utf-8")
        python = Path(sys.executable).as_posix()
        for name, target in (("gh", f'"{python}" "{(self.fake / "gh.py").as_posix()}"'), ("python", f'"{python}"')):
            (self.fake / name).write_text(f'#!/bin/sh\nexec {target} "$@"\n', encoding="utf-8", newline="\n")
            (self.fake / name).chmod(0o755)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.work, check=True, capture_output=True, text=True).stdout.strip()

    def main(self):
        return self.git("--git-dir", str(self.origin), "rev-parse", "main")

    def automation(self, workflow, **plan):
        (self.fake / "plan.json").write_text(json.dumps({"origin": str(self.origin), **plan}), encoding="utf-8")
        if workflow == "discover.yml":
            (self.work / "site/data/candidates.json").write_text('["fresh"]', encoding="utf-8")
            name = "Save weekly candidates"
        else:
            name = "Verify issue and update source list"
        env = {**os.environ, "FAKE": str(self.fake), "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1",
               "GITHUB_RUN_ATTEMPT": "1", "PATH": str(self.fake) + os.pathsep + os.environ["PATH"]}
        done = subprocess.run([BASH, "-e", "-c", step(workflow, name)], cwd=self.work, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=120)
        self.output = done.stdout + done.stderr
        branches = self.git("--git-dir", str(self.origin), "for-each-ref", "--format=%(refname:short)")
        self.assertEqual(branches, "main", self.output)
        return done.returncode

    def assert_published(self, workflow, **plan):
        self.assertEqual(self.automation(workflow, **plan), 0, self.output)
        self.assertNotEqual(self.main(), self.start, self.output)
        self.assertIn(self.main(), (self.fake / "status.txt").read_text())

    def assert_refused(self, message, **plan):
        self.assertEqual(self.automation("discover.yml", **plan), 1, self.output)
        self.assertEqual(self.main(), self.start)
        self.assertIn(message, self.output)
        self.assertFalse((self.fake / "status.txt").exists())

    def test_both_workflows_publish(self):
        for workflow in ("discover.yml", "subscriptions.yml"):
            with self.subTest(workflow):
                self.setUp()
                self.assert_published(workflow)

    def test_temporary_answers_are_repeated(self):
        self.assert_published("discover.yml", api_errors=2, api_empty=2, no_conclusion=2, status_errors=2)

    def test_run_is_found_when_the_list_is_late(self):
        self.assert_published("discover.yml", dispatch_silent=1, list_empty=4)

    def test_failed_start_is_repeated(self):
        self.assert_published("subscriptions.yml", dispatch_errors=1)

    def test_main_that_moved_is_kept(self):
        for workflow, change in (("discover.yml", "site/data/candidates.json"), ("subscriptions.yml", "sources.json")):
            with self.subTest(workflow):
                self.setUp()
                self.assert_published(workflow, main_moves=1)
                log = self.git("--git-dir", str(self.origin), "log", "--format=%s", "main").splitlines()
                self.assertIn("other", log[1])
                self.assertEqual(self.git("--git-dir", str(self.origin), "diff", "--name-only", "main^", "main"), change)
                self.assertEqual((self.fake / "calls.txt").read_text().count("workflow run"), 2)

    def test_failed_check_stops(self):
        self.assert_refused("ended with failure", conclusion="failure")

    def test_other_commit_is_refused(self):
        self.assert_refused("does not belong to this commit", sha="0" * 40)

    def test_unreachable_api_says_why(self):
        self.assert_refused("gave up after 5 attempts", api_errors=99)

    def test_unexpected_file_is_refused(self):
        (self.work / "site/data/source_catalog.json").write_text("[1]", encoding="utf-8")
        (self.work / "other.txt").write_text("x", encoding="utf-8")
        self.git("add", "other.txt")
        self.assert_refused("Unexpected automation changes")


if __name__ == "__main__":
    unittest.main()
