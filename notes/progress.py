#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Terminal progress view of notes/roadmap.md.

Run: uv run notes/progress.py [PATH] [--watch [SECONDS]] [--check] [--selftest]
"""

import argparse
import os
import re
import shutil
import sys
import textwrap
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("todo", "doing", "done", "blocked", "dropped")
FINISHED = ("done", "dropped")
# A todo task is shown as "ready" or "waiting", from its needs.
COLOUR = {
    "done": "32",
    "doing": "33",
    "ready": "36",
    "waiting": "",
    "blocked": "31",
    "dropped": "2",
}
MARK = {
    "done": "[x]",
    "doing": "[>]",
    "ready": "[ ]",
    "waiting": "[~]",
    "blocked": "[!]",
    "dropped": "[-]",
}
BAR = 20


@dataclass(frozen=True, kw_only=True)
class Task:
    id: str
    text: str
    needs: tuple[str, ...]  # "T1.2", "D3", "D6-B", "phase 1"
    done_when: str
    status: str
    why: str  # the text after "status:"
    owner: str
    files: tuple[str, ...]  # what a worker may change


@dataclass(frozen=True, kw_only=True)
class Decision:
    id: str
    question: str
    blocks: tuple[str, ...]  # unfinished tasks that wait on it


@dataclass(frozen=True, kw_only=True)
class Plan:
    state: dict[str, str]
    phases: list[tuple[str, list[Task]]]
    decisions: list[Decision]
    waits: dict[str, list[str]]  # unmet needs of each unfinished task
    problems: list[str]

    def shown(self, t: Task) -> str:
        if t.status != "todo":
            return t.status
        return "waiting" if self.waits[t.id] else "ready"


def cells(line: str) -> list[str]:
    # Markdown writes a pipe inside a cell as "\|", so split on bare pipes only.
    parts = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [
        c.strip().replace("\\|", "|").replace("**", "").replace("`", "") for c in parts
    ]


def parse(text: str) -> Plan:
    bullets = re.findall(
        r"^- \*\*(Updated|Stage|Next action):\*\* (.*(?:\n  .*)*)", text, re.M
    )
    state = {key: " ".join(value.split()) for key, value in bullets}
    phases: list[tuple[str, list[Task]]] = []
    for line in text.splitlines():
        if m := re.match(r"### (Phase \d+: [^(]+)", line):
            phases.append((m[1].strip(), []))
        elif re.match(r"\| T\d+\.\d+ \|", line):
            # pad so a short row fails the status check, not an IndexError
            c = cells(line) + [""] * 6
            status, _, why = c[4].partition(":")
            if status.strip() not in STATUSES or not phases:
                sys.exit(
                    f"progress.py: unknown status {c[4]!r} "
                    f"(or row outside a phase) in row:\n{line}"
                )
            phases[-1][1].append(
                Task(
                    id=c[0],
                    text=c[1],
                    needs=tuple(n.strip() for n in c[2].split(",") if n.strip()),
                    done_when=c[3],
                    status=status.strip(),
                    why=why.strip(),
                    owner=c[5],
                    files=tuple(
                        re.sub(r"\s*\(new\)$", "", f.strip())
                        for f in c[6].split(",")
                        if f.strip()
                    ),
                )
            )

    all_tasks = [t for _, ts in phases for t in ts]
    tasks = {t.id: t for t in all_tasks}
    by_phase = {name.split(":")[0].lower(): ts for name, ts in phases}
    # Open decisions are the "**D<n>. Question**" blocks. An answered one moves
    # to the "Decided:" table, which names it ("D3", or one item: "D6-A").
    opened = re.findall(r"^\*\*(D\d+)\. (.+?)\*\*", text, re.M)
    open_ids = {d for d, _ in opened}
    table = re.search(r"^Decided:\n\n((?:\|.*\n?)+)", text, re.M)
    decided = set(re.findall(r"\bD\d+(?:-[A-Z])?\b", table[1] if table else ""))
    problems = [
        f"{i}: two rows have this id"
        for i, n in Counter(t.id for t in all_tasks).items()
        if n > 1
    ]

    def met(need: str, owner: str) -> bool:
        if need in tasks:
            return tasks[need].status in FINISHED
        if need in by_phase:
            return all(t.status in FINISHED for t in by_phase[need])
        base = need.split("-")[0]
        if base in open_ids:
            return need in decided
        if any(d.split("-")[0] == base for d in decided):
            return True
        problems.append(f"{owner}: needs {need!r}, which is not in this file")
        return False

    waits: dict[str, list[str]] = {}
    for t in tasks.values():
        if t.status in FINISHED:
            continue
        waits[t.id] = [n for n in t.needs if not met(n, t.id)]
        if not t.done_when:
            problems.append(f"{t.id}: no 'Done when' check")
        if t.status == "doing" and waits[t.id]:
            problems.append(f"{t.id}: doing, but waits on {', '.join(waits[t.id])}")
        if "Sonnet" in t.owner and not t.files:
            problems.append(f"{t.id}: a Sonnet task lists no files")
    doing = [t for t in tasks.values() if t.status == "doing"]
    problems += [
        f"{a.id} and {b.id} are both doing and share {', '.join(shared)}"
        for i, a in enumerate(doing)
        for b in doing[i + 1 :]
        if (shared := sorted(set(a.files) & set(b.files)))
    ]

    decisions = [
        Decision(
            id=d,
            question=q.strip(),
            blocks=tuple(
                i for i, w in waits.items() if any(n.split("-")[0] == d for n in w)
            ),
        )
        for d, q in opened
    ]
    return Plan(
        state=state,
        phases=phases,
        decisions=decisions,
        waits=waits,
        problems=problems,
    )


def paint(s: str, code: str, colour: bool) -> str:
    return f"\033[{code}m{s}\033[0m" if colour and code else s


def cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(n - 1, 0)] + "…"


def render(text: str, colour: bool, width: int) -> str:
    p = parse(text)
    title = m[1] if (m := re.search(r"^# (.+)", text, re.M)) else "roadmap.md"
    out = [paint(title, "1", colour)]
    out += [
        textwrap.fill(f"{k}: {v}", width, subsequent_indent="  ")
        for k, v in p.state.items()
    ]
    if p.problems:
        out += ["", paint(f"Problems ({len(p.problems)})", "1;31", colour)]
        out += [paint(f"  {x}", "31", colour) for x in p.problems]

    name_w = max([len(name) for name, _ in p.phases] + [5])

    def summary(name: str, tasks: list[Task]) -> str:
        live = [t for t in tasks if t.status != "dropped"]
        n = Counter(p.shown(t) for t in live)
        fill = BAR * n["done"] // len(live) if live else 0
        extra = "".join(
            f"  {n[s]} {s}" for s in ("doing", "ready", "waiting", "blocked") if n[s]
        )
        bar = "#" * fill + "." * (BAR - fill)
        count = f"{n['done']:>2}/{len(live):<2}"
        return f"{name:<{name_w}}  [{bar}] {count}{extra}".rstrip()

    every = [t for _, tasks in p.phases for t in tasks]
    out += [""] + [summary(name, tasks) for name, tasks in p.phases]
    out.append(paint(summary("Total", every), "1", colour))
    ready = [t.id for t in every if p.shown(t) == "ready"]
    out += [
        "",
        paint(
            textwrap.fill(
                "Ready now: " + (", ".join(ready) or "none"),
                width,
                subsequent_indent="  ",
            ),
            "1;36",
            colour,
        ),
    ]

    for name, tasks in p.phases:
        out += ["", paint(name, "1", colour)]
        for t in tasks:
            shown = p.shown(t)
            why = ", ".join(p.waits[t.id]) if shown == "waiting" else t.why
            head = f"  {t.id:<5} {MARK[shown]} "
            tail = f"  ({shown}: {why})" if why else ""
            out.append(
                paint(
                    head + cut(t.text, width - len(head) - len(tail)) + tail,
                    COLOUR[shown],
                    colour,
                )
            )

    out += ["", paint(f"Open decisions ({len(p.decisions)})", "1", colour)]
    for d in p.decisions:
        blocks = f"  blocks {len(d.blocks)}: {', '.join(d.blocks)}" if d.blocks else ""
        out.append(
            textwrap.fill(
                f"{d.id:<4} {d.question}{blocks}",
                width,
                initial_indent="  ",
                subsequent_indent=" " * 7,
            )
        )
    return "\n".join(out)


SAMPLE = r"""# Sample
- **Updated:** 2026-01-01.
- **Next action:** answer D1
  and go.

