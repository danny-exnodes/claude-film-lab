#!/usr/bin/env python3
"""Consistency of the lab's failure DB, docs/knowledge/failures.jsonl (issue #241, spec V2 section 7.2 "Failure DB").

  python tools/knowledge.py check [--file F] [--readme R] [--no-readme]
        every line: the fixed keys with their types, ids `F-<NNN>` unique and ascending, `check` one of
        `eye-only` (with a reason in `check_note`), `none`, or one or more references to an automatic check that
        really exists in this repo, joined by " ; ". Also: the statistics table in docs/knowledge/README.md is the one
        `stats --markdown` prints. Exit 0 ok, 1 findings (one line each), 2 usage.
  python tools/knowledge.py stats [--file F] [--markdown | --json]
        covered / eye-only / none, and the `none` rows a machine could detect (`auto_detectable`): the candidates.
  python tools/knowledge.py stats --write-readme [--readme R]
        rewrite the table between the two marker lines of the README (nothing else in the file changes).

A check reference is checked against the working tree, never run:
  tests/test_x.py[::name]                      the file exists (and contains `name`)
  [python|python3|bash] tools/<file> [<subcommand>] [--flag ...] [<placeholder> ...]
        the file exists; a subcommand is one an `add_parser("<subcommand>"` of that file registers, or a quoted word
        of its source (for tools/blender/blender.py also of its CLI modules); every --flag is a string of that source.
        Words in <angle brackets> are placeholders and are skipped.
Standard library only; no GPU, no Blender, no network.
"""
import argparse
import collections
import json
import os
import re
import sys

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join("docs", "knowledge", "failures.jsonl")
README = os.path.join("docs", "knowledge", "README.md")
EYE, NONE = "eye-only", "none"
KEYS = ("id", "date", "symptom", "cause", "cause_verified", "fix", "auto_detectable", "check", "check_note", "source",
        "tags")
RE_ID = re.compile(r"^F-(\d{3,})$")
RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_TEST = re.compile(r"^(tests/[A-Za-z0-9_]+\.py)(?:::([A-Za-z0-9_.]+))?$")
RE_SUB = re.compile(r"^[a-z][a-z0-9-]*$")
RE_PARSER = re.compile(r"""add_parser\(\s*["']([a-z][a-z0-9-]*)["']""")
RUNNERS = ("python", "python3", "bash")
MARK_BEGIN, MARK_END = "<!-- knowledge:stats:begin -->", "<!-- knowledge:stats:end -->"
# tools whose subcommands live in more files than the one named (tools/blender/blender.py CLI_MODULES)
MODULE_DIRS = {"tools/blender/blender.py": "tools/blender"}


def _read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _tool_texts(root, rel):
    """The source of a tool and of the modules that add subcommands to it."""
    texts = [_read(root, rel)]
    mdir = MODULE_DIRS.get(rel)
    if mdir and os.path.isdir(os.path.join(root, mdir)):
        for name in sorted(os.listdir(os.path.join(root, mdir))):
            if name.endswith(".py") and f"{mdir}/{name}" != rel:
                texts.append(_read(root, f"{mdir}/{name}"))
    return [t for t in texts if t is not None]


def check_ref(ref, root=LAB):
    """One check reference -> None when it names something real, else why not."""
    ref = ref.strip()
    m = RE_TEST.match(ref)
    if m:
        text = _read(root, m.group(1))
        if text is None:
            return f"{m.group(1)} does not exist"
        if m.group(2) and m.group(2).split(".")[-1] not in text:
            return f"{m.group(1)} has no {m.group(2)}"
        return None
    words = ref.split()
    if words and words[0] in RUNNERS:
        words = words[1:]
    if not words or not words[0].startswith("tools/"):
        return "not `eye-only`, `none`, tests/<file>.py or a tools/<file> command"
    rel, rest = words[0], [w for w in words[1:] if not (w.startswith("<") or w.endswith(">"))]
    texts = _tool_texts(root, rel)
    if not texts:
        return f"{rel} does not exist"
    subs = set()
    for t in texts:
        subs.update(RE_PARSER.findall(t))
    for i, w in enumerate(rest):
        if w.startswith("--"):
            flag = w.split("=")[0]
            if not any(flag in t for t in texts):
                return f"{rel} has no flag {flag}"
        elif i > 0 and rest[i - 1].startswith("--"):
            continue                                    # a flag's value
        elif RE_SUB.match(w) and not any(x.startswith("--") for x in rest[:i]):
            # a subcommand (add_parser) or a word the tool compares against ("status", a workflow id): a quoted literal
            if not (w in subs or any(f'"{w}"' in t or f"'{w}'" in t for t in texts)):
                return f"{rel} has no subcommand {w!r}"
        else:
            return f"cannot read {w!r} (subcommands first, then --flags; placeholders in <angle brackets>)"
    return None


