"""Send a report to the summary of the Actions run without losing its warnings.

  python scripts/weekly_quality.py | python scripts/summary.py        (in a step with `shell: bash`, for pipefail)

Actions reads `::warning::` only from the log of a step. A report redirected to $GITHUB_STEP_SUMMARY took its warnings
along into that file, where nobody was told: run 52304008864 filled 3 of 24 places and had no annotation. This filter
prints the warnings, errors and notices to the log as commands and puts them on top of the summary as text. The rest of
the report goes to the summary and, with commands switched off, to the log, because it quotes headlines of other people.
"""
import os
import re
import secrets
import sys

COMMAND = re.compile(r"^\s*::(error|warning|notice)(?: [^:]*)?::(.*)$")
NAMES = {"error": "오류", "warning": "경고", "notice": "알림"}
# Actions shows ten annotations of a level per step and drops the others without a word.
SHOWN = 10
# A summary above 1 MiB is refused as a whole.
LARGEST = 1_000_000


def split(lines):
    """Return {level: messages} and the other lines."""
    found, body = {level: [] for level in NAMES}, []
    for line in lines:
        if hit := COMMAND.match(line):
            message = hit[2].strip()
            if message not in found[hit[1]]:
                found[hit[1]].append(message)
        else:
            body.append(line)
    return found, body


def commands(found):
    """One command per annotation. The last one names everything that would not be shown."""
    for level, messages in found.items():
        if len(messages) > SHOWN:
            messages = messages[:SHOWN - 1] + [f"{len(messages) - SHOWN + 1} more: " + " / ".join(messages[SHOWN - 1:])]
        for message in messages:
            # A percent sign starts an escape. Those that are escaped already stay.
            yield f"::{level}::" + re.sub(r"%(?!25|0A|0D)", "%25", message)


def page(found, body):
    """The summary: what needs attention first."""
    top = []
    for level, messages in found.items():
        if messages:
            top += [f"> **{NAMES[level]} {len(messages)}건**", ">"]
            top += ["> - " + m.replace("%0A", " ").replace("%25", "%").replace("<", "&lt;") for m in messages] + [""]
    text = "\n".join(top + body) + "\n"
    raw = text.encode()
    if len(raw) > LARGEST:
        text = raw[:LARGEST].decode(errors="ignore") + "\n\n(너무 길어 줄였습니다. 전체는 실행 로그에 있습니다.)\n"
    return text


def main():
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8", errors="replace")
    found, body = split(sys.stdin.read().splitlines())
    # A command counts only at the start of a line, and the program before this one may have left its line open:
    # in run 52458387940 the first warning stood behind `{"status":"ok"}` and was lost.
    print()
    for command in commands(found):
        print(command)
    mark = secrets.token_hex(16)
    print(f"::stop-commands::{mark}", *body, f"::{mark}::", sep="\n", flush=True)
    if target := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf8", newline="\n") as file:
            file.write(page(found, body))


if __name__ == "__main__":
    main()