**D1. Use a pool?** Prose follows.

**D2. Rename it?** Nothing waits on this.

**D3. Split it?** Item A is answered.

Decided:

| Date | Decision |
|---|---|
| 2026-01-01 | D3-A: split the reader |

### Phase 1: first (release-plan.md)
| T1.1 | `a.py`: build | | `rg 'a\|b' src` finds nothing | done | |
| T1.2 | b | T1.1 | y | todo | jb |
| T1.3 | c | D3-A | z | todo | |
| T1.4 | d | D3-B, D1 | z | todo | |
### Phase 2: second
| T2.1 | e | phase 1 | z | todo | Sonnet | |
| T2.2 | f | | | dropped: not needed | |
| T2.3 | g | T2.1, T9.9 | | doing | | `a.py` (new), b.py |
| T2.4 | h | | z | doing | Sonnet | a.py |
"""


def selftest() -> None:
    p = parse(SAMPLE)
    assert p.state == {"Updated": "2026-01-01.", "Next action": "answer D1 and go."}
    assert [(name, [p.shown(t) for t in ts]) for name, ts in p.phases] == [
        ("Phase 1: first", ["done", "ready", "ready", "waiting"]),
        ("Phase 2: second", ["waiting", "dropped", "doing", "doing"]),
    ], p.phases
    t11 = p.phases[0][1][0]
    assert t11.text == "a.py: build" and t11.done_when == "rg 'a|b' src finds nothing"
    assert p.waits["T1.4"] == ["D3-B", "D1"] and p.waits["T2.1"] == ["phase 1"]
    assert cells(r"| x \| y | z |") == ["x | y", "z"]
    assert [(d.id, d.blocks) for d in p.decisions] == [
        ("D1", ("T1.4",)),
        ("D2", ()),
        ("D3", ("T1.4",)),
    ], p.decisions
    assert p.problems == [
        "T2.1: a Sonnet task lists no files",
        "T2.3: needs 'T9.9', which is not in this file",
        "T2.3: no 'Done when' check",
        "T2.3: doing, but waits on T2.1, T9.9",
        "T2.3 and T2.4 are both doing and share a.py",
    ], p.problems
    screen = render(SAMPLE, False, 80)
    assert " 1/4 " in screen and "Ready now: T1.2, T1.3" in screen, screen
    try:
        parse(SAMPLE.replace("| todo | jb |", "| finished | jb |"))
    except SystemExit as e:
        assert "finished" in str(e.code)
    else:
        raise AssertionError("unknown status was accepted")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().with_name("roadmap.md"),
    )
    ap.add_argument("--watch", nargs="?", const=2.0, type=float, metavar="SECONDS")
    ap.add_argument(
        "--check", action="store_true", help="print problems; exit 1 if any"
    )
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
    if args.check:
        problems = parse(args.path.read_text(encoding="utf-8")).problems
        for x in problems:
            print(f"{args.path}: {x}", file=sys.stderr)
        sys.exit(1 if problems else 0)
    if args.selftest:
        return
    colour = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    try:
        while True:
            screen = render(
                args.path.read_text(encoding="utf-8"),
                colour,
                shutil.get_terminal_size().columns,
            )
            if args.watch is None:
                return print(screen)
            print("\033[2J\033[H" + screen, flush=True)
            time.sleep(args.watch)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
