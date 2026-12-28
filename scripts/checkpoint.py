"""Read and rotate single-commit feed snapshots. Run from the repository root."""
import argparse
from datetime import date, datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

if __package__:
    from .data_paths import LOCAL_ARTICLES as FILE
else:
    from data_paths import LOCAL_ARTICLES as FILE

LIVE = "feed-data"
BACKUPS = "feed-backups"
KEEP_DAYS = 14


def git(*args, data=None):
    return subprocess.run(["git", *args], input=data, stdout=subprocess.PIPE, check=True).stdout


def fetch(branch):
    ref = f"refs/heads/{branch}"
    if not git("ls-remote", "--heads", "origin", ref):
        return ""
    local = f"refs/technews/{branch}"
    git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", f"+{ref}:{local}")
    return git("rev-parse", local).decode().strip()


def validate(raw):
    doc = json.loads(raw)
    articles = doc["articles"]
    if not isinstance(articles, list) or not articles or not doc["sources"]:
        raise ValueError("Empty or invalid checkpoint")
    ids = {item["id"] for item in articles}
    if len(ids) != len(articles) or not all(ids):
        raise ValueError("Duplicate or missing article IDs")
    for item in articles:
        datetime.fromisoformat(item["publishedAt"].replace("Z", "+00:00"))
        if not item["sourceIds"] or not item["url"].startswith(("https://", "http://")):
            raise ValueError("Invalid article")
    return raw


def snapshot(commit, filename="articles.json"):
    if not commit:
        raise ValueError("Missing checkpoint branch. Select a dated backup to restore.")
    return validate(git("show", f"{commit}:{filename}"))


def publish(branch, expected, files):
    # Keep only one root commit. Refuse to overwrite a concurrent update.
    tree = git("mktree", data=b"".join(
        f"100644 blob {blob}\t{name}\n".encode() for name, blob in sorted(files.items())
    )).decode().strip()
    commit = git("-c", "user.name=github-actions[bot]",
                 "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                 "commit-tree", tree, "-m", f"Update {branch}").decode().strip()
    ref = f"refs/heads/{branch}"
    git("push", "--quiet", f"--force-with-lease={ref}:{expected}", "origin", f"{commit}:{ref}")
    return commit


def backup(live, today):
    previous = fetch(BACKUPS)
    files = {}
    if previous:
        for line in git("ls-tree", previous).decode().splitlines():
            info, name = line.split("\t")
            day = date.fromisoformat(name.removesuffix(".json"))
            if name != f"{day}.json" or day > today:
                raise ValueError("Unexpected backup tree")
            if (today - day).days < KEEP_DAYS:
                files[name] = info.split()[2]
    name = f"{today}.json"
    if name in files:
        return
    snapshot(live)
    files[name] = git("rev-parse", f"{live}:articles.json").decode().strip()
    publish(BACKUPS, previous, files)


def load(restore, prepare, base=False):
    live = fetch(LIVE)
    if restore:
        raw = snapshot(fetch(BACKUPS), f"{date.fromisoformat(restore)}.json")
    else:
        raw = snapshot(live)
    if prepare:
        if live and not restore:
            backup(live, datetime.now(timezone(timedelta(hours=9))).date())
    if prepare or base:
        # Each Actions job uses a fresh checkout. Save the exact ref for the lease.
        Path(".git/technews-base").write_text(live, encoding="ascii")
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_bytes(raw)


def save():
    base = Path(".git/technews-base").read_text(encoding="ascii")
    blob = git("hash-object", "-w", "--stdin", data=validate(FILE.read_bytes())).decode().strip()
    if base and git("rev-parse", f"{base}:articles.json").decode().strip() == blob:
        return
    # A later save of the same job replaces this commit.
    Path(".git/technews-base").write_text(publish(LIVE, base, {"articles.json": blob}), encoding="ascii")


def preview(restore, port, local=False):
    from build_site import build
    if local:
        raw = validate(FILE.read_bytes())
    elif restore:
        raw = snapshot(fetch(BACKUPS), f"{date.fromisoformat(restore)}.json")
    else:
        raw = snapshot(fetch(LIVE))
    with TemporaryDirectory() as temp:
        target = Path(temp) / "site"
        build(Path("site"), target, articles=raw)
        handler = partial(SimpleHTTPRequestHandler, directory=str(target))
        with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
            print(f"Preview http://127.0.0.1:{server.server_port}/ (Ctrl+C to stop)", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    for action in ("preview", "load", "save"):
        parser = commands.add_parser(action)
        if action != "save":
            source = parser.add_mutually_exclusive_group()
            source.add_argument("--restore", default="", metavar="YYYY-MM-DD")
        if action == "preview":
            source.add_argument("--local", action="store_true", help="Preview the local collection")
            parser.add_argument("--port", type=int, default=8000)
        if action == "load":
            parser.add_argument("--prepare", action="store_true", help="Keep a daily backup and allow saving")
            parser.add_argument("--base", action="store_true", help="Allow saving without another backup")
    args = cli.parse_args()
    if args.command == "preview":
        preview(args.restore, args.port, args.local)
    elif args.command == "load":
        load(args.restore, args.prepare, args.base)
    else:
        save()