def group(row):
    """covered | eye-only | none."""
    c = row.get("check")
    return c if c in (EYE, NONE) else "covered"


def load(path):
    """-> (rows, errors). A line that is not a JSON object is an error and is left out."""
    rows, errs = [], []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            data = f.read()
    except OSError as e:
        return [], [f"{path}: {e}"]
    if "\r" in data:
        errs.append(f"{path}: CRLF line ends (the file is LF)")
    for n, line in enumerate(data.split("\n"), 1):
        if not line.strip():
            if n <= data.count("\n"):
                errs.append(f"line {n}: empty")
            continue
        try:
            o = json.loads(line)
        except ValueError as e:
            errs.append(f"line {n}: not JSON ({e})")
            continue
        if not isinstance(o, dict):
            errs.append(f"line {n}: not an object")
            continue
        o["_line"] = n
        rows.append(o)
    return rows, errs


def validate(rows, root=LAB):
    """Findings of the rows, one string each."""
    errs, seen, last = [], {}, 0
    for r in rows:
        w = f"line {r['_line']} {r.get('id', '?')}"
        keys = [k for k in r if k != "_line"]
        missing = [k for k in KEYS if k not in r]
        extra = [k for k in keys if k not in KEYS]
        if missing:
            errs.append(f"{w}: missing key(s) {', '.join(missing)}")
        if extra:
            errs.append(f"{w}: unknown key(s) {', '.join(extra)}")
        m = RE_ID.match(r.get("id") if isinstance(r.get("id"), str) else "")
        if not m:
            errs.append(f"{w}: id must be F-<NNN>")
        else:
            if r["id"] in seen:
                errs.append(f"{w}: id already used on line {seen[r['id']]}")
            seen[r["id"]] = r["_line"]
            if int(m.group(1)) <= last:
                errs.append(f"{w}: ids must ascend (new failures go at the end with the next number)")
            last = max(last, int(m.group(1)))
        if r.get("date") is not None and not (isinstance(r.get("date"), str) and RE_DATE.match(r["date"])):
            errs.append(f"{w}: date must be YYYY-MM-DD or null")
        for k in ("symptom", "cause", "fix", "source"):
            if k in r and not (isinstance(r[k], str) and r[k].strip()):
                errs.append(f"{w}: {k} must be a non-empty string")
        for k in ("cause_verified", "auto_detectable"):
            if k in r and not isinstance(r[k], bool):
                errs.append(f"{w}: {k} must be true or false")
        if "tags" in r and not (isinstance(r["tags"], list) and r["tags"] and all(isinstance(t, str) and t for t in r["tags"])):
            errs.append(f"{w}: tags must be a non-empty list of strings")
        note = r.get("check_note")
        if "check_note" in r and not (note is None or (isinstance(note, str) and note.strip())):
            errs.append(f"{w}: check_note must be a non-empty string or null")
        c = r.get("check")
        if "check" not in r:
            continue
        if not (isinstance(c, str) and c.strip()):
            errs.append(f"{w}: check must be `{EYE}`, `{NONE}` or a check reference (null is not allowed: write `{NONE}`)")
            continue
        if c == EYE:
            if not note:
                errs.append(f"{w}: `{EYE}` needs the reason in check_note")
            if r.get("auto_detectable") is True:
                errs.append(f"{w}: `{EYE}` with auto_detectable true (a machine can see it: write `{NONE}` until a check exists)")
        elif c != NONE:
            for ref in c.split(" ; "):
                why = check_ref(ref, root)
                if why:
                    errs.append(f"{w}: check `{ref.strip()}`: {why}")
    return errs


