"""changed_excerpt() must not hand the model an excerpt that omits the change.

The prompt tells the model the excerpt is the whole of the evidence, so a
silently dropped change invites it to fill the gap from memory — the shape
that produced a fabricated 労働基準法 summary before this was fixed.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from annotate import EXCERPT_MAX_LINES, changed_excerpt
from annotate import EXCERPT_TRIMMED_NOTE, build_pr_summary_prompt


def entry(before, after):
    return {"lines_before": before, "lines_after": after, "diff": []}


def test_change_late_in_a_long_article_is_still_in_the_excerpt():
    before = [f"第{i}項の本文" for i in range(EXCERPT_MAX_LINES + 40)]
    after = list(before)
    target = EXCERPT_MAX_LINES + 20
    after[target] = "ここが改正された項"

    b, a = changed_excerpt(entry(before, after))
    assert "ここが改正された項" in a, "変更行が抜粋から落ちている"
    assert before[target] in b, "変更前の対応行が抜粋から落ちている"


def test_repeated_sentence_does_not_mark_untouched_copies():
    """A sentence appearing twice used to make the untouched copy look changed."""
    dup = "同じ文言の項"
    before = [dup] + [f"埋め草{i}" for i in range(EXCERPT_MAX_LINES + 10)] + [dup]
    after = list(before)
    after[-1] = "書き換えられた項"

    b, a = changed_excerpt(entry(before, after))
    assert "書き換えられた項" in a
    assert "埋め草0" not in a, "先頭の同一文が変更箇所として拾われている"


def test_pure_insertion_into_a_long_article_keeps_the_old_side_aligned():
    before = [f"項{i}" for i in range(EXCERPT_MAX_LINES + 30)]
    after = list(before)
    after.insert(EXCERPT_MAX_LINES + 10, "新設された項")

    b, a = changed_excerpt(entry(before, after))
    assert "新設された項" in a
    # the before side must show the neighbourhood of the insertion, not line 0
    assert f"項{EXCERPT_MAX_LINES + 9}" in b


def test_short_article_is_sent_whole():
    before = ["第一項", "第二項"]
    after = ["第一項", "第二項（改正後）"]
    b, a = changed_excerpt(entry(before, after))
    assert b == "第一項\n第二項"
    assert a == "第一項\n第二項（改正後）"


def test_trimmed_excerpt_says_so():
    before = [f"項{i}" for i in range(EXCERPT_MAX_LINES * 3)]
    after = [f"改{i}" for i in range(EXCERPT_MAX_LINES * 3)]
    _, a = changed_excerpt(entry(before, after))
    assert "ここに無い変更もある" in a, "切り詰めたのに黙っている"


def test_deletion_and_addition_sides_render_none_markers():
    b, a = changed_excerpt(entry(["消える条文"], []))
    assert b == "消える条文"
    assert a == "(なし)"


# --- #11: the 60-line cap used to keep the lowest line numbers only ----------


def pr_data(diffs):
    return {
        "law_title": "テスト法",
        "date_before": "2025-01-01",
        "date_after": "2025-04-01",
        "revision_after": {"amendment_law_title": "テスト法の一部を改正する法律"},
        "diffs": diffs,
    }


def diff_entry(before, after):
    return {
        "type": "modified",
        "title_after": "第一条",
        "section_path": [],
        "lines_before": before,
        "lines_after": after,
        "diff": [],
    }


def test_whole_replacement_keeps_the_tail_of_the_change():
    n = EXCERPT_MAX_LINES + 40
    before = [f"旧{i}" for i in range(n)]
    after = [f"新{i}" for i in range(n)]

    b, a = changed_excerpt(entry(before, after))
    assert f"新{n - 1}" in a, "全置換の後半が抜粋から落ちている"
    assert f"旧{n - 1}" in b, "変更前の後半が抜粋から落ちている"
    assert "新0" in a and "旧0" in b, "前半も残す"
    assert "ここに無い変更もある" in a
    assert len(a.splitlines()) <= EXCERPT_MAX_LINES + 2  # lines + "…" + note


def test_small_late_change_survives_a_huge_early_one():
    """Lines are not handed out in line order: a big early block must not eat
    the whole budget and drop a later, smaller change."""
    n = EXCERPT_MAX_LINES * 3
    before = [f"旧{i}" for i in range(n)]
    after = [f"新{i}" for i in range(EXCERPT_MAX_LINES * 2)] + before[EXCERPT_MAX_LINES * 2:]
    after[n - 5] = "末尾近くの改正"

    _, a = changed_excerpt(entry(before, after))
    assert "末尾近くの改正" in a


def test_many_scattered_changes_keep_changed_lines_over_context():
    """Each change gets its share; context is cut before the changed line."""
    n = EXCERPT_MAX_LINES * 6
    before = [f"項{i}" for i in range(n)]
    after = list(before)
    targets = list(range(3, n, 12))  # 30 isolated one-line changes
    for t in targets:
        after[t] = f"改{t}"

    _, a = changed_excerpt(entry(before, after))
    shown = a.split("\n")
    for t in targets:
        assert f"改{t}" in shown, f"改{t} が落ちている"


def test_pr_summary_prompt_drops_the_whole_evidence_claim_when_trimmed():
    n = EXCERPT_MAX_LINES + 40
    trimmed = build_pr_summary_prompt(pr_data([
        diff_entry([f"旧{i}" for i in range(n)], [f"新{i}" for i in range(n)])
    ]))
    assert "根拠のすべて" not in trimmed, "切り詰めたのに「根拠のすべて」と言っている"
    assert "一部" in trimmed

    whole = build_pr_summary_prompt(pr_data([diff_entry(["第一項"], ["第一項（改正後）"])]))
    assert "上に挙げた条文が、この改正の根拠のすべてです。" in whole


def test_changed_lines_within_budget_are_all_kept_before_any_context():
    """Gate3 (codex): 50 changed lines in one block plus 10 isolated one-line
    changes is exactly the budget, so no changed line may be dropped — context
    is what gives way."""
    n = EXCERPT_MAX_LINES * 4
    before = [f"項{i}" for i in range(n)]
    after = list(before)
    for i in range(10, 60):
        after[i] = f"改{i}"
    singles = [100 + 12 * k for k in range(10)]
    for t in singles:
        after[t] = f"改{t}"

    _, a = changed_excerpt(entry(before, after))
    for i in list(range(10, 60)) + singles:
        assert f"改{i}" in a.split("\n"), f"改{i} が落ちている"


def test_law_text_quoting_the_trim_note_does_not_weaken_the_prompt():
    """Gate3 (codex): trimming is reported structurally, not by searching the
    rendered text for the note."""
    prompt = build_pr_summary_prompt(pr_data([
        diff_entry(["第一項"], [EXCERPT_TRIMMED_NOTE])
    ]))
    assert "上に挙げた条文が、この改正の根拠のすべてです。" in prompt


def test_long_unchanged_side_is_marked_partial():
    """A long article with no change at all still loses its tail to the cap;
    the old code dropped it silently and the prompt called it the whole."""
    lines = [f"項{i}" for i in range(EXCERPT_MAX_LINES + 10)]
    b, a = changed_excerpt(entry(lines, list(lines)))
    assert a.endswith(EXCERPT_TRIMMED_NOTE)
    prompt = build_pr_summary_prompt(pr_data([diff_entry(lines, list(lines))]))
    assert "根拠のすべて" not in prompt


def test_budget_is_not_spent_on_empty_chunks():
    """Gate3 re-review: with more than 60 opcodes, pure insertions are empty
    chunks on the old side; handing them budget left the old side with one line."""
    before = [f"旧{i}" for i in range(100)] + [f"項{i}" for i in range(100)]
    after = [f"新{i}" for i in range(100)]
    for i in range(100):
        after.append(f"項{i}")
        if i < 70:
            after.append(f"挿{i}")

    b, _ = changed_excerpt(entry(before, after))
    shown = b.split("\n")
    assert "旧0" in shown and "旧99" in shown, "置換した塊の両端が落ちている"
    assert sum(1 for s in shown if s.startswith("旧")) == EXCERPT_MAX_LINES


# --- unchanged lines left out of a long article (follow-up to #11) ----------


def test_omitted_head_and_tail_are_marked():
    """Leaving out the start or end of an article used to show no marker, so
    the model could not see that anything was missing."""
    before = [f"項{i}" for i in range(EXCERPT_MAX_LINES + 40)]
    after = list(before)
    after[50] = "改正された項"

    b, a = changed_excerpt(entry(before, after))
    for side in (b, a):
        lines = side.split("\n")
        assert lines[0] == "…" and lines[-1] == "…", side


def test_prompt_does_not_call_an_excerpt_with_gaps_the_whole_article():
    before = [f"項{i}" for i in range(EXCERPT_MAX_LINES + 40)]
    after = list(before)
    after[50] = "改正された項"

    prompt = build_pr_summary_prompt(pr_data([diff_entry(before, after)]))
    assert "上に挙げた条文が、この改正の根拠のすべてです。" not in prompt
    assert "変更のない部分を省いた" in prompt
    assert "根拠の一部" not in prompt, "変更行は全部あるのに一部と言っている"


def test_trim_note_is_not_preceded_by_a_second_gap_marker():
    lines = [f"項{i}" for i in range(EXCERPT_MAX_LINES + 10)]
    _, a = changed_excerpt(entry(lines, list(lines)))
    assert not a.endswith("…\n" + EXCERPT_TRIMMED_NOTE), "「…」が注記と二重になっている"


def test_losing_only_context_does_not_claim_missing_changes():
    """30 isolated changes fit in the budget with only part of their context;
    every change is shown, so the note "ここに無い変更もある" would be false."""
    n = EXCERPT_MAX_LINES * 6
    before = [f"項{i}" for i in range(n)]
    after = list(before)
    for t in range(3, n, 12):
        after[t] = f"改{t}"
    _, a = changed_excerpt(entry(before, after))
    assert EXCERPT_TRIMMED_NOTE not in a
    prompt = build_pr_summary_prompt(pr_data([diff_entry(before, after)]))
    assert "根拠の一部" not in prompt and "変更のない部分を省いた" in prompt
