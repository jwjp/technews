"""Keep the branch `quality-history` in the private backup, and prove that it can be rebuilt from there alone.

quality/weekly-rounds.json.gz holds the newest record. That is enough to go on, but not to show that nobody changed
an earlier one. Two more files do: history.bundle has every commit of the branch, and ledger.json lists these commits
with their number of rounds and pairs and the checksum of their record. The ledger lies outside the public repository,
so a branch that was rewritten there, even from its first commit on, no longer continues it.

  python scripts/history_backup.py export <folder>    refuse a branch that lost, changed or repeated anything, else copy it
  python scripts/history_backup.py drill <folder>     rebuild the branch from the folder in a repository of its own, compare
                                                      it with the real one, go on from it, and damage it in every known way

The drill never writes to the real branch: its repositories live in a temporary folder and know no other remote.
"""
from contextlib import redirect_stdout
from copy import deepcopy
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __package__:
    from . import quality_history as history
else:
    import quality_history as history

BUNDLE, LEDGER, RECORD = "quality/history.bundle", "quality/ledger.json", "quality/weekly-rounds.json.gz"


def content(commit):
    return history.git("show", f"{commit}:{history.FILE}")


def entries(ref=history.REF):
    """What the ledger says about every commit, oldest first."""
    found = []
    for commit in history.git("rev-list", "--topo-order", "--reverse", ref).decode().split():
        raw = content(commit)
        try:
            count = history.totals(history.checked(json.loads(raw)))
        except (ValueError, KeyError, TypeError, AttributeError):
            # Kept in the ledger, because a later commit may have repaired it.
            count = None
        found.append(dict(commit=commit, sha256=sha256(raw).hexdigest(), totals=count))
    return found


def compare(ledger, present):
    """Errors when the branch does not go on from the ledger."""
    errors, known = [], {entry["commit"]: entry for entry in present}
    for entry in ledger:
        if entry["commit"] not in known:
            errors.append(f"{history.BRANCH} was rewritten: commit {entry['commit'][:7]} of the private ledger is gone")
        elif known[entry["commit"]] != entry:
            errors.append(f"The record of commit {entry['commit'][:7]} is not the one in the private ledger")
    before, after = ([e["totals"] for e in side if e["totals"]] for side in (ledger, present))
    if before and after:
        for field, name in (("checks", "quality checks"), ("rounds", "rounds"), ("pairs", "pairs")):
            if after[-1][field] < before[-1][field]:
                errors.append(f"{history.BRANCH} went from {before[-1][field]} to {after[-1][field]} {name}")
    return errors


def read_ledger(folder):
    path = Path(folder) / LEDGER
    return json.loads(path.read_bytes()) if path.exists() else []


def problems(folder, remote="origin", first=history.FIRST):
    """Everything that is wrong with the branch, seen from its own commits and from the private ledger."""
    if not history.branch(remote)[0]:
        return [f"The branch {history.BRANCH} does not exist"]
    return history.chain(first) + compare(read_ledger(folder), entries())


def export(folder, remote="origin", first=history.FIRST):
    if errors := problems(folder, remote, first):
        # The good copy stays as it is.
        raise SystemExit("\n".join("::error::" + e for e in errors))
    present, folder = entries(), Path(folder)
    if read_ledger(folder) != present or not (folder / BUNDLE).exists():
        (folder / BUNDLE).parent.mkdir(parents=True, exist_ok=True)
        history.git("bundle", "create", "--quiet", str((folder / BUNDLE).resolve()), history.REF)
        (folder / LEDGER).write_text(json.dumps(present, indent=1) + "\n", encoding="utf8", newline="\n")
    print(f"Private copy: {len(present)} commits, {present[-1]['totals']}")


def rebuild(folder, origin):
    """Put the branch into the empty repository `origin`, from the private files only. Returns its commits."""
    bundle, ref = str((Path(folder) / BUNDLE).resolve()), f"refs/heads/{history.BRANCH}"
    history.git("init", "--quiet", "--bare", str(origin))
    history.git("-C", str(origin), "bundle", "verify", "--quiet", bundle)
    history.git("-C", str(origin), "fetch", "--quiet", bundle, f"{history.REF}:{ref}")
    history.git("-C", str(origin), "fsck", "--strict", "--no-progress", "--no-dangling")
    return history.git("-C", str(origin), "rev-list", "--topo-order", "--reverse", ref).decode().split()


def damages(record):
    """Every way in which a record can go wrong, by name. The newest commit would then hold it."""
    def edit(change):
        copy = deepcopy(record)
        change(copy)
        return copy
    blind = record["blind"]
    yield "a round is missing", edit(lambda r: r["blind"].pop(0))
    yield "a check is missing", edit(lambda r: r["history"].pop(0))
    yield "a pair is missing", edit(lambda r: r["blind"][0]["pairs"].pop())
    yield "a judgment was changed", edit(lambda r: r["blind"][0]["pairs"][0].update(label="B" if blind[0]["pairs"][0]["label"] != "B" else "A"))
    yield "a round stands twice", edit(lambda r: r["blind"].append(deepcopy(blind[0])))
    if len(blind) > 1:
        yield "two rounds changed places", edit(lambda r: r["blind"].insert(0, r["blind"].pop(1)))


