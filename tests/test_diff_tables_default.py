"""#28: a table change is written by default, not withheld.

#54 put table changes into the diff JSON (`table_changes`, and an article's
own table as ｜cell｜ lines) but kept such a pair withheld (exit 3) unless
`--include-tables` was given, because no page showed 別表 yet. The diff page
now renders table_changes, so diff.py writes them without the flag.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import articles
import diff
from test_diff_tables import (
    AFTER, BEFORE, LAW_ID, _appdx, _article, _pair, _run_main, _table_amendment,
)


def test_main_writes_a_table_change_by_default(monkeypatch, tmp_path):
    out = _run_main(monkeypatch, tmp_path, *_table_amendment())
    doc = json.loads(out.read_text())
    assert {t["location"] for t in doc["table_changes"]} == {"1", "appdx"}
    # The changed cell of 第1条's table is also a -/+ line of that article.
    (art,) = [d for d in doc["diffs"] if d["article_num"] == "1"]
    assert any(l.startswith("-") and "乙" in l for l in art["diff"])
    assert any(l.startswith("+") and "丙" in l for l in art["diff"])
    # The 別表 change carries the lines the diff page draws.
    (appdx,) = [t for t in doc["table_changes"] if t["location"] == "appdx"]
    assert any(l.startswith("+") and "二" in l for l in appdx["diff"])


def test_main_writes_an_appdx_only_change_by_default(monkeypatch, tmp_path):
    # 別表 only: no article changed, and that must not read as "no change".
    before, after = _pair(
        [_article("1", "規定")], [_appdx("別表", [["一"]])],
        [_article("1", "規定")], [_appdx("別表", [["一"], ["二"]])],
    )
    out = _run_main(monkeypatch, tmp_path, before, after)
    doc = json.loads(out.read_text())
    assert doc["diffs"] == []
    (change,) = doc["table_changes"]
    assert (change["location"], change["cells_added"]) == ("appdx", ["二"])


def test_main_still_writes_nothing_when_only_attributes_differ(monkeypatch, tmp_path):
    # e-Gov drops AppdxTable Num="1" with no change in content; that is no
    # change at all, so there is no diff to write.
    before, after = _pair(
        [_article("1", "規定")], [_appdx("別表", [["一"]])],
        [_article("1", "規定")], [_appdx("別表", [["一"]], num=None)],
    )
    out = _run_main(monkeypatch, tmp_path, before, after)
    assert not out.exists()


def test_article_gate_stays_closed_on_a_table_article():
    # diff.py's articles carry their tables as ｜cell｜ rows; articles.py
    # renders today's text with the [表] marker. Shipping table diffs must not
    # let the version gate read those two as the same text.
    rows = diff.format_paragraph(
        _article("1", "次の表", [["甲", "千円"]])["children"][1], tables=diff.TABLE_ROWS)
    marker = diff.format_paragraph(
        _article("1", "次の表", [["甲", "千円"]])["children"][1])
    assert "｜甲｜千円｜" in rows and articles.LOSSY_TABLE_MARKER in marker
    assert not articles.texts_match(
        [{"num": "1", "text": rows}], [{"num": "1", "text": marker}])
