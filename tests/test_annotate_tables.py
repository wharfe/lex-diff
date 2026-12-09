"""#56: which entries of a diff with table changes get no AI prose, and how
annotate.py saves that (docs/issue-56/spec.md)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import annotate  # noqa: E402
import diff  # noqa: E402


def _entry(num, before=(), after=(), **kw):
    return {"article_num": num, "type": "modified", "lines_before": list(before),
            "lines_after": list(after), "section_path": [], **kw}


def _doc(entries, locations=("appdx",)):
    return {"diffs": entries, "table_changes": [{"location": l} for l in locations]}


def test_a_table_row_counts_even_when_no_table_changed():
    # A table that did not change is still written as rows that lost their
    # merged cells (Gate2 r2 H1), so the rule does not wait for table_changes.
    doc = {"diffs": [_entry("1", after=["第一条", "｜甲｜乙｜"]), _entry("2", after=["本文"])]}
    assert diff.table_entry_keys(doc) == {"1"}


def test_a_table_row_anywhere_in_the_lines_is_a_table_entry():
    # A table inside an item is indented with 　, so the row does not start
    # with ｜ (Gate2 H1).
    doc = _doc([_entry("1", after=["第一条", "　｜甲｜乙｜"]),
                _entry("2", before=["第二条", "[表]"]),
                _entry("3", after=["第三条", "本文"])])
    assert diff.table_entry_keys(doc) == {"1", "2"}


def test_an_entry_named_by_table_changes_is_a_table_entry_without_rows():
    # A table under a List is written as plain text (Gate2 H2).
    doc = _doc([_entry("4", after=["第四条", "本文"])], locations=("4",))
    assert diff.table_entry_keys(doc) == {"4"}


def test_appdx_changed_covers_the_suppl_appdx():
    assert diff.appdx_changed(_doc([], locations=("appdx",)))
    assert diff.appdx_changed(_doc([], locations=("suppl_令和六年法律第一号_appdx",)))
    assert not diff.appdx_changed(_doc([], locations=("4",)))


def test_the_prompt_says_the_appdx_was_not_handed_over():
    e = _entry("5", after=["第五条", "別表第二に掲げる"])
    with_note = annotate.build_article_annotation_prompt(e, "法", "", appdx_changed=True)
    without = annotate.build_article_annotation_prompt(e, "法", "")
    assert "別表について書かない" in with_note
    assert "別表について書かない" not in without


def test_save_drops_leftover_prose_and_flags_table_entries():
    data = _doc([_entry("1", after=["｜甲｜"], annotation={"plain_summary": "古い"}),
                 _entry("2", after=["本文"])])
    data["pr_summary"] = {"title": "古い"}
    annotate.attach_annotations(data, None, {"2": {"plain_summary": "新"}}, {"1"})
    assert "pr_summary" not in data
    one, two = data["diffs"]
    assert "annotation" not in one and one["annotation_withheld"] == "table"
    assert two["annotation"] == {"plain_summary": "新"} and "annotation_withheld" not in two


def test_save_without_table_changes_keeps_the_old_shape():
    data = {"diffs": [_entry("2", after=["本文"], annotation_withheld="table")]}
    annotate.attach_annotations(data, {"title": "t"}, {"2": {"plain_summary": "新"}}, set())
    assert data["pr_summary"] == {"title": "t"}
    assert "annotation_withheld" not in data["diffs"][0]
