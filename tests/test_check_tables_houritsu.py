"""The houritsu cross-check must go red on each defect it exists to catch (#55).

It gates a human publishing decision, so a false OK is the failure that
matters; every test below is a way to get one. No network: the fixtures are
道路交通法 2026-04-01 (diff JSON with table_changes, and houritsu's two ends
cut down to its tables and 別表 sections), and the git tests build a tiny
repository. Spec: docs/issue-55/spec.md.
"""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import check_tables_houritsu as c

FIX = Path(__file__).parent / "fixtures" / "houritsu"
DIFF_ID = "335AC0000000105_2026-03-31_2026-04-01"
BEFORE = (FIX / "335AC0000000105_before.md").read_text()
AFTER = (FIX / "335AC0000000105_after.md").read_text()
DOC = json.loads((FIX / f"{DIFF_ID}.json").read_text())


def _doc():
    return copy.deepcopy(DOC)


def _appdx(doc):
    return next(t for t in doc["table_changes"] if t["location"] == "appdx")


# --- normalization ------------------------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ("重被<ruby>牽<rt>けん</rt></ruby>引車", "重被牽けん引車"),  # e-Gov Rt text is kept too
    ("A&amp;B", "A&B"),
    ("一<br>二", "一二"),
    ("　第一条 \t 二", "第一条二"),
])
def test_cell_normalization_matches_table_cells(raw, want):
    assert c.normalize_cell(raw) == want


def test_unclosed_td_is_unreadable_not_dropped():
    md = "---\nrevision_id: \"x\"\n---\n<table>\n<tr>\n<td>一\n</tr>\n</table>\n"
    with pytest.raises(c.Unreadable):
        c.parse_houritsu(md)


# --- the verdict on the real fixture -------------------------------------------

def test_the_real_pair_is_ok():
    v = c.judge(_doc(), BEFORE, AFTER, {})
    assert (v.status, v.details) == (c.OK, [])


def test_dropping_one_of_two_equal_removed_cells_is_a_mismatch():
    doc = _doc()
    removed = _appdx(doc)["cells_removed"]
    assert removed.count("小型特殊自動車等") == 2  # a multiset, not a set
    removed.remove("小型特殊自動車等")
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.MISMATCH


def test_an_invented_cell_is_a_mismatch():
    doc = _doc()
    _appdx(doc)["cells_added"].append("架空のセル")
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.MISMATCH


def test_swapping_cells_between_rows_is_a_mismatch():
    # The cells are the same multiset; only the rows tell the swap apart.
    doc = _doc()
    diff = _appdx(doc)["diff"]
    rows = [i for i, l in enumerate(diff) if l.startswith("+｜") and l.count("｜") == 3]
    i, j = rows[0], rows[1]
    a, b = diff[i][2:-1].split("｜"), diff[j][2:-1].split("｜")
    assert a[1] != b[1]
    diff[i] = f"+｜{a[0]}｜{b[1]}｜"
    diff[j] = f"+｜{b[0]}｜{a[1]}｜"
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.MISMATCH


def test_a_diff_without_table_changes_is_compared_not_skipped():
    doc = _doc()
    doc.pop("table_changes")
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.MISMATCH


def test_a_non_row_change_is_unverified():
    doc = _doc()
    _appdx(doc)["diff"].append("+備考　新しい備考")
    v = c.judge(doc, BEFORE, AFTER, {})
    assert v.status == c.UNVERIFIED


def test_a_removed_line_starting_with_dashes_is_not_taken_for_the_header():
    doc = _doc()
    _appdx(doc)["diff"].append("--二重線で始まる削除行")
    assert c.judge(doc, BEFORE, AFTER, {}).status in (c.MISMATCH, c.UNVERIFIED)


def test_an_attribute_only_change_is_unverified():
    target = '<td rowspan="2">第六十三条の二の二第一項</td>'
    assert target in AFTER
    after = AFTER.replace(target, '<td rowspan="3">第六十三条の二の二第一項</td>', 1)
    v = c.judge(_doc(), BEFORE, after, {})
    assert v.status == c.UNVERIFIED
    assert any("属性" in d for d in v.details)