def drill(folder, remote="origin", first=history.FIRST):
    """Returns the lines of a report. Raises SystemExit when a step fails."""
    def need(good, name):
        if not good:
            raise SystemExit(f"::error::복구 시험 실패: {name}")
        lines.append(f"- {name}: 확인")
    lines, folder, home = [], Path(folder).resolve(), os.getcwd()
    if not history.branch(remote)[0]:
        # The real branch is gone. The drill then tells whether it can be brought back.
        lines.append(f"::error::운영 저장소에 {history.BRANCH} 브랜치가 없음. 비공개 백업에서 되살려야 함")
        live = None
    else:
        live = [(e["commit"], content(e["commit"])) for e in entries()]
    ledger = read_ledger(folder)
    ref = f"refs/heads/{history.BRANCH}"
    # On Windows git keeps its files read-only, which must not turn a finished drill into an error.
    with TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        origin, work = Path(temporary, "origin.git"), Path(temporary, "work")
        commits = rebuild(folder, origin)
        need(commits == [e["commit"] for e in ledger], f"비공개 백업만으로 브랜치 재구성 (커밋 {len(commits)}개)")
        if live:
            held = [(c, content_of(origin, c)) for c in commits]
            need(held == live[:len(held)], f"운영 브랜치와 커밋 ID와 내용이 모두 같음 ({len(held)}/{len(live)}개)")
        newest = json.loads(content_of(origin, commits[-1]))
        single = json.loads(gzip.decompress((folder / RECORD).read_bytes()))
        need(all(single[f] == newest[f] for f in history.FIELDS), "압축본 한 파일만으로도 같은 이력")
        history.git("init", "--quiet", str(work))
        history.git("-C", str(work), "remote", "add", "origin", str(origin))
        floor = work / "floor.json"
        floor.write_text(history.text(history.checked(single)), encoding="utf8", newline="\n")
        usual, history.FLOOR = history.FLOOR, floor
        try:
            os.chdir(work)
            with redirect_stdout(io.StringIO()):
                clean = problems(folder, first=first)
                following = deepcopy(newest)
                following["history"].append(dict(date="2100-01-01T00:00:00Z"))
                following["blind"].append(dict(date="2100-01-01T00:00:00Z", protocol=0, pairs=[dict(ids=["drill-a", "drill-b"], label="C")]))
                Path("next.json").write_text(json.dumps(following), encoding="utf8")
                history.store("next.json", tries=1)
                after = problems(folder, first=first)
                grown = history.totals(history.branch()[0])
            need(not clean, "복구한 이력의 검사에 오류 없음")
            need(not after and grown["rounds"] == len(newest["blind"]) + 1, "복구한 브랜치에 다음 회차가 이어짐")
            for name, record in damages(newest):
                put(record, commits[-1], ref)
                with redirect_stdout(io.StringIO()):
                    found = problems(folder, first=first)
                need(found, f"이상 감지: {DAMAGE[name]}")
            # The same rounds under new commits, as after a forced push.
            put(newest, None, ref)
            with redirect_stdout(io.StringIO()):
                found = problems(folder, first=first)
            need(found, "이상 감지: 브랜치를 새 커밋으로 다시 씀")
            history.git("push", "--quiet", "origin", f":{ref}")
            need(problems(folder, first=first), "이상 감지: 브랜치가 없어짐")
        finally:
            history.FLOOR = usual
            os.chdir(home)
    if live:
        behind = len(live) - len(ledger)
        if behind:
            lines.append(f"- 운영 브랜치가 비공개 백업보다 커밋 {behind}개 앞서 있음")
        need([(e["commit"], content(e["commit"])) for e in entries()] == live, "시험 뒤 운영 브랜치의 이력이 그대로임")
    return lines


DAMAGE = {"a round is missing": "평가 회차 누락", "a check is missing": "품질 점검 누락", "a pair is missing": "기사 쌍 감소",
          "a judgment was changed": "판정 변조", "a round stands twice": "평가 회차 중복", "two rounds changed places": "순서 뒤바뀜"}


def content_of(repository, commit):
    return history.git("-C", str(repository), "show", f"{commit}:{history.FILE}")


def put(record, parent, ref):
    """Overwrite the branch of the isolated repository in the present folder."""
    blob = history.git("hash-object", "-w", "--stdin", data=history.text(record).encode()).decode().strip()
    tree = history.git("mktree", data=f"100644 blob {blob}\t{history.FILE}\n".encode()).decode().strip()
    commit = history.git("-c", "user.name=drill", "-c", "user.email=drill@localhost", "commit-tree", tree,
                         *(["-p", parent] if parent else []), "-m", "Damage").decode().strip()
    history.git("push", "--quiet", "--force", "origin", f"{commit}:{ref}")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 3 and sys.argv[1] == "export":
        export(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "drill":
        print("## 평가 이력 복구 시험\n\n비공개 백업의 파일만으로 격리된 저장소에 되살려 확인했습니다. 운영 브랜치는 읽기만 합니다.\n")
        print("\n".join(drill(sys.argv[2])))
    else:
        raise SystemExit(__doc__)
