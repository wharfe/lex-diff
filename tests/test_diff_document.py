"""build_diff_document: the diff JSON assembled from two snapshots, with no I/O.

diff.main() and pending.py both publish through it, so a pending diff and an
enforced one cannot drift apart in shape.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import diff


def _law(children, rev_id, title="改正法", date="2026-04-01"):
    return {
        "revision_info": {
            "law_title": "テスト法",
            "law_revision_id": rev_id,
            "amendment_law_title": title,
            "amendment_enforcement_date": date,
        },
        "law_full_text": {"tag": "Law", "attr": {}, "children": [
            {"tag": "LawBody", "attr": {}, "children": [
                {"tag": "MainProvision", "attr": {}, "children": children}]}]},
    }


def _article(num, text):
    return {"tag": "Article", "attr": {"Num": num}, "children": [
        {"tag": "ArticleTitle", "attr": {}, "children": [f"第{num}条"]},
        {"tag": "Paragraph", "attr": {"Num": "1"}, "children": [
            {"tag": "ParagraphSentence", "attr": {}, "children": [
                {"tag": "Sentence", "attr": {}, "children": [text]}]}]}]}


REVS = [{"law_revision_id": "X_20260401", "amendment_law_title": "改正法",
         "amendment_enforcement_date": "2026-04-01"}]


def test_build_diff_document_names_the_revision():
    before = _law([_article("1", "旧")], "X_20260331")
    after = _law([_article("1", "新")], "X_20260401")
    doc = diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, REVS)
    assert doc["revision_after"]["amendment_law_title"] == "改正法"
    assert [d["article_num"] for d in doc["diffs"]] == ["1"]
    assert doc["stats"]["modified"] == 1
    assert "pending" not in doc


def test_build_diff_document_refuses_an_unlisted_revision():
    before = _law([_article("1", "旧")], "X_20260331")
    after = _law([_article("1", "新")], "X_20260401")
    with pytest.raises(ValueError, match="does not list"):
        diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, [])


# Staged readings (docs/staged-readings/spec.md): the after snapshot decides.

READING_SENTENCE = "この間における第一条の規定の適用については、同条中「第五条の二」とあるのは「第五条」とする。"
ENTRY = {
    "law_id": "X", "article_num": "1", "xs": ["第五条の二"],
    "refs": [{"label": "第五条の二", "article": "5_2", "paragraph": None}],
    "suppl": {"amend_law_num": "令和八年六月五日法律第三〇号", "kind": "article", "num": "4"},
    "sentence": READING_SENTENCE, "law_revision_ids": ["X_20260401"], "confirmed_on": "2026-12-09",
}


def _with_suppl(law):
    law["law_full_text"]["children"][0]["children"].append(
        {"tag": "SupplProvision", "attr": {"AmendLawNum": "令和八年六月五日法律第三〇号"},
         "children": [{"tag": "Article", "attr": {"Num": "4"}, "children": [
             {"tag": "Paragraph", "attr": {"Num": "1"}, "children": [
                 {"tag": "ParagraphSentence", "attr": {}, "children": [
                     {"tag": "Sentence", "attr": {}, "children": [READING_SENTENCE]}]}]}]}]})
    return law


def _reading_pair():
    before = _law([_article("1", "旧")], "X_20260331")
    after = _with_suppl(_law([_article("1", "第五条の二の規定による。")], "X_20260401"))
    return before, after


def test_staged_reading_attached_to_the_main_entry():
    before, after = _reading_pair()
    doc = diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, REVS,
                                   registry_entries=[ENTRY])
    main = [d for d in doc["diffs"] if not d.get("is_suppl")]
    assert [d["article_num"] for d in main] == ["1"]
    assert len(main[0]["staged_readings"]) == 1
    assert main[0]["staged_readings"][0]["law_num_label"] == "令和8年法律第30号"
    assert all("staged_readings" not in d for d in doc["diffs"] if d.get("is_suppl"))


def test_no_registry_no_key():
    before, after = _reading_pair()
    doc = diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, REVS)
    assert all("staged_readings" not in d for d in doc["diffs"])


def test_deleted_entry_gets_no_reading():
    before = _law([_article("1", "第五条の二の規定による。")], "X_20260331")
    after = _with_suppl(_law([], "X_20260401"))
    entry = dict(ENTRY)
    doc = diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, REVS,
                                   registry_entries=[entry])
    assert all("staged_readings" not in d for d in doc["diffs"])


def test_an_unconfirmed_version_in_the_period_is_refused():
    before, after = _reading_pair()
    entry = dict(ENTRY, law_revision_ids=["X_other"])
    with pytest.raises(ValueError, match="law_revision_ids"):
        diff.build_diff_document("X", "2026-03-31", "2026-04-01", before, after, REVS,
                                 registry_entries=[entry])