def test_a_change_outside_the_table_in_a_beppyo_section_is_unverified():
    lines = AFTER.splitlines()
    at = next(i for i, l in enumerate(lines) if l.startswith("## 別表"))
    lines.insert(at + 1, "備考　この表の新しい注記")
    v = c.judge(_doc(), BEFORE, "\n".join(lines) + "\n", {})
    assert v.status == c.UNVERIFIED


def test_acceptance_needs_the_same_hash():
    doc = _doc()
    _appdx(doc)["diff"].append("+備考　新しい備考")
    v = c.judge(doc, BEFORE, AFTER, {})
    ok = c.judge(doc, BEFORE, AFTER, {DIFF_ID: {"hash": v.accept_hash, "reason": "読んだ"}})
    assert ok.status == c.ACCEPTED
    stale = c.judge(doc, BEFORE, AFTER, {DIFF_ID: {"hash": "0" * 64, "reason": "古い"}})
    assert stale.status == c.UNVERIFIED


def test_a_new_houritsu_finding_voids_an_acceptance():
    doc = _doc()
    _appdx(doc)["diff"].append("+備考　新しい備考")
    v = c.judge(doc, BEFORE, AFTER, {})
    after = AFTER.replace('<td rowspan="2">第六十三条の二の二第一項</td>',
                          '<td rowspan="3">第六十三条の二の二第一項</td>', 1)
    again = c.judge(doc, BEFORE, after, {DIFF_ID: {"hash": v.accept_hash, "reason": "読んだ"}})
    assert again.status == c.UNVERIFIED


@pytest.mark.parametrize("key", ["revision_before", "revision_after"])
def test_a_revision_id_mismatch_has_no_counterpart(key):
    doc = _doc()
    doc[key] = "335AC0000000105_20990101_000AC0000000000"
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.NO_COUNTERPART


def test_revision_ids_are_read_in_both_shapes():
    doc = _doc()
    doc["revision_after"] = {"law_revision_id": c.revision_id(DOC["revision_after"])}
    doc["revision_before"] = c.revision_id(DOC["revision_before"])
    assert c.judge(doc, BEFORE, AFTER, {}).status == c.OK


# --- houritsu history: the day is JST, the range is every commit of the day ---

def _git(repo, *args, date=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _commit(repo, rel, text, date):
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", "施行", date=date)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "houritsu"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    rel = "laws/act/335/335AC0000000105.md"
    _commit(r, rel, "v0\n", "2026-03-30T15:00:00Z")          # 03-31 JST
    _commit(r, rel, "v1\n", "2026-03-31T15:00:00Z")          # 04-01 JST, first law
    _commit(r, rel, "v2\n", "2026-03-31T15:00:00Z")          # 04-01 JST, second law
    _commit(r, rel, "v3\n", "2026-04-01T15:00:00Z")          # 04-02 JST
    return c.Houritsu(r, ref="main")


def test_the_range_is_every_commit_of_the_jst_day(repo):
    assert repo.range_for("335AC0000000105", "2026-04-01") == ("v0\n", "v2\n")


def test_a_day_without_a_commit_has_no_counterpart(repo):
    assert isinstance(repo.range_for("335AC0000000105", "2026-03-31"), str)  # v0 has no parent
    assert isinstance(repo.range_for("335AC0000000105", "2026-04-03"), str)
    assert isinstance(repo.range_for("999AC0000000999", "2026-04-01"), str)


# --- inputs ----------------------------------------------------------------------

def _write(d: Path, name: str, doc: dict):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False))


def test_default_inputs_prefer_data_diffs_and_count_pending(tmp_path):
    diffs, shipped = tmp_path / "diffs", tmp_path / "shipped"
    _write(shipped, DIFF_ID, {"from": "shipped"})
    _write(diffs, DIFF_ID, {"from": "diffs"})
    _write(shipped, "335AC0000000105_2027-03-31_2027-04-01", {"pending": {}})
    paths, pending = c.default_inputs(diffs, shipped)
    assert [json.loads(p.read_text())["from"] for p in paths] == ["diffs"]
    assert pending == 1


def test_no_input_is_exit_2(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "default_inputs", lambda: ([], 3))
    assert c.main([]) == 2


