"""Tables in the diff JSON (issue #54, the first half of #28).

diff.py used to collapse every 条文中の表 to "[表]" and never read 別表, so a
table-only amendment looked like no change. Now:

- an article's table is rendered row by row (｜cell｜cell｜) in its lines, so a
  changed cell shows up as a -/+ line of that article;
- `table_changes` lists, per place a table sits, the cells added and removed —
  each TableColumn's text with all whitespace removed, compared as a multiset.
  That is the unit #28's houritsu cross-check measured, so #55 can compare it
  directly against houritsu's +/- <td> lines.

A pair whose tables changed used to be withheld by default (exit 3) and
written only with `--include-tables`; since #28 it is written by default
(tests/test_diff_tables_default.py) and the flag is a no-op.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import diff

LAW_ID = "999AC0000000002"
BEFORE = "2026-03-31"
AFTER = "2026-04-01"
AMEND = "令和八年法律第二号"


def _text(tag, text):
    return {"tag": tag, "attr": {}, "children": [text]}


def _column(text):
    return {"tag": "TableColumn", "attr": {}, "children": [
        {"tag": "Sentence", "attr": {}, "children": [text]}]}


def _table(rows):
    return {"tag": "Table", "attr": {}, "children": [
        {"tag": "TableRow", "attr": {}, "children": [_column(c) for c in row]}
        for row in rows]}


def _table_struct(rows):
    return {"tag": "TableStruct", "attr": {}, "children": [_table(rows)]}


def _article(num, sentence, table_rows=None):
    para_children = [
        {"tag": "ParagraphSentence", "attr": {}, "children": [_text("Sentence", sentence)]}]
    if table_rows is not None:
        para_children.append(_table_struct(table_rows))
    return {"tag": "Article", "attr": {"Num": num}, "children": [
        _text("ArticleTitle", f"第{num}条"),
        {"tag": "Paragraph", "attr": {"Num": "1"}, "children": para_children}]}


def _appdx(title, rows, num="1"):
    attr = {"Num": num} if num else {}
    return {"tag": "AppdxTable", "attr": attr, "children": [
        _text("AppdxTableTitle", title),
        {"tag": "TableStruct", "attr": {}, "children": [_table(rows)]}]}


def _snapshot(articles, appdx, rev_id, title, date):
    body = [{"tag": "MainProvision", "attr": {}, "children": articles}, *appdx]
    return {
        "revision_info": {
            "law_title": "表テスト法",
            "law_revision_id": rev_id,
            "amendment_law_title": title,
            "amendment_enforcement_date": date,
        },
        "law_full_text": {"tag": "Law", "attr": {}, "children": [
            {"tag": "LawBody", "attr": {}, "children": body}]},
    }


REVISIONS = [
    {"law_revision_id": f"{LAW_ID}_20260401",
     "amendment_law_title": "表テスト法の一部を改正する法律",
     "amendment_enforcement_date": AFTER},
    {"law_revision_id": f"{LAW_ID}_20260331",
     "amendment_law_title": "前の改正法",
     "amendment_enforcement_date": "2025-04-01"},
]


def _pair(before_articles, before_appdx, after_articles, after_appdx):
    before = _snapshot(before_articles, before_appdx,
                       f"{LAW_ID}_20260331", "前の改正法", "2025-04-01")
    after = _snapshot(after_articles, after_appdx,
                      f"{LAW_ID}_20260401", "表テスト法の一部を改正する法律", AFTER)
    return before, after


# 第1条: one cell of its table changes (乙 -> 丙), its sentence does not.
# 別表第一: a row is added. 第2条: untouched, has a table, must not appear.
def _table_amendment():
    return _pair(
        [_article("1", "次の表のとおりとする。", [["区分", "金額"], ["甲", "千円"], ["乙", "二千円"]]),
         _article("2", "変わらない規定", [["同じ", "表"]])],
        [_appdx("別表第一（第一条関係）", [["一", "届出"]])],
        [_article("1", "次の表のとおりとする。", [["区分", "金額"], ["甲", "千円"], ["丙", "二千円"]]),
         _article("2", "変わらない規定", [["同じ", "表"]])],
        # Num dropped on purpose: e-Gov does that with no change in content.
        [_appdx("別表第一（第一条関係）", [["一", "届出"], ["二", "登　録"]], num=None)],
    )


def _doc(before, after):
    return diff.build_diff_document(LAW_ID, BEFORE, AFTER, before, after, REVISIONS)


def test_changed_cells_are_in_table_changes():
    doc = _doc(*_table_amendment())

    by_location = {t["location"]: t for t in doc["table_changes"]}
    assert set(by_location) == {"1", "appdx"}

    art = by_location["1"]
    assert (art["kind"], art["is_suppl"]) == ("article", False)
    assert art["cells_added"] == ["丙"]
    assert art["cells_removed"] == ["乙"]

    appdx = by_location["appdx"]
    assert appdx["kind"] == "appdx"
    assert appdx["title"] == "別表"
    assert "+｜二｜登　録｜" in appdx["diff"]
    # Whitespace is removed inside a cell, as in #28's cross-check.
    assert appdx["cells_added"] == ["二", "登録"]
    assert appdx["cells_removed"] == []


def test_table_rows_replace_the_marker_in_article_lines():
    doc = _doc(*_table_amendment())

    modified = {d["article_num"]: d for d in doc["diffs"]}
    # Only the article whose table changed; 第2条's identical table is no change.
    assert set(modified) == {"1"}
    entry = modified["1"]
    assert entry["type"] == "modified"
    assert "-｜乙｜二千円｜" in entry["diff"]
    assert "+｜丙｜二千円｜" in entry["diff"]
    for side in ("lines_before", "lines_after"):
        assert not any("[表]" in line for line in entry[side])
    # Table-only change: stats still count 本則 articles, nothing else.
    assert doc["stats"]["modified"] == 1


def test_no_table_change_adds_no_key():
    before, after = _pair(
        [_article("1", "旧規定", [["同じ", "表"]])], [_appdx("別表", [["一"]])],
        [_article("1", "新規定", [["同じ", "表"]])], [_appdx("別表", [["一"]], num=None)],
    )
    doc = _doc(before, after)
    assert "table_changes" not in doc
    assert [d["article_num"] for d in doc["diffs"]] == ["1"]


def test_split_cells_are_seen_as_changed():
    # Joining the text alone would read these as equal (see tables_changed).
    before, after = _pair(
        [_article("1", "規定", [["A", "BC"]])], [],
        [_article("1", "規定", [["AB", "C"]])], [],
    )
    (change,) = _doc(before, after)["table_changes"]
    assert sorted(change["cells_added"]) == ["AB", "C"]
    assert sorted(change["cells_removed"]) == ["A", "BC"]


def test_repeated_cells_are_counted_as_a_multiset():
    before, after = _pair(
        [_article("1", "規定", [["同"], ["同"]])], [],
        [_article("1", "規定", [["同"]])], [],
    )
    (change,) = _doc(before, after)["table_changes"]
    assert change["cells_added"] == []
    assert change["cells_removed"] == ["同"]


def test_appdx_in_suppl_is_namespaced_by_its_amending_law():
    def snap(rows, rev_id, title, date):
        s = _snapshot([_article("1", "規定")], [], rev_id, title, date)
        s["law_full_text"]["children"][0]["children"].append(
            {"tag": "SupplProvision", "attr": {"AmendLawNum": AMEND}, "children": [
                _text("SupplProvisionLabel", "附　則"),
                {"tag": "SupplProvisionAppdxTable", "attr": {}, "children": [
                    _text("SupplProvisionAppdxTableTitle", "附則別表"),
                    {"tag": "TableStruct", "attr": {}, "children": [_table(rows)]}]}]})
        return s

    before = snap([["旧"]], f"{LAW_ID}_20260331", "前の改正法", "2025-04-01")
    after = snap([["新"]], f"{LAW_ID}_20260401", "表テスト法の一部を改正する法律", AFTER)
    (change,) = _doc(before, after)["table_changes"]
    assert change["location"] == diff.suppl_key(AMEND, "appdx")
    assert (change["kind"], change["is_suppl"]) == ("appdx", True)
    assert (change["cells_added"], change["cells_removed"]) == (["新"], ["旧"])


def test_a_list_style_appdx_change_shows_in_its_diff():
    # 公益通報者保護法's 別表 is Items, not cells (2022-06-01: かかわる -> 関わる).
    def appdx(word):
        return {"tag": "AppdxTable", "attr": {}, "children": [
            _text("AppdxTableTitle", "別表"),
            {"tag": "Item", "attr": {"Num": "1"}, "children": [
                _text("ItemTitle", "一"),
                {"tag": "ItemSentence", "attr": {}, "children": [_text("Sentence", word)]}]}]}

    before, after = _pair([_article("1", "規定")], [appdx("保護にかかわる法律")],
                          [_article("1", "規定")], [appdx("保護に関わる法律")])
    (change,) = _doc(before, after)["table_changes"]
    assert (change["cells_added"], change["cells_removed"]) == ([], [])
    assert "-一　保護にかかわる法律" in change["diff"]
    assert "+一　保護に関わる法律" in change["diff"]


def test_table_change_diff_has_the_changed_row():
    doc = _doc(*_table_amendment())
    by_location = {t["location"]: t for t in doc["table_changes"]}
    assert "-｜乙｜二千円｜" in by_location["1"]["diff"]
    assert "+｜二｜登　録｜" in by_location["appdx"]["diff"]


def test_format_paragraph_keeps_the_marker_by_default():
    # articles.py renders today's text with format_paragraph and fails its
    # version gate closed on the marker; that contract is not changed here.
    para = _article("1", "規定", [["甲"]])["children"][1]
    assert diff.format_paragraph(para) == "規定\n[表]"


# --- main(): the old flag is still accepted (default: see test_diff_tables_default) ---

def _run_main(monkeypatch, tmp_path, before, after, *flags):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / f"{LAW_ID}_{BEFORE}.json").write_text(json.dumps(before, ensure_ascii=False))
    (raw_dir / f"{LAW_ID}_{AFTER}.json").write_text(json.dumps(after, ensure_ascii=False))
    (raw_dir / f"{LAW_ID}_revisions.json").write_text(
        json.dumps({"revisions": REVISIONS}, ensure_ascii=False))
    monkeypatch.setattr(diff, "DATA_DIR", tmp_path)
    monkeypatch.setattr(diff, "RAW_DIR", raw_dir)
    monkeypatch.setattr(diff, "DIFF_DIR", tmp_path / "diffs")
    monkeypatch.setattr(diff, "SHIPPED_DIR", tmp_path / "shipped")
    monkeypatch.setattr(sys, "argv", ["diff.py", LAW_ID, BEFORE, AFTER, *flags])
    diff.main()
    return tmp_path / "diffs" / f"{LAW_ID}_{BEFORE}_{AFTER}.json"


def test_main_writes_table_changes_with_the_flag(monkeypatch, tmp_path):
    out = _run_main(monkeypatch, tmp_path, *_table_amendment(), "--include-tables")
    doc = json.loads(out.read_text())
    assert {t["location"] for t in doc["table_changes"]} == {"1", "appdx"}


def test_main_writes_an_appdx_only_change_with_the_flag(monkeypatch, tmp_path):
    # No article changed, so diffs is empty — that must not read as "no change".
    before, after = _pair(
        [_article("1", "規定")], [_appdx("別表", [["一"]])],
        [_article("1", "規定")], [_appdx("別表", [["一"], ["二"]])],
    )
    out = _run_main(monkeypatch, tmp_path, before, after, "--include-tables")
    doc = json.loads(out.read_text())
    assert doc["diffs"] == []
    (change,) = doc["table_changes"]
    assert (change["location"], change["cells_added"]) == ("appdx", ["二"])


# --- review round 1 (codex / intent review) ---

def test_text_beside_a_ruby_is_kept_in_the_diff():
    # Remarks Sentence with mixed content: recursing into elements alone
    # dropped 「旧文」 and the change showed nowhere.
    def appdx(word):
        return {"tag": "AppdxTable", "attr": {}, "children": [
            _text("AppdxTableTitle", "別表"),
            {"tag": "TableStruct", "attr": {}, "children": [
                _table([["一"]]),
                {"tag": "Remarks", "attr": {}, "children": [
                    _text("RemarksLabel", "備考"),
                    {"tag": "Sentence", "attr": {}, "children": [
                        word, {"tag": "Ruby", "attr": {}, "children": ["牽", _text("Rt", "けん")]},
                        "引"]}]}]}]}

    before, after = _pair([_article("1", "規定")], [appdx("旧文")],
                          [_article("1", "規定")], [appdx("新文")])
    (change,) = _doc(before, after)["table_changes"]
    assert "-旧文牽けん引" in change["diff"]
    assert "+新文牽けん引" in change["diff"]


def test_a_renumbered_appdx_moves_no_cell():
    # A new 別表第二 is inserted; the old 第二 becomes 第三 unchanged. Pairing
    # by title reported every cell of both; only the new table's cells moved.
    x, y, z = [["甲", "一"], ["乙", "二"]], [["丙", "三"], ["丁", "四"]], [["戊", "五"]]
    before, after = _pair(
        [_article("1", "規定")], [_appdx("別表第一", x), _appdx("別表第二", y)],
        [_article("1", "規定")], [_appdx("別表第一", x), _appdx("別表第二", z), _appdx("別表第三", y)],
    )
    (change,) = _doc(before, after)["table_changes"]
    assert change["location"] == "appdx"
    assert (change["cells_added"], change["cells_removed"]) == (["戊", "五"], [])
    assert "+別表第三" in change["diff"]


def test_two_appdx_that_swap_places_are_a_change():
    x, y = [["甲"]], [["乙"]]
    before, after = _pair([_article("1", "規定")], [_appdx("別表第一", x), _appdx("別表第二", y)],
                          [_article("1", "規定")], [_appdx("別表第一", y), _appdx("別表第二", x)])
    tb, ta = before["law_full_text"], after["law_full_text"]
    (change,) = diff.compute_table_changes(tb, ta)
    assert (change["cells_added"], change["cells_removed"]) == ([], [])
    assert diff.tables_changed(tb, ta) is True


def test_a_table_moved_to_another_article_is_withheld():
    # Same sequence of tables, so the old whole-law comparison saw nothing,
    # while table_changes lists both articles.
    before, after = _pair(
        [_article("1", "規定", [["甲"]]), _article("2", "規定")], [],
        [_article("1", "規定"), _article("2", "規定", [["甲"]])], [],
    )
    tb, ta = before["law_full_text"], after["law_full_text"]
    assert diff.compute_table_changes(tb, ta)
    assert diff.tables_changed(tb, ta) is True


def test_a_header_cell_is_not_a_cell():
    # #28's cross-check counted TableColumn only.
    def struct(head):
        return {"tag": "TableStruct", "attr": {}, "children": [
            {"tag": "Table", "attr": {}, "children": [
                {"tag": "TableHeaderRow", "attr": {}, "children": [
                    {"tag": "TableHeaderColumn", "attr": {}, "children": [head]}]},
                {"tag": "TableRow", "attr": {}, "children": [_column("甲")]}]}]}

    def art(head):
        a = _article("1", "規定")
        a["children"][1]["children"].append(struct(head))
        return a

    before, after = _pair([art("区分")], [], [art("種別")], [])
    (change,) = _doc(before, after)["table_changes"]
    assert (change["cells_added"], change["cells_removed"]) == ([], [])
    assert "+｜種別｜" in change["diff"]


def test_a_table_flattened_to_plain_text_is_still_flagged():
    # Only a TableStruct directly under a Paragraph or Item becomes ｜ rows; one
    # under a StyleStruct becomes run-together text, so its lines cannot say
    # it holds a table (Gate3 code-review). The entry says so itself.
    def art(sentence):
        a = _article("5", sentence)
        a["children"][1]["children"].append(
            {"tag": "StyleStruct", "attr": {}, "children": [_table_struct([["甲", "乙"]])]})
        return a
    entries = diff.compute_diff(diff.find_articles(art("旧")), diff.find_articles(art("新")))
    assert not any("｜" in l for l in entries[0]["lines_after"])
    assert entries[0].get("holds_table") is True
    assert diff.table_entry_keys({"diffs": entries}) == {"5"}


def test_an_entry_whose_rows_show_the_table_carries_no_extra_key():
    # Keeps already-shipped and pending diffs byte-identical on rebuild.
    entries = diff.compute_diff(diff.find_articles(_article("5", "旧", [["甲"]])),
                                diff.find_articles(_article("5", "新", [["甲"]])))
    assert "holds_table" not in entries[0]


def test_a_suppl_block_flags_a_table_in_a_nested_paragraph():
    # The block's body is every Paragraph outside an Article, nested ones too
    # (walk_tags); the table check must cover the same set (Gate3 r2 codex).
    def block(sentence):
        para = _article("1", sentence)["children"][1]
        para["children"].append(
            {"tag": "StyleStruct", "attr": {}, "children": [_table_struct([["甲"]])]})
        return {"tag": "SupplProvision", "attr": {"AmendLawNum": AMEND}, "children": [
            {"tag": "Chapter", "attr": {}, "children": [para]}]}
    found = diff.find_articles(block("旧"))
    assert found and found[0]["holds_table"] is True
    entries = diff.compute_diff(found, diff.find_articles(block("新")))
    assert entries[0].get("holds_table") is True
