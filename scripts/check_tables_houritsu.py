"""Cross-check a diff's table_changes against houritsu's git history (#55).

Usage:
    uv run python scripts/check_tables_houritsu.py [diff_id | path.json ...] [--no-fetch]

houritsu (https://github.com/Kohei-Wada/houritsu) keeps every law as one
Markdown file, one commit per amending law dated at its enforcement (00:00
JST), with the e-Gov law_revision_id in the frontmatter. A table change that
lex-diff reports for the day before -> the day of an amendment must therefore
be the change between the same two versions in houritsu. This is a gate for a
human publishing decision (#56), so the one failure that matters is a false
exit 0: anything that cannot be compared is not OK.

Spec: docs/issue-55/spec.md. Exit codes: 0 every diff OK or ACCEPTED,
1 any MISMATCH / UNVERIFIED / NO_COUNTERPART, 2 no input, bad arguments,
a clone/fetch failure, branched history, or HTML this script cannot read.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIFF_DIR = ROOT / "data" / "diffs"
SHIPPED_DIR = ROOT / "frontend" / "public" / "data"
HOURITSU_DIR = ROOT / "data" / "houritsu"
HOURITSU_URL = "https://github.com/Kohei-Wada/houritsu.git"
HOURITSU_REF = "origin/main"
ACCEPTED_PATH = ROOT / "scripts" / "table_check_accepted.json"

# houritsu dates a commit at 00:00 JST of the enforcement day (15:00Z the day
# before), so the day must be read in JST; in UTC every commit is a day early.
JST = timezone(timedelta(hours=9))

DIFF_ID_RE = re.compile(r"^[0-9A-Z]+_\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}$")
TD_RE = re.compile(r"^<td(\s[^>]*)?>(.*)</td>$")
ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
TAG_RE = re.compile(r"<[^>]+>")
TABLE_TAG_RE = re.compile(r"</?\s*(table|thead|tbody|tr|td|th)\b", re.I)
REVISION_RE = re.compile(r'^revision_id:\s*"?([^"\s]+)"?\s*$', re.M)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# lex-diff pools every Appdx* (別表, 別記様式, 付録 …) of the main text and of
# each 附則, so the houritsu side watches the same: any heading of these, at
# any depth (a 附則's 別表 is ###).
APPDX_HEADING_RE = re.compile(r"^(別表|別記|様式|付録|別図|別紙)")

OK, ACCEPTED, MISMATCH, UNVERIFIED, NO_COUNTERPART = (
    "OK", "ACCEPTED", "MISMATCH", "UNVERIFIED", "NO_COUNTERPART")
PASSING = {OK, ACCEPTED}
EXAMPLES = 5
DISPLAY_WIDTH = 160


class Unreadable(Exception):
    """Input this script cannot judge at all: exit 2, never a verdict."""


# --- cell text -------------------------------------------------------------

def normalize_cell(text: str) -> str:
    """houritsu's <td> body in diff.table_cells' unit.

    Tags go but their text stays, so <ruby>牽<rt>けん</rt></ruby> becomes 牽けん
    — the same as e-Gov's Ruby/Rt through lawtext.extract_text. <br> joins
    the lines of a cell; whitespace is dropped on both sides anyway.
    """
    return "".join(html.unescape(TAG_RE.sub("", text)).split())


def _attrs(raw: str | None) -> str:
    """The <td> attributes, sorted. Only key="value" is understood; anything
    else would drop out of the comparison and hide a rowspan change."""
    raw = raw or ""
    if ATTR_RE.sub("", raw).strip():
        raise Unreadable(f"<td> attributes this script cannot read: {raw.strip()[:60]!r}")
    return " ".join(f'{k}="{v}"' for k, v in sorted(ATTR_RE.findall(raw)))


# --- houritsu side -----------------------------------------------------------

@dataclass
class HouritsuTables:
    revision_id: str | None
    cells: Counter = field(default_factory=Counter)
    rows: Counter = field(default_factory=Counter)
    attr_cells: Counter = field(default_factory=Counter)  # (attrs, text)
    appdx_outside: Counter = field(default_factory=Counter)


def parse_houritsu(md: str) -> HouritsuTables:
    """Every table cell and row of one houritsu file, plus the lines of a
    別表 section that sit outside any <table> (titles, notes, Item lists).

    houritsu writes one tag per line inside a table; anything else there is
    a shape this script was not written for, so it refuses (Unreadable)
    instead of silently dropping it.
    """
    m = REVISION_RE.search(md.split("\n---", 1)[0]) if md.startswith("---") else None
    out = HouritsuTables(revision_id=m.group(1) if m else None)
    in_table = False
    appdx_depth: int | None = None  # heading depth of the open appendix section
    row: list[str] | None = None
    for lineno, raw in enumerate(md.splitlines(), 1):
        line = raw.strip()
        heading = HEADING_RE.match(line)
        if not in_table and heading:
            depth = len(heading.group(1))
            # A section ends at the next heading of its depth or shallower,
            # as Markdown nests: a 附則's ### 別表 is closed by the ### that
            # follows it, so lines outside it cannot cancel lines inside.
            if appdx_depth is not None and depth <= appdx_depth:
                appdx_depth = None
            if appdx_depth is None and APPDX_HEADING_RE.match(heading.group(2)):
                appdx_depth = depth
        in_appdx = appdx_depth is not None
        if line == "<table>":
            if in_table:
                raise Unreadable(f"line {lineno}: nested <table>")
            in_table = True
            continue
        if not in_table:
            # A table opened any other way (attributes, several tags on one
            # line, upper case) would be read as plain text and vanish from
            # both ends, so an unseen change would compare equal.
            if TABLE_TAG_RE.search(line):
                raise Unreadable(f"line {lineno}: table markup outside a bare <table>: {line[:60]!r}")
            if in_appdx and line:
                out.appdx_outside[line] += 1
            continue
        if line == "</table>":
            if row is not None:
                raise Unreadable(f"line {lineno}: </table> inside an open <tr>")
            in_table = False
        elif line == "<tr>":
            if row is not None:
                raise Unreadable(f"line {lineno}: nested <tr>")
            row = []
        elif line == "</tr>":
            if row is None:
                raise Unreadable(f"line {lineno}: </tr> without <tr>")
            out.rows[tuple(row)] += 1
            row = None
        elif (td := TD_RE.match(line)) and row is not None:
            if re.search(r"</?td\b", td.group(2), re.I):
                raise Unreadable(f"line {lineno}: several cells on one line")
            text = normalize_cell(td.group(2))
            row.append(text)
            out.cells[text] += 1
            out.attr_cells[(_attrs(td.group(1)), text)] += 1
        elif line:
            raise Unreadable(f"line {lineno}: unexpected line in a table: {line[:60]!r}")
    if in_table:
        raise Unreadable("file ends inside a <table>")
    return out


# --- lex-diff side -----------------------------------------------------------

@dataclass
class LexTables:
    cells_added: Counter
    cells_removed: Counter
    rows_added: Counter
    rows_removed: Counter
    outside: list[str]


def _row(body: str) -> tuple[str, ...] | None:
    """A diff.table_lines row line (｜a｜b｜) as normalized cells, else None."""
    if len(body) >= 2 and body.startswith("｜") and body.endswith("｜"):
        return tuple("".join(c.split()) for c in body[1:-1].split("｜"))
    return None


def lex_tables(doc: dict) -> LexTables:
    """table_changes summed over every location (a diff without the key —
    one where lex-diff saw no table change — compares as empty).

    Each entry's `diff` is a unified diff: its first two lines are the
    ---/+++ header, cut by position because a removed line may itself start
    with "--". Rows are counted as the reader sees them (raw -/+ lines, not a
    net multiset), so a row shown as removed and re-added is a mismatch.
    """
    lex = LexTables(Counter(), Counter(), Counter(), Counter(), [])
    for change in doc.get("table_changes", []):
        lex.cells_added.update(change["cells_added"])
        lex.cells_removed.update(change["cells_removed"])
        for line in change.get("diff", [])[2:]:
            if not line or line[0] not in "+-":
                continue  # context, @@ hunk headers
            row = _row(line[1:])
            if row is None:
                lex.outside.append(line)
            elif line[0] == "+":
                lex.rows_added[row] += 1
            else:
                lex.rows_removed[row] += 1
    return lex


# --- the verdict ---------------------------------------------------------------

def _delta(before: Counter, after: Counter) -> tuple[Counter, Counter]:
    return after - before, before - after


def _examples(c: Counter) -> str:
    items = [f"{k}" + (f"×{n}" if n > 1 else "") for k, n in list(c.items())[:EXAMPLES]]
    more = sum(c.values()) - sum(n for _, n in list(c.items())[:EXAMPLES])
    return ", ".join(items) + (f" …ほか{more}" if more > 0 else "")


def _compare(label: str, lex: Counter, hr: Counter) -> list[str]:
    out = []
    if missing := hr - lex:
        out.append(f"{label}: lex-diff に無い {sum(missing.values())} 件 [{_examples(missing)}]")
    if extra := lex - hr:
        out.append(f"{label}: houritsu に無い {sum(extra.values())} 件 [{_examples(extra)}]")
    return out


def attribute_only_changes(before: HouritsuTables, after: HouritsuTables) -> list[str]:
    """Texts whose cells changed attributes (rowspan, colspan) beyond what
    their text count explains: Σ_attrs |Δ(attrs, t)| > |Δ(t)|. lex-diff drops
    attributes (diff._without_attrs), so it cannot have shown such a change.
    """
    attrs_of: dict[str, set[str]] = {}
    for a, t in (*before.attr_cells, *after.attr_cells):
        attrs_of.setdefault(t, set()).add(a)
    found = []
    for t in sorted(attrs_of):
        by_attr = sum(abs(after.attr_cells[(a, t)] - before.attr_cells[(a, t)])
                      for a in attrs_of[t])
        if by_attr > abs(after.cells[t] - before.cells[t]):
            # The counts per attribute go into the finding (and so into an
            # acceptance hash): accepting rowspan 2→3 must not accept 2→4.
            counts = ", ".join(f"{a or '属性なし'} {before.attr_cells[(a, t)]}→{after.attr_cells[(a, t)]}"
                               for a in sorted(attrs_of[t]))
            found.append(f"{t} [{counts}]")
    return found


@dataclass
class Verdict:
    status: str
    details: list[str]
    accept_hash: str | None = None


def accept_hash(doc: dict, findings: list[str]) -> str:
    """Over what the human read: the table_changes and every UNVERIFIED
    finding. A new finding on the houritsu side changes it, so an old
    acceptance does not carry over."""
    payload = json.dumps({"table_changes": doc.get("table_changes", []), "findings": findings},
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def revision_id(rev: str | dict | None) -> str | None:
    """A diff's revision_before/after: a bare id in older shipped files, a
    dict carrying law_revision_id in what diff.py writes now."""
    return rev.get("law_revision_id") if isinstance(rev, dict) else rev


def judge(doc: dict, before_md: str, after_md: str, accepted: dict) -> Verdict:
    before, after = parse_houritsu(before_md), parse_houritsu(after_md)
    for side, tables, want in (("前", before, revision_id(doc.get("revision_before"))),
                               ("後", after, revision_id(doc.get("revision_after")))):
        # Two missing ids are not a match: neither version was established.
        if want is None or tables.revision_id is None or tables.revision_id != want:
            return Verdict(NO_COUNTERPART, [f"版の ID が合わない（{side}）: houritsu "
                                            f"{tables.revision_id} / lex-diff {want}"])
    lex = lex_tables(doc)
    hr_cells_added, hr_cells_removed = _delta(before.cells, after.cells)
    hr_rows_added, hr_rows_removed = _delta(before.rows, after.rows)
    mismatch = (_compare("増えたセル", lex.cells_added, hr_cells_added)
                + _compare("消えたセル", lex.cells_removed, hr_cells_removed)
                + _compare("増えた行", lex.rows_added, hr_rows_added)
                + _compare("消えた行", lex.rows_removed, hr_rows_removed))
    if mismatch:
        return Verdict(MISMATCH, mismatch)

    # Findings are kept whole, counts included: they are what an acceptance
    # hash is taken over, so a truncated one would let a different change
    # with the same first characters inherit the acceptance. main() shortens
    # them for display only.
    findings = [f"lex-diff の表の外の変更: {line}" for line in lex.outside]
    out_added, out_removed = _delta(before.appdx_outside, after.appdx_outside)
    findings += [f"houritsu の別表の表の外の変更: +{line} ×{n}" for line, n in sorted(out_added.items())]
    findings += [f"houritsu の別表の表の外の変更: -{line} ×{n}" for line, n in sorted(out_removed.items())]
    findings += [f"属性だけの変更: {t}" for t in attribute_only_changes(before, after)]
    if not findings:
        return Verdict(OK, [])
    digest = accept_hash(doc, findings)
    record = accepted.get(diff_id_of(doc), {})
    if not isinstance(record, dict):
        raise Unreadable(f"{ACCEPTED_PATH.name}: {diff_id_of(doc)} is not an object")
    if record.get("hash") == digest:
        return Verdict(ACCEPTED, [f"受け入れ済み: {record.get('reason', '')}"], digest)
    return Verdict(UNVERIFIED, findings, digest)


def diff_id_of(doc: dict) -> str:
    return f"{doc['law_id']}_{doc['date_before']}_{doc['date_after']}"


# --- houritsu repository ---------------------------------------------------------

class Houritsu:
    def __init__(self, repo: Path, ref: str = HOURITSU_REF):
        self.repo = repo
        self.ref = ref
        self._paths: dict[str, list[str]] | None = None

    def git(self, *args: str) -> str:
        r = subprocess.run(["git", "-C", str(self.repo), *args],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise Unreadable(f"git {' '.join(args[:3])} failed: {r.stderr.strip()[:200]}")
        return r.stdout

    def prepare(self, fetch: bool) -> None:
        if not (self.repo / ".git").exists():
            self.repo.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "--filter=blob:none", "--no-checkout",
                                HOURITSU_URL, str(self.repo)], capture_output=True, text=True)
            if r.returncode != 0:
                raise Unreadable(f"clone failed: {r.stderr.strip()[:200]}")
        elif fetch:
            self.git("fetch", "--quiet", "origin")
        # A merge would make "the parent of the first commit of the day" ambiguous.
        if self.git("rev-list", "--merges", "-n", "1", self.ref).strip():
            raise Unreadable("houritsu history has a merge commit; the range is ambiguous")

    def paths_of(self, law_id: str) -> list[str]:
        if self._paths is None:
            names = self.git("ls-tree", "-r", "--name-only", self.ref, "--", "laws")
            self._paths = {}
            for n in names.splitlines():
                if n.endswith(".md"):
                    self._paths.setdefault(Path(n).stem, []).append(n)
        return self._paths.get(law_id, [])

    def range_for(self, law_id: str, day: str) -> tuple[str, str] | str:
        """(before, after) file text for every commit on `day` (JST), or why
        there is none."""
        paths = self.paths_of(law_id)
        if not paths:
            return f"houritsu に {law_id} のファイルが無い"
        if len(paths) > 1:
            # Picking one would be a guess about which file is the law.
            return f"houritsu に {law_id} のファイルが {len(paths)} つある: {', '.join(paths)}"
        path = paths[0]
        log = self.git("log", "--reverse", "--format=%H %at", self.ref, "--", path)
        same_day = [sha for sha, ts in (l.split() for l in log.splitlines())
                    if datetime.fromtimestamp(int(ts), JST).date().isoformat() == day]
        if not same_day:
            return f"houritsu に {day} のコミットが無い"
        # "No earlier version" only when there is none: no parent commit, or
        # the file is not in it. Any other failure of git show (a blob the
        # partial clone cannot fetch offline) is not a verdict.
        parent = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--verify", "-q",
                                 f"{same_day[0]}^"], capture_output=True, text=True)
        if parent.returncode != 0:
            return f"houritsu の {day} の前の版が無い（親コミットなし）"
        if not self.git("ls-tree", "--name-only", parent.stdout.strip(), "--", path).strip():
            return f"houritsu の {day} の前の版が無い（親にファイルなし）"
        return (self.git("show", f"{parent.stdout.strip()}:{path}"),
                self.git("show", f"{same_day[-1]}:{path}"))


# --- inputs ------------------------------------------------------------------------

def load_accepted(path: Path = ACCEPTED_PATH) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def resolve_arg(arg: str) -> Path:
    p = Path(arg)
    if p.suffix == ".json":
        if not p.exists():
            raise Unreadable(f"{arg}: no such file")
        return p
    if not DIFF_ID_RE.match(arg):
        raise Unreadable(f"{arg}: not a diff id or a .json path")
    for d in (DIFF_DIR, SHIPPED_DIR):
        if (d / f"{arg}.json").exists():
            return d / f"{arg}.json"
    raise Unreadable(f"{arg}: not in {DIFF_DIR} or {SHIPPED_DIR}")


def default_inputs(diff_dir: Path = DIFF_DIR, shipped_dir: Path = SHIPPED_DIR
                   ) -> tuple[list[Path], int]:
    """Every diff, data/diffs first on a shared id, without the pending ones
    (no houritsu commit can exist for them yet; they are counted, not failed)."""
    by_id: dict[str, Path] = {}
    for d in (shipped_dir, diff_dir):  # later wins: data/diffs over the shipped copy
        for p in sorted(d.glob("*.json")) if d.exists() else []:
            if DIFF_ID_RE.match(p.stem):
                by_id[p.stem] = p
    paths, pending = [], 0
    for _, p in sorted(by_id.items()):
        if "pending" in json.loads(p.read_text()):
            pending += 1
        else:
            paths.append(p)
    return paths, pending


def check(paths: list[Path], houritsu: Houritsu, accepted: dict) -> list[tuple[str, Verdict]]:
    results = []
    for p in paths:
        doc = json.loads(p.read_text())
        did = diff_id_of(doc)
        if "pending" in doc:
            results.append((did, Verdict(NO_COUNTERPART, ["未施行の差分（pending）"])))
            continue
        found = houritsu.range_for(doc["law_id"], doc["date_after"])
        if isinstance(found, str):
            results.append((did, Verdict(NO_COUNTERPART, [found])))
            continue
        results.append((did, judge(doc, *found, accepted)))
    return results


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if flags - {"--no-fetch"}:
        print(__doc__)
        return 2
    try:
        if args:
            paths, pending = [resolve_arg(a) for a in args], 0
        else:
            paths, pending = default_inputs()
        if pending:
            print(f"SKIP 未施行の差分 {pending} 件（houritsu にまだ版が無い）")
        if not paths:
            print("Error: 比べる差分が 0 件")
            return 2
        houritsu = Houritsu(HOURITSU_DIR)
        houritsu.prepare(fetch="--no-fetch" not in flags)
        results = check(paths, houritsu, load_accepted())
    except Unreadable as e:
        print(f"Error: {e}")
        return 2
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
        # A malformed input or record is not a verdict; exit 1 would read as one.
        print(f"Error: 入力を読めない: {type(e).__name__}: {e}")
        return 2
    for did, v in results:
        print(f"{v.status:<15} {did}")
        for d in v.details:
            # An UNVERIFIED finding is printed whole: its acceptance hash is
            # taken over the whole text, so a human must be able to read it.
            short = v.status != UNVERIFIED and len(d) > DISPLAY_WIDTH
            print(f"    {d[:DISPLAY_WIDTH] + '…' if short else d}")
        if v.status == UNVERIFIED:
            print(f"    受け入れるなら {ACCEPTED_PATH.name} に hash {v.accept_hash} と理由を記録")
    counts = Counter(v.status for _, v in results)
    print("計: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())))
    return 0 if all(v.status in PASSING for _, v in results) else 1


if __name__ == "__main__":
    sys.exit(main())