def test_a_pending_diff_given_explicitly_has_no_counterpart(tmp_path, repo):
    doc = _doc()
    doc["pending"] = {"generated_on": "2026-12-01"}
    _write(tmp_path, DIFF_ID, doc)
    [(_, v)] = c.check([tmp_path / f"{DIFF_ID}.json"], repo, {})
    assert v.status == c.NO_COUNTERPART


# --- Gate3 findings (codex) -------------------------------------------------------

@pytest.mark.parametrize("opening", ['<table class="x">', "<table><tr>", "<TR>", "<td>一</td>"])
def test_a_table_tag_this_parser_does_not_take_is_unreadable(opening):
    # Read as an ordinary line, such a table would vanish from both ends and
    # an unseen change would compare as OK.
    md = f"---\nrevision_id: \"x\"\n---\n{opening}\n<tr>\n<td>一</td>\n</tr>\n</table>\n"
    with pytest.raises(c.Unreadable):
        c.parse_houritsu(md)


@pytest.mark.parametrize("key", ["revision_before", "revision_after"])
def test_missing_revision_ids_on_both_sides_have_no_counterpart(key):
    doc = _doc()
    doc.pop(key)
    md = BEFORE if key == "revision_before" else AFTER
    stripped = "\n".join(l for l in md.splitlines() if not l.startswith("revision_id:")) + "\n"
    before, after = (stripped, AFTER) if key == "revision_before" else (BEFORE, stripped)
    assert c.judge(doc, before, after, {}).status == c.NO_COUNTERPART


def _accepted_after(change_after: str) -> str:
    """Accept the rowspan 2→3 change, then judge `change_after`."""
    target = '<td rowspan="2">第六十三条の二の二第一項</td>'
    v = c.judge(_doc(), BEFORE, AFTER.replace(target, target.replace('"2"', '"3"'), 1), {})
    assert v.status == c.UNVERIFIED
    record = {DIFF_ID: {"hash": v.accept_hash, "reason": "読んだ"}}
    return c.judge(_doc(), BEFORE, AFTER.replace(target, change_after, 1), record).status


def test_an_acceptance_does_not_carry_over_to_other_attribute_values():
    assert _accepted_after('<td rowspan="3">第六十三条の二の二第一項</td>') == c.ACCEPTED
    assert _accepted_after('<td rowspan="4">第六十三条の二の二第一項</td>') == c.UNVERIFIED


def test_an_acceptance_does_not_carry_over_to_a_longer_line_or_more_copies():
    long_line = "備考　" + "あ" * 80
    def judged(lines_added: list[str], record: dict) -> c.Verdict:
        lines = AFTER.splitlines()
        at = next(i for i, l in enumerate(lines) if l.startswith("## 別表"))
        lines[at + 1:at + 1] = lines_added
        return c.judge(_doc(), BEFORE, "\n".join(lines) + "\n", record)
    v = judged([long_line], {})
    record = {DIFF_ID: {"hash": v.accept_hash, "reason": "読んだ"}}
    assert judged([long_line], record).status == c.ACCEPTED
    assert judged([long_line + "い"], record).status == c.UNVERIFIED
    assert judged([long_line, long_line], record).status == c.UNVERIFIED


# --- Gate3 findings (intent alignment) ----------------------------------------------

class _FakeHouritsu:
    def __init__(self, *a, **k):
        pass

    def prepare(self, fetch):
        pass

    def range_for(self, law_id, day):
        return BEFORE, AFTER


def test_pending_diffs_in_the_default_input_do_not_change_the_exit_code(monkeypatch):
    monkeypatch.setattr(c, "default_inputs", lambda: ([FIX / f"{DIFF_ID}.json"], 25))
    monkeypatch.setattr(c, "Houritsu", _FakeHouritsu)
    monkeypatch.setattr(c, "load_accepted", lambda: {})
    assert c.main(["--no-fetch"]) == 0


