"""Staged-enforcement readings (docs/staged-readings/spec.md)."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import readings  # noqa: E402
from readings import (  # noqa: E402
    explain,
    law_num_label,
    parse_ref_label,
    ref_present,
    staged_readings_for,
    validate_registry,
    version_view,
)
from readings_tree import make_tree  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "staged_readings"

# ---------------------------------------------------------------- version_view


def test_version_view_reads_main_articles_paragraphs_ranges_and_tombstones():
    tree = make_tree(
        {
            "27": ["一", "二", "三"],
            "27_2": [(None, "番号の無い項"), (None, "二つ目")],
            "27:28": ["削除"],
            "29": ["削除"],
        }
    )
    view = version_view(tree, "REV")
    assert view["law_revision_id"] == "REV"
    assert view["articles"]["27"] == {"paragraphs": [1, 2, 3], "tombstone": False}
    # Paragraph@Num missing: numbered by position, as extract_article_body does.
    assert view["articles"]["27_2"] == {"paragraphs": [1, 2], "tombstone": False}
    assert view["articles"]["29"]["tombstone"] is True
    assert view["range_keys"] == ["27:28"]
    assert "27:28" not in view["articles"]


def test_version_view_reads_suppl_articles_under_chapters_and_bare_paragraphs():
    tree = make_tree(
        {"1": ["本文"]},
        suppl=[
            {"amend_law_num": "令和八年法律第一号", "chapter": True,
             "articles": {"4": ["文甲。", "文乙。"]}},
            {"amend_law_num": "令和八年法律第二号", "paragraphs": {"3": ["項の文。"]}},
        ],
    )
    view = version_view(tree, "REV")
    assert view["suppl"]["令和八年法律第一号|article|4"] == ["文甲。", "文乙。"]
    assert view["suppl"]["令和八年法律第二号|paragraph|3"] == ["項の文。"]
    # 附則 articles never enter the main-text index.
    assert set(view["articles"]) == {"1"}


# ---------------------------------------------------------------- ref_present


def _view(**articles):
    return {"law_revision_id": "R", "articles": articles, "range_keys": [], "suppl": {}}


def test_absent_article_is_absent():
    assert ref_present(_view(**{"27": {"paragraphs": [1], "tombstone": False}}), "27_4", None) is False


def test_range_key_counts_as_present():
    view = _view()
    view["range_keys"] = ["27:28"]
    assert ref_present(view, "27_4", None) is True


def test_range_key_elsewhere_does_not_count():
    view = _view()
    view["range_keys"] = ["30:31"]
    assert ref_present(view, "27_4", None) is False


def test_unparseable_range_counts_as_present():
    view = _view()
    view["range_keys"] = ["27:x"]
    assert ref_present(view, "99", None) is True


def test_tombstone_counts_as_present():
    assert ref_present(_view(**{"27_4": {"paragraphs": [1], "tombstone": True}}), "27_4", 2) is True


def test_paragraph_within_count_is_present():
    view = _view(**{"27": {"paragraphs": list(range(1, 9)), "tombstone": False}})
    assert ref_present(view, "27", 8) is True


def test_paragraph_beyond_count_is_absent():
    view = _view(**{"27": {"paragraphs": list(range(1, 7)), "tombstone": False}})
    assert ref_present(view, "27", 8) is False


# ---------------------------------------------------------------- labels


def test_parse_ref_label():
    assert parse_ref_label("第二十七条の四第二項") == ("27_4", 2)
    assert parse_ref_label("第七十六条の六") == ("76_6", None)
    assert parse_ref_label("第二十七条第八項") == ("27", 8)
    assert parse_ref_label("第百八十六条の二の三") == ("186_2_3", None)
    assert parse_ref_label("第二十七条の四第二号") is None


def test_law_num_label():
    assert law_num_label("令和八年六月五日法律第三〇号") == "令和8年法律第30号"
    assert law_num_label("令和三年四月二八日法律第二四号") == "令和3年法律第24号"
    assert law_num_label("令和元年六月一四日法律第三七号") == "令和1年法律第37号"
    assert law_num_label("平成十五年五月三十日法律第五十七号") == "平成15年法律第57号"
    assert law_num_label("令和八年政令第三号") is None
    assert law_num_label("") is None


# ---------------------------------------------------------------- the real cases


def _registry():
    return json.loads((FIXTURES / "registry.json").read_text())


def _case(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


CASES = {
    "324AC0000000228_2026-06-05": ("69_4", ["第二十七条の四第二項", "第二十八条の四第二項"]),
    "416AC0000000123_2024-04-01": ("16", ["第七十六条の四", "第七十六条の六"]),
    "415AC0000000057_2027-01-17": ("186", ["第二十七条第八項"]),
}
LATER = {
    "324AC0000000228_2027-01-04": "69_4",
    "416AC0000000123_2026-04-01": "16",
}


def _run(name, article, entries=None, body=None):
    case = _case(name)
    view = version_view(case["law_full_text"], case["law_revision_id"])
    return view, staged_readings_for(
        view, case["law_id"], article, case["body"] if body is None else body,
        _registry()["entries"] if entries is None else entries,
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_registered_case_yields_one_note(name):
    article, labels = CASES[name]
    _, notes = _run(name, article)
    assert len(notes) == 1
    assert [r["label"] for r in notes[0]["refs"]] == labels
    assert notes[0]["sentence"].count("とあるのは") >= 1
    assert notes[0]["law_num_label"].endswith("号")


@pytest.mark.parametrize("name", sorted(LATER))
def test_later_version_is_refused(name):
    article = LATER[name]
    case = _case(name)
    entries = copy.deepcopy(_registry()["entries"])
    for e in entries:
        e["law_revision_ids"].append(case["law_revision_id"])
    view = version_view(case["law_full_text"], case["law_revision_id"])
    entry = next(e for e in entries if e["law_id"] == case["law_id"])
    assert explain(view, case["law_id"], article, case["body"], entry) in ("ref_present", "x")
    # The refs themselves exist in the later version, whatever happened to x.
    assert all(ref_present(view, r["article"], r["paragraph"]) for r in entry["refs"])


def _first(name):
    article, _ = CASES[name]
    case = _case(name)
    view = version_view(case["law_full_text"], case["law_revision_id"])
    entry = next(e for e in _registry()["entries"] if e["law_id"] == case["law_id"])
    return view, case, article, copy.deepcopy(entry)


def test_unlisted_revision_is_refused():
    view, case, article, entry = _first("324AC0000000228_2026-06-05")
    entry["law_revision_ids"] = ["324AC0000000228_other"]
    assert explain(view, case["law_id"], article, case["body"], entry) == "revision"


def test_missing_x_is_refused():
    view, case, article, entry = _first("416AC0000000123_2024-04-01")
    body = case["body"].replace("第七十六条の六", "第七十六条の七")
    assert explain(view, case["law_id"], article, body, entry) == "x"


def test_sentence_one_char_off_is_refused():
    view, case, article, entry = _first("415AC0000000057_2027-01-17")
    entry["sentence"] = entry["sentence"][:-1] + "す。"
    assert explain(view, case["law_id"], article, case["body"], entry) == "sentence"


def test_wrong_suppl_num_is_refused():
    view, case, article, entry = _first("415AC0000000057_2027-01-17")
    entry["suppl"]["num"] = "4"
    assert explain(view, case["law_id"], article, case["body"], entry) == "sentence"


def test_unknown_law_num_label_refuses():
    view, case, article, entry = _first("324AC0000000228_2026-06-05")
    bad = "令和八年六月五日政令第三〇号"
    key_old = f"{entry['suppl']['amend_law_num']}|article|{entry['suppl']['num']}"
    view["suppl"][f"{bad}|article|{entry['suppl']['num']}"] = view["suppl"][key_old]
    entry["suppl"]["amend_law_num"] = bad
    assert explain(view, case["law_id"], article, case["body"], entry) == "law_num"


def test_other_article_or_law_gets_nothing():
    _, notes = _run("324AC0000000228_2026-06-05", "69_5")
    assert notes == []


# ---------------------------------------------------------------- registry validation

KNOWN = {"324AC0000000228", "416AC0000000123", "415AC0000000057"}


def test_fixture_registry_is_valid():
    assert validate_registry(_registry(), KNOWN) == []


def test_validate_registry_catches_label_article_mismatch():
    reg = _registry()
    reg["entries"][0]["refs"][0]["article"] = "27_9"
    assert len(validate_registry(reg, KNOWN)) == 1


def test_validate_registry_requires_quoted_x_and_article_title():
    reg = _registry()
    reg["entries"][0]["article_num"] = "69_5"
    reg["entries"][1]["xs"] = ["第七十六条の四まで"]
    errors = validate_registry(reg, KNOWN)
    assert any("69_5" in e for e in errors)
    assert any("第七十六条の四まで" in e for e in errors)


def test_validate_registry_requires_label_inside_some_x():
    reg = _registry()
    reg["entries"][2]["refs"].append({"label": "第三十条第三項", "article": "30", "paragraph": 3})
    assert len(validate_registry(reg, KNOWN)) == 1


def test_validate_registry_unknown_law_and_empty_fields():
    reg = _registry()
    reg["entries"][0]["law_id"] = "999AC0000000000"
    reg["entries"][1]["law_revision_ids"] = []
    reg["entries"][2]["refs"] = []
    assert len(validate_registry(reg, KNOWN)) >= 3


def test_validate_registry_rejected_shape():
    reg = _registry()
    reg["rejected"] = [{"law_id": "324AC0000000228", "amend_law_num": "x", "kind": "article",
                        "num": "1", "x": "y"}]  # no reason
    assert len(validate_registry(reg, KNOWN)) == 1


# ---------------------------------------------------------------- import graph


@pytest.mark.parametrize(
    "order",
    [("diff", "articles", "readings"), ("readings", "articles", "diff"),
     ("articles", "readings", "diff"), ("pending",), ("annotate",), ("explainer",)],
)
def test_import_order(order):
    code = (
        f"import sys; sys.path[:0] = [{str(ROOT / 'scripts')!r}, {str(ROOT / 'tests')!r}]\n"
        + "".join(f"import {m}\n" for m in order)
        + "import readings\nfrom readings_tree import make_tree\n"
        "v = readings.version_view(make_tree({'1': ['削除']}), 'R')\n"
        "assert v['articles']['1']['tombstone'] is True\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_readings_module_top_imports_only_lawtext():
    # The cycle diff -> readings -> articles -> diff is avoided only while
    # readings imports articles inside functions.
    src = (ROOT / "scripts" / "readings.py").read_text()
    top = [l for l in src.splitlines() if l.startswith(("import ", "from "))]
    assert not any("articles" in l or l.startswith(("import diff", "from diff")) for l in top), top


def test_fragment_keeps_what_version_view_reads():
    raw = ROOT / "data" / "raw" / "324AC0000000228_2026-06-05.json"
    if not raw.exists():
        pytest.skip("data/raw is not committed")
    full = json.loads(raw.read_text())["law_full_text"]
    frag = readings.fragment(full, "69_4")
    a, b = version_view(full, "R"), version_view(frag, "R")
    assert (a["articles"], a["range_keys"]) == (b["articles"], b["range_keys"])
    assert b["suppl"] and all(a["suppl"][k] == v for k, v in b["suppl"].items())
    assert "令和八年六月五日法律第三〇号|article|4" in b["suppl"]
