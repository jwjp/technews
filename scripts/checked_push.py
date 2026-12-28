#!/usr/bin/env python3
"""Advance main by one automated commit after the browser check passed for that exact commit.

Exit codes: 0 when main holds the commit, 3 when main moved first so the caller can reapply
the change, and 1 for every other failure. Each step prints what it saw.
"""
import json
import os
import re
import subprocess
import sys
import time

WORKFLOW = "browser.yml"
ALLOWED = re.compile(r"sources[.]json|site/data/(candidates|source_catalog)[.]json")
MOVED = 3
# The check needs about a minute and may first wait for a runner. Its own limit is five minutes.
WAIT_SECONDS = 900
POLL_SECONDS = 5
FIND_SECONDS = 90


class Stop(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def log(message):
    print(time.strftime("%H:%M:%S", time.gmtime()), message, flush=True)


def run(*command):
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def git(*args):
    code, out, err = run("git", *args)
    if code:
        raise Stop(f"git {args[0]} failed ({code}): {err}")
    return out


def retry(what, attempt, tries=5):
    """Repeat until attempt() returns something. It returns (value, problem)."""
    for number in range(1, tries + 1):
        value, problem = attempt()
        if value is not None:
            return value
        log(f"{what}: attempt {number}/{tries}: {problem}")
        if number < tries:
            time.sleep(min(2 ** number, 20))
    raise Stop(f"{what}: gave up after {tries} attempts")


def api(path, *fields, method="GET"):
    """Call the API. An empty or cut answer is a temporary problem, not a result."""
    code, out, err = run("gh", "api", "-X", method, path, *fields)
    if code:
        return None, f"gh api exit {code}: {(err or out)[:300]}"
    try:
        value = json.loads(out)
    except ValueError:
        return None, f"unreadable answer: {out[:100]!r}"
    return (value, "") if value else (None, "empty answer")


def remote_main():
    def ask():
        code, out, err = run("git", "ls-remote", "origin", "refs/heads/main")
        return (out.split()[0], "") if not code and out else (None, err or "empty answer")
    return retry("Reading main", ask)


def find_run(repo, branch, sha):
    """Look a run up by its branch. The list may lag, so the commit is compared here."""
    found, problem = api(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?branch={branch}&event=workflow_dispatch&per_page=20")
    if found is None:
        return None, problem
    ids = [item["id"] for item in found.get("workflow_runs", []) if item.get("head_sha") == sha]
    return (max(ids), "") if ids else (None, "the run is not listed yet")


def start_check(repo, branch, sha):
    for number in (1, 2, 3):
        code, out, err = run("gh", "workflow", "run", WORKFLOW, "--repo", repo, "--ref", branch)
        if match := re.search(r"/actions/runs/(\d+)", out):
            return int(match[1])
        log(f"Starting the check: attempt {number}/3, exit {code}, no run number in the answer {(err or out)[:200]!r}")
        # The request may have been accepted although the answer was lost. Look before asking again.
        deadline = time.monotonic() + (FIND_SECONDS if not code else FIND_SECONDS / 3)
        while time.monotonic() < deadline:
            found, problem = find_run(repo, branch, sha)
            if found:
                return found
            time.sleep(POLL_SECONDS)
        log(f"No check found: {problem}")
    raise Stop("The browser check could not be started")


def wait_for_check(repo, number, sha):
    """Follow one run by its number. Its status and URL come from the same answer."""
    deadline, last = time.monotonic() + WAIT_SECONDS, None
    while time.monotonic() < deadline:
        item = retry("Reading the check", lambda: api(f"repos/{repo}/actions/runs/{number}"))
        state = (item.get("status"), item.get("conclusion"))
        if state != last:
            log(f"Check {number}: {state[0]}, conclusion {state[1]}")
            last = state
        # A finished run may briefly have no conclusion, which is not an answer yet.
        if state[0] == "completed" and state[1]:
            if state[1] != "success":
                raise Stop(f"The browser check ended with {state[1]}: {item.get('html_url')}")
            wrong = [name for name, value in (("head_sha", sha), ("event", "workflow_dispatch"),
                                              ("path", f".github/workflows/{WORKFLOW}"))
                     if str(item.get(name)).split("@")[0] != value]
            if wrong or not item.get("html_url"):
                raise Stop(f"Run {number} does not belong to this commit: {', '.join(wrong) or 'no address'}")
            return item["html_url"]
        time.sleep(POLL_SECONDS)
    raise Stop(f"The browser check did not finish in {WAIT_SECONDS} seconds: run {number}, last state {last}")


def advance(sha, parent):
    """Push without force. The branch rules still decide whether the commit is accepted."""
    def push():
        code, out, err = run("git", "push", "origin", f"{sha}:refs/heads/main")
        now = remote_main()
        if now == sha:
            return True, ""
        if now != parent:
            raise Stop(f"main moved from {parent[:7]} to {now[:7]} during the check", MOVED)
        # The status that was just posted may need a moment before the rules see it.
        return None, f"push exit {code}: {err[-400:]}"
    retry("Advancing main", push)


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    sha, parent = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^")
    changed = git("diff", "--name-only", parent, sha).splitlines()
    log(f"Commit {sha[:7]} on {parent[:7]} changes {', '.join(changed) or 'nothing'}")
    if not changed or any(not ALLOWED.fullmatch(name) for name in changed):
        raise Stop("Unexpected automation changes")
    now = remote_main()
    if now != parent:
        raise Stop(f"main is at {now[:7]}, not {parent[:7]}", MOVED)
    branch = f"automation/{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-{sha[:7]}"

    def stage():
        code, _, err = run("git", "push", "origin", f"{sha}:refs/heads/{branch}")
        return (True, "") if not code else (None, err[-400:])
    try:
        retry("Pushing the temporary branch", stage)
        log(f"Pushed {branch}")
        number = start_check(repo, branch, sha)
        log(f"Started check {number}")
        url = wait_for_check(repo, number, sha)
        log(f"Check passed for {sha}: {url}")
        retry("Recording the result", lambda: api(
            f"repos/{repo}/statuses/{sha}", "-f", "context=browser", "-f", "state=success", "-f", f"target_url={url}",
            method="POST"))
        advance(sha, parent)
        log(f"main is now {sha[:7]}")
    finally:
        code, _, err = run("git", "push", "origin", "--delete", branch)
        log(f"Removed {branch}" if not code else f"Could not remove {branch}: {err[-200:]}")


if __name__ == "__main__":
    try:
        main()
    except Stop as problem:
        print(f"::{'warning' if problem.code == MOVED else 'error'}::checked_push: {problem}", flush=True)
        sys.exit(problem.code)