def stats(rows):
    g = collections.Counter(group(r) for r in rows)
    cand = [r["id"] for r in rows if group(r) == NONE and r.get("auto_detectable") is True]
    tools = collections.Counter()
    for r in rows:
        if group(r) == "covered":
            for ref in r["check"].split(" ; "):
                words = [w for w in ref.split() if w not in RUNNERS]
                name = words[0] if words else ref
                if len(words) > 1 and RE_SUB.match(words[1]):
                    name += " " + words[1]
                elif len(words) > 1 and words[1].startswith("--"):
                    name += " " + words[1]
                tools[name] += 1
    return {"total": len(rows), "covered": g["covered"], EYE: g[EYE], NONE: g[NONE],
            "none_auto_detectable": len(cand), "candidates": cand,
            "by_check": dict(sorted(tools.items(), key=lambda kv: (-kv[1], kv[0])))}


def markdown(st):
    def pct(n):
        return f"{100.0 * n / st['total']:.0f} %" if st["total"] else "–"
    lines = ["| Nhóm | `check` | Số lỗi | Tỉ lệ |", "|---|---|---|---|",
             f"| Đã có bước kiểm tự động | lệnh hoặc test có thật | {st['covered']} | {pct(st['covered'])} |",
             f"| Chỉ mắt | `{EYE}` + lý do | {st[EYE]} | {pct(st[EYE])} |",
             f"| Chưa có gì | `{NONE}` | {st[NONE]} | {pct(st[NONE])} |",
             f"| Tổng | | {st['total']} | |", "",
             f"Trong nhóm `{NONE}` có {st['none_auto_detectable']} lỗi `auto_detectable: true` (máy thấy được, chưa có "
             "bước kiểm: ứng viên issue); phần còn lại là bài học quy trình hoặc giới hạn của model.", "",
             "| Bước kiểm | Số lỗi trỏ tới |", "|---|---|"]
    lines += [f"| `{k}` | {v} |" for k, v in st["by_check"].items()]
    return "\n".join(lines)


def readme_block(text):
    """The text between the two markers (without them) or None."""
    a, b = text.find(MARK_BEGIN), text.find(MARK_END)
    if a < 0 or b < a:
        return None
    return text[a + len(MARK_BEGIN):b].strip("\n")


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="failure DB consistency (docs/knowledge/failures.jsonl)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("check", help="keys, ids, check references, README table")
    q.add_argument("--no-readme", action="store_true", help="do not compare the README's statistics table")
    s = sp.add_parser("stats", help="covered / eye-only / none")
    s.add_argument("--markdown", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--write-readme", action="store_true", help="rewrite the table between the README's markers")
    for p in (q, s):
        p.add_argument("--file", default=os.path.join(LAB, DB))
        p.add_argument("--readme", default=os.path.join(LAB, README))
        p.add_argument("--root", default=LAB, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    rows, errs = load(a.file)
    st = stats(rows)
    if a.cmd == "check":
        errs += validate(rows, a.root)
        if not a.no_readme:
            try:
                with open(a.readme, encoding="utf-8") as f:
                    block = readme_block(f.read())
            except OSError as e:
                block, _ = None, errs.append(f"{a.readme}: {e}")
            if block is None:
                errs.append(f"{a.readme}: no statistics table between {MARK_BEGIN} and {MARK_END}")
            elif block != markdown(st):
                errs.append(f"{a.readme}: the statistics table is stale (python tools/knowledge.py stats --write-readme)")
        for e in errs:
            print(f"ERROR {e}")
        print(f"knowledge: {st['total']} failures, {st['covered']} covered, {st[EYE]} eye-only, {st[NONE]} none "
              f"({st['none_auto_detectable']} auto-detectable), {len(errs)} error(s)")
        return 1 if errs else 0
    if a.write_readme:
        with open(a.readme, encoding="utf-8", newline="") as f:
            text = f.read()
        i, j = text.find(MARK_BEGIN), text.find(MARK_END)
        if i < 0 or j < i:
            print(f"ERROR {a.readme}: markers {MARK_BEGIN} / {MARK_END} not found", file=sys.stderr)
            return 1
        new = text[:i + len(MARK_BEGIN)] + "\n" + markdown(st) + "\n" + text[j:]
        if new != text:
            with open(a.readme, "w", encoding="utf-8", newline="") as f:
                f.write(new)
        print(f"knowledge: wrote the table into {a.readme}")
        return 0
    if a.json:
        print(json.dumps(st, ensure_ascii=False, indent=1))
    elif a.markdown:
        print(markdown(st))
    else:
        print(f"{st['total']} failures: {st['covered']} covered, {st[EYE]} eye-only, {st[NONE]} none "
              f"({st['none_auto_detectable']} auto-detectable: {', '.join(st['candidates'])})")
        for k, v in st["by_check"].items():
            print(f"  {v:3d}  {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