def test_two_files_for_one_law_have_no_counterpart(tmp_path):
    r = tmp_path / "houritsu"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    # Both files have a version before the day and change on it, so only the
    # ambiguity itself can make this fail to find a range.
    _commit(r, "laws/act/335/335AC0000000105.md", "a0\n", "2026-03-30T15:00:00Z")
    _commit(r, "laws/old/335/335AC0000000105.md", "b0\n", "2026-03-30T15:00:00Z")
    _commit(r, "laws/act/335/335AC0000000105.md", "a1\n", "2026-03-31T15:00:00Z")
    _commit(r, "laws/old/335/335AC0000000105.md", "b1\n", "2026-03-31T15:00:00Z")
    found = c.Houritsu(r, ref="main").range_for("335AC0000000105", "2026-04-01")
    assert isinstance(found, str) and "2" in found


@pytest.mark.parametrize("td", ["<td rowspan=2>一</td>", "<td rowspan='2'>一</td>"])
def test_an_attribute_this_parser_cannot_read_is_unreadable(td):
    md = f"---\nrevision_id: \"x\"\n---\n<table>\n<tr>\n{td}\n</tr>\n</table>\n"
    with pytest.raises(c.Unreadable):
        c.parse_houritsu(md)


# --- Gate3 findings (Claude review) ----------------------------------------------

@pytest.mark.parametrize("heading", ["## 別記様式（第五条関係）", "### 別表第一（附則第二条関係）",
                                     "## 付録", "## 様式第一"])
def test_outside_changes_in_any_appendix_section_are_unverified(heading):
    def md(note):
        return f"---\nrevision_id: \"x\"\n---\n## 附　則\n{heading}\n{note}\n"
    doc = {"law_id": "x", "date_before": "a", "date_after": "b"}
    before, after = c.parse_houritsu(md("一　旧")), c.parse_houritsu(md("一　新"))
    assert before.appdx_outside != after.appdx_outside


def test_several_cells_on_one_line_are_unreadable():
    md = "---\nrevision_id: \"x\"\n---\n<table>\n<tr>\n<td>a</td><td>b</td>\n</tr>\n</table>\n"
    with pytest.raises(c.Unreadable):
        c.parse_houritsu(md)


def test_a_broken_input_file_is_exit_2(tmp_path):
    bad = tmp_path / "x.json"
    bad.write_text("{not json")
    assert c.main(["--no-fetch", str(bad)]) == 2


def test_a_missing_key_in_the_input_is_exit_2(tmp_path, monkeypatch):
    bad = tmp_path / "x.json"
    bad.write_text("{}")
    monkeypatch.setattr(c, "Houritsu", _FakeHouritsu)
    monkeypatch.setattr(c, "load_accepted", lambda: {})
    assert c.main(["--no-fetch", str(bad)]) == 2


# --- Gate3 final re-review (codex) --------------------------------------------------

def test_an_appendix_section_ends_at_the_next_heading_of_its_depth():
    md = ("---\nrevision_id: \"x\"\n---\n## 附　則\n### 別表第一\n別表の行\n"
          "### 附則第二条\n附則の本文\n")
    t = c.parse_houritsu(md)
    assert "別表の行" in t.appdx_outside
    assert "附則の本文" not in t.appdx_outside


def test_changes_inside_and_outside_an_appendix_do_not_cancel():
    def md(in_appdx, outside):
        return (f"---\nrevision_id: \"x\"\n---\n## 附　則\n### 別表第一\n{in_appdx}\n"
                f"### 附則第二条\n{outside}\n")
    before, after = c.parse_houritsu(md("A", "B")), c.parse_houritsu(md("B", "A"))
    assert before.appdx_outside != after.appdx_outside


def test_unverified_findings_are_printed_whole(monkeypatch, capsys):
    long_note = "備考　" + "あ" * 300 + "末尾の変更"
    lines = AFTER.splitlines()
    at = next(i for i, l in enumerate(lines) if l.startswith("## 別表"))
    lines.insert(at + 1, long_note)
    after = "\n".join(lines) + "\n"

    class Fake(_FakeHouritsu):
        def range_for(self, law_id, day):
            return BEFORE, after

    monkeypatch.setattr(c, "Houritsu", Fake)
    monkeypatch.setattr(c, "load_accepted", lambda: {})
    assert c.main(["--no-fetch", str(FIX / f"{DIFF_ID}.json")]) == 1
    assert "末尾の変更" in capsys.readouterr().out
