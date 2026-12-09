"""Build the per-article pages for /law/<lawId>/article/<slug>.

Two sources meet here and they are not the same age. The amendment history and
the plain-language notes come from the shipped diffs, which trail the real laws
by months. The current text is fetched in this same run. Putting them side by
side is what the page is for, and it is also where they can contradict each
other -- see texts_match() and the version gate it guards.
"""

import datetime
from difflib import SequenceMatcher
import json
import os
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from lawtext import extract_text, walk_tags
from diff import SHIPPED_WITH_TABLE_CHANGES, format_paragraph, find_section_path

sys.path.insert(0, str(Path(__file__).parent))
from fetch import fetch_law_data
from readings import (
    body_text,
    load_registry,
    refuse_unconfirmed,
    staged_readings_for,
    version_view,
)

JST = ZoneInfo("Asia/Tokyo")
DATA_DIR = Path(__file__).parent.parent / "data"
FRONTEND_DIR = Path(__file__).parent.parent / "frontend" / "public" / "data"

# e-Gov numbers an article of the main text as "306", a sub-article as "308_2"
# (第308条の2), and a merged pair as "753:754". Only the first two are article
# numbers; the third is an element id that no reader searches for.
_RANGE_SEP = ":"


def is_range_num(article_num: str) -> bool:
    return _RANGE_SEP in article_num


def range_members(article_num: str) -> list[str]:
    """The article numbers a merged range covers."""
    if not is_range_num(article_num):
        raise ValueError(f"not a range: {article_num!r}")
    parts = article_num.split(_RANGE_SEP)
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError(f"unsupported range shape: {article_num!r}")
    start, end = int(parts[0]), int(parts[1])
    if end < start:
        raise ValueError(f"reversed range: {article_num!r}")
    return [str(n) for n in range(start, end + 1)]


def article_slug(article_num: str) -> str:
    """URL form of an article number.

    Hyphen rather than underscore: an underscore joins words for a search
    engine where a hyphen separates them, and the conversion is one-to-one
    because no article_num contains a hyphen.
    """
    if is_range_num(article_num):
        raise ValueError(f"a range has no slug: {article_num!r}")
    if not re.fullmatch(r"[0-9]+(_[0-9]+)*", article_num):
        raise ValueError(f"unsupported article_num: {article_num!r}")
    return article_num.replace("_", "-")


def display_num(article_num: str) -> str:
    """Japanese reading of an article number, for prose and <title>."""
    if is_range_num(article_num):
        raise ValueError(f"a range has no display form: {article_num!r}")
    head, *rest = article_num.split("_")
    return "第" + head + "条" + "".join("の" + r for r in rest)


def collect_changes(diff_docs: list[dict], today: str) -> dict[str, list[dict]]:
    """Article number -> its amendments, newest first.

    Drops 附則 (numbered independently of the main text), amendments not yet in
    force, and range entries whose members already have entries of their own.
    """
    by_num: dict[str, list[dict]] = {}
    for doc in diff_docs:
        # A pending.py diff stays out even past its date: until the pipeline
        # rebuilds it, its date may be a 政令 deadline and its text e-Gov's
        # pre-enforcement copy.
        if doc["date_after"] > today or "pending" in doc:
            continue
        main = [e for e in doc["diffs"] if not e.get("is_suppl")]
        moved = moved_article_nums(main)
        individual = {e["article_num"] for e in main if not is_range_num(e["article_num"])}
        for entry in main:
            num = entry["article_num"]
            if is_range_num(num):
                members = range_members(num)
                if all(m in individual for m in members):
                    # The members speak for themselves, and with the right text.
                    continue
                raise ValueError(
                    f"range entry {num!r} in {doc['_diff_id']} has no individual "
                    f"entry for every member ({members}); refusing to spread one "
                    "annotation over articles it was not written about"
                )
            annotation = entry.get("annotation") or {}
            by_num.setdefault(num, []).append(
                {
                    "diff_id": doc["_diff_id"],
                    "summary_basis": summary_basis(entry.get("paragraphs_after", [])),
                    "enforcement_date": doc["date_after"],
                    "date_before": doc["date_before"],
                    "year": doc["date_after"][:4],
                    "type": entry["type"],
                    "amendment_law_title": doc["revision_after"]["amendment_law_title"],
                    "change_description": annotation.get("change_description", ""),
                    "plain_summary": annotation.get("plain_summary", ""),
                    # annotate.py writes it on an entry holding a table (#56);
                    # the only reason a card may have no description.
                    "description_withheld": entry.get("annotation_withheld"),
                    # The entry's own version was inside a staged-reading
                    # period; its prose assumes an article that version lacks.
                    "staged": bool(entry.get("staged_readings")),
                    "cross_references": annotation.get("cross_references", []),
                    "section_path": entry.get("section_path", []),
                    "paragraphs_before": entry.get("paragraphs_before", []),
                    "paragraphs_after": entry.get("paragraphs_after", []),
                    "title_before": entry.get("title_before"),
                    "moved": num in moved,
                }
            )
    for num in by_num:
        by_num[num].sort(key=lambda c: c["enforcement_date"], reverse=True)
    return by_num


# A moved line or body has to be long enough to be a provision, not a shared
# phrase -- and never the tombstone word, which many articles share.
MOVED_MIN_CHARS = 16
MOVED_LINE_SHARE = 0.5
# A renumbered article often has its internal references rewritten in the same
# amendment (前条 -> 第四十二条の三), so whole-body equality would miss it.
MOVED_BODY_RATIO = 0.9


def _body_text(paragraphs: list[dict]) -> str | None:
    """One side's text for comparison, or None when it must match nothing.

    Paragraph numbers are ignored. An empty side, a tombstone, or a body too
    short to be a provision matches nothing: a new article's empty before would
    otherwise equal a repealed article's empty after in the same diff, and two
    articles that both read 削除 say nothing about a move.
    """
    if not paragraphs:
        return None
    text = "\n".join(_normalise(p.get("text", "")) for p in paragraphs)
    if text.strip() in _DELETED_BODY or len(text.strip()) < MOVED_MIN_CHARS:
        return None
    return text


def _changed_lines(entry: dict, sign: str) -> list[str]:
    """The entry's long removed ("-") or added ("+") lines, file headers excluded."""
    head = sign * 3
    return [
        line[1:].strip()
        for line in entry.get("diff", [])
        if line.startswith(sign)
        and not line.startswith(head)
        and len(line[1:].strip()) >= MOVED_MIN_CHARS
    ]


def _ratio(a: str | None, b: str | None, cheap: bool = True) -> float:
    """SequenceMatcher.ratio, 0.0 for a side that matches nothing.

    With `cheap`, a pair whose upper bounds already fall short of
    MOVED_BODY_RATIO returns 0.0 unmeasured -- right for a candidate match,
    wrong for an article's similarity to itself, which has to be exact.
    """
    if a is None or b is None:
        return 0.0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if cheap and (
        matcher.real_quick_ratio() < MOVED_BODY_RATIO or matcher.quick_ratio() < MOVED_BODY_RATIO
    ):
        return 0.0
    return matcher.ratio()


def _mostly_changed_elsewhere(lines: list[str], other_lines: list[str]) -> bool:
    """Whether at least half of `lines` reappear, whole, among other entries' changed lines.

    Compared with lines another entry actually removed or added, never with its
    whole body: a phrase several articles already shared is not a move.
    """
    if not lines or not other_lines:
        return False
    pool = set(other_lines)
    found = sum(1 for line in lines if line in pool)
    return found / len(lines) >= MOVED_LINE_SHARE


def moved_article_nums(main_entries: list[dict]) -> set[str]:
    """本則 entries in one diff whose text moved to or from another number.

    diff.py pairs articles by number, so a renumbering looks like a new article
    plus a wholesale rewrite (著作権法 2024-01-01: 42_4 is "added", but its text
    is the old 42_3). Shown as "the change that gave this article its text",
    such an entry tells the reader the provision is new. Either test is enough
    (docs/article-latest-diff/spec.md N4):

    - body: this entry's after is at least 90% similar to another entry's
      before (or the reverse), and that match beats both articles' similarity
      to their own other side;
    - lines: at least half of this entry's long removed lines are among the
      lines another entry added (or its added lines among lines another
      removed) -- 著作権法42条, whose 第2項 moved to 42条の2 and otherwise
      reads as repealed.

    Both err towards calling something moved, which only withholds a block.
    """
    prepared = []
    for e in main_entries:
        before = _body_text(e.get("paragraphs_before", []))
        after = _body_text(e.get("paragraphs_after", []))
        prepared.append(
            (
                e["article_num"],
                before,
                after,
                _changed_lines(e, "-"),
                _changed_lines(e, "+"),
                _ratio(after, before, cheap=False),  # how much it is still itself
            )
        )
    moved: set[str] = set()
    for i, (num, before, after, removed, added, own) in enumerate(prepared):
        others = [o for j, o in enumerate(prepared) if j != i]
        # Parallel provisions are 90% alike and the 拘禁刑 merger amended them
        # in one diff (刑法246 詐欺 / 249 恐喝; 26条の3 / 27条の6). A move is a
        # cross match better than either article's match with itself: a moved
        # article and the one that received its number both stop being
        # themselves, while a merely amended article does not.
        if any(
            (cross := max(_ratio(after, o[1]), _ratio(before, o[2]))) >= MOVED_BODY_RATIO
            and cross > own
            and cross > o[5]
            for o in others
        ):
            moved.add(num)
            continue
        others_added = [line for o in others for line in o[4]]
        others_removed = [line for o in others for line in o[3]]
        if _mostly_changed_elsewhere(removed, others_added) or _mostly_changed_elsewhere(
            added, others_removed
        ):
            moved.add(num)
    return moved


# 附則 is numbered independently of the main text, so it must never enter the
# index keyed by article number.
SKIP_SUBTREES = {"SupplProvision"}

# What e-Gov leaves behind where an article used to be.
_DELETED_BODY = {"削除"}


def _text_without_ruby(node) -> str:
    """extract_text, minus the reading gloss.

    e-Gov marks up rare kanji as <Ruby>踪<Rt>そう</Rt></Ruby>, and extract_text
    concatenates both, yielding 失踪そうの宣告. That is fine inside a paragraph
    the reader skims and wrong in a <title>.
    """
    if isinstance(node, str):
        return node
    if node.get("tag") == "Rt":
        return ""
    return "".join(_text_without_ruby(c) for c in node.get("children", []) or [])


def extract_article_body(node: dict) -> dict:
    """An Article node split into the three things a page shows separately.

    diff.find_articles concatenates the caption onto the title and then lets the
    ArticleTitle child overwrite the result, so the caption is lost there. The
    caption is the phrase readers actually type ("夫婦間の契約の取消権"), so it
    is read on its own here.
    """
    label = ""
    caption = ""
    paragraphs = []
    for child in node.get("children", []) or []:
        if not isinstance(child, dict):
            continue
        tag = child.get("tag")
        if tag == "ArticleTitle":
            label = extract_text(child).strip()
        elif tag == "ArticleCaption":
            caption = _text_without_ruby(child).strip().strip("（）()")
        elif tag == "Paragraph":
            # Two different numbers live here and format_paragraph drops both.
            # Paragraph@Num is what a citation uses (民法772条第2項);
            # ParagraphNum is what the printed law puts in the margin -- empty
            # for the first paragraph, ２ ３ ４ after it. Renumbering by
            # position instead would hide 項 boundaries on the 107 shipped
            # entries with more than one, and 民法772条第1項 holds two sentences
            # that a reader would then count as two 項.
            attr_num = (child.get("attr") or {}).get("Num") or str(len(paragraphs) + 1)
            marks = walk_tags(child, {"ParagraphNum"})
            paragraphs.append(
                {
                    "num": attr_num,
                    "mark": extract_text(marks[0]).strip() if marks else "",
                    "text": format_paragraph(child),
                }
            )
    return {"label": label, "caption": caption, "paragraphs": paragraphs}


def index_current_articles(law_full_text: dict) -> dict[str, dict]:
    """Article@Num -> Article node, for the main text only."""
    index = {}
    for node in walk_tags(law_full_text, {"Article"}, stop_at=SKIP_SUBTREES):
        num = (node.get("attr") or {}).get("Num")
        if num:
            index[num] = node
    return index


def _paragraphs_are_only_deleted(paragraphs: list[dict]) -> bool:
    """Whether a run of paragraphs is the tombstone e-Gov leaves behind."""
    joined = "".join(p.get("text", "") for p in paragraphs).strip()
    return joined in _DELETED_BODY


def _body_is_only_deleted(body: dict) -> bool:
    return _paragraphs_are_only_deleted(body["paragraphs"])


# Which version of the article a history card's note describes. The card prints
# a date, so it has to print the right side of it.
SUMMARY_BASIS_BEFORE = "before"
SUMMARY_BASIS_AFTER = "after"
SUMMARY_BASES = frozenset({SUMMARY_BASIS_BEFORE, SUMMARY_BASIS_AFTER})


def summary_basis(paragraphs_after: list[dict]) -> str:
    """Which side of the amendment the note is about, decided on the text.

    Not on the amendment's recorded `type`: e-Gov records some repeals as a
    modification whose new body is the single word 削除, so 民法733/746 and
    刑法178 are typed "modified" while nothing stands there afterwards. A note
    can only be about what the article said before, and labelling it
    「改正直後の条文についての説明」 turns a description of the repealed rule
    into a description of the word 削除. An entry typed "deleted" carries
    paragraphs_after == [] (measured on 民法753/754), which is the same fact in
    the other shape.
    """
    if not paragraphs_after or _paragraphs_are_only_deleted(paragraphs_after):
        return SUMMARY_BASIS_BEFORE
    return SUMMARY_BASIS_AFTER


def resolve_current(index: dict, article_num: str, latest_type: str) -> dict:
    """The article as it stands today, or an error.

    Returns "the article is gone" ({"status": "removed"}) in one case only:
    the latest diff itself says deleted, and today's text has no node for the
    number at all -- not even a range spanning it. Two independent sources then
    agree (建築基準法 第七十七条の五十九の二 was removed outright on 2025-12-01,
    leaving no 削除 body). Anything else that cannot be found means our reading
    of the law's structure is wrong, and the run stops rather than ship a page
    with no text.
    """
    node = index.get(article_num)
    if node is not None:
        body = extract_article_body(node)
        # An article whose body is only 削除 is a tombstone however the
        # amendment that repealed it was typed. e-Gov records some repeals as a
        # modification that replaces the body with the word 削除, so the diff
        # says "modified" while the article is gone; reading the status off the
        # amendment type instead of the body shipped three pages headed
        # "現在の条文" that described what the article used to do (民法733/746,
        # 刑法178). Distinct from "merged_deleted", which is the same fact
        # recorded by folding the article into a range node.
        return {
            "status": "deleted" if _body_is_only_deleted(body) else "present",
            "source_article_num": article_num,
            "source_label": body["label"],
            "caption": body["caption"],
            "paragraphs": body["paragraphs"],
        }

    if latest_type == "deleted":
        # "Spanned" is by the number's position, not by membership: the
        # members of 77:78 are 77 and 78, yet 77_2 sits inside it.
        base = int(article_num.split("_")[0]) if article_num.split("_")[0].isdigit() else None
        spanned = base is None
        for key, candidate in index.items():
            if not is_range_num(key):
                continue
            members = range_members(key)
            if base is not None and int(members[0]) <= base <= int(members[-1]):
                spanned = True
            if article_num not in members:
                continue
            body = extract_article_body(candidate)
            if not _body_is_only_deleted(body):
                # A range node whose body is anything but 削除 is a drafting
                # device, not a tombstone. (Do not cite 育児介護休業法's 36:52
                # here: measured 2026-09-22, its body IS 削除 and Article_40
                # returns 400, so it is a tombstone too. The rule stands on the
                # body, not on an example.)
                continue
            return {
                "status": "merged_deleted",
                "source_article_num": key,
                "source_label": body["label"],
                "caption": body["caption"],
                "paragraphs": body["paragraphs"],
            }
        if not spanned:
            return {"status": "removed"}

    raise LookupError(
        f"article {article_num!r} has an enforced diff but is not in today's "
        "text, and no merged-deleted range accounts for it"
    )


# The two ways today's text can say "this article is gone". Both mean the page
# describes something that no longer exists, so both are treated alike wherever
# that matters: the summary gate, the former block, and validation.
TOMBSTONE_STATUSES = frozenset({"deleted", "merged_deleted"})

CURRENT_STATUSES = frozenset({"present"}) | TOMBSTONE_STATUSES


# 禁固 is the newspaper spelling and 禁こ the kana one; a list holding only 禁錮
# lets the same claim through in a different dress.
ABOLISHED_PENALTIES = {"懲役", "禁錮", "禁固", "禁こ"}
# What they were merged into on 2025-06-01.
KOKINKEI = "拘禁刑"
_SENTENCE_END = re.compile(r"[。！？!?\n]")


# diff.py renders every TableStruct as this one fixed string, so two different
# tables -- and a table that changed -- are the same six bytes on both sides of
# the version comparison. diff.py is out of scope for this plan, so the gate
# guards against its lossiness from here instead of reading through it.
LOSSY_TABLE_MARKER = "[表]"


def _normalise(text: str) -> str:
    # Line endings and per-line trailing spaces are formatting. Leading
    # indentation is not: diff.format_item indents with a full-width space,
    # so a leading space is part of the provision's structure. A whole-string
    # .strip() would eat that leading space too, so only rstrip each line.
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n"))


def texts_match(paragraphs_after: list[dict], current_paragraphs: list[dict]) -> bool:
    """Whether the note's article and today's article are the same text."""
    if not paragraphs_after or not current_paragraphs:
        # A gate must fail closed: an empty side (diff.py yields [] for a
        # deleted entry) must never compare equal to anything, including
        # another empty list.
        return False
    if len(paragraphs_after) != len(current_paragraphs):
        return False
    if any(
        LOSSY_TABLE_MARKER in p.get("text", "")
        for p in (*paragraphs_after, *current_paragraphs)
    ):
        # Equality of two placeholders is not evidence that the tables agree.
        # Fail closed: the page ships without a current summary (and therefore
        # without related_articles, which hangs off the same boolean).
        return False
    # num can come from different fallbacks on each side (diff.py:159 yields
    # "" when Paragraph@Num is missing; articles.py's index falls back to a
    # positional number instead), so the two sides are not guaranteed to
    # agree even for the same paragraph. When they disagree the comparison
    # below reports a mismatch, which is the safe direction here.
    return all(
        a.get("num") == b.get("num")
        and _normalise(a.get("text", "")) == _normalise(b.get("text", ""))
        for a, b in zip(paragraphs_after, current_paragraphs)
    )


def _withheld_reason(change: dict) -> str | None:
    """Why a history card shows no prose. The table flag wins: it is the older
    rule and its wording already covers the card."""
    if change["description_withheld"]:
        return change["description_withheld"]
    # Withheld only if there is prose to withhold: a card with none must not
    # be explained as hidden (it then fails validate_articles as undescribed).
    has_prose = bool((change.get("change_description") or "").strip()
                     or change.get("plain_summary") or change.get("cross_references"))
    return "staged_reading" if change.get("staged") and has_prose else None


def _staged_only(change: dict) -> bool:
    return _withheld_reason(change) == "staged_reading"


def _card_summary(change: dict) -> str:
    """A history card's note, or "" when it is about neither side of the card.

    summary_is_safe was only ever applied to `current_summary`, so a note that
    names an abolished penalty still shipped on the card. The body it is
    checked against is the one the card's own date points at -- the text after
    the amendment normally, the text before it when the amendment repealed the
    article (summary_basis), because that is the text the note describes.
    Checking a repeal against its empty paragraphs_after would drop notes that
    are true of the version the card is labelled with.
    """
    summary = change["plain_summary"]
    if not summary:
        return ""
    basis = (
        change["paragraphs_before"]
        if change["summary_basis"] == SUMMARY_BASIS_BEFORE
        else change["paragraphs_after"]
    )
    body = "".join(p.get("text", "") for p in basis)
    return summary if summary_is_safe(summary, body, historical=True) else ""


def summary_is_safe(summary: str, text: str, *, historical: bool = False) -> bool:
    """False when prose names a penalty the article no longer carries.

    The 2025-06-01 merger into 拘禁刑 is the case this exists for: a note
    written before it says 懲役 in the present tense, and printing that beside a
    body that says 拘禁刑 is the accident CLAUDE.md records, in a new place.

    Judged per sentence of the note. A sentence naming an abolished penalty is
    safe when it also names 拘禁刑 -- it describes the rename (「懲役から拘禁刑に
    変わった」), which is true of any text. Otherwise the word has to be the
    text's own penalty, and the body containing the word anywhere is not
    evidence of that (#48): a post-merger body still quotes 懲役 in
    disqualification clauses and transitional citations. So:
      - today's text (the default) never grounds it -- whatever today's text
        says, 懲役 is not a penalty it imposes now;
      - a dated history card's text (`historical`) grounds it only when it
        carries the word and does not already say 拘禁刑, i.e. it predates the
        merger by its own content. A post-merger card text that cites 懲役 and
        never names 拘禁刑 still passes. Closing that needs the card's dates,
        not its text, and is left open (no shipped card has that shape).
    """
    for sentence in _SENTENCE_END.split(summary):
        named = [term for term in ABOLISHED_PENALTIES if term in sentence]
        if not named or KOKINKEI in sentence:
            continue
        if not historical or KOKINKEI in text:
            return False
        if any(term not in text for term in named):
            return False
    return True


def build_alias_table(pages: dict[str, dict]) -> dict[str, str]:
    """Article label or display_num -> article_num, for this law only.

    Both spellings go in (spec §7): the label is kanji (第三百六条), the
    display_num Arabic (第306条), and a reference written either way should
    reach the same page.

    An alias claimed by more than one page is ambiguous and must not resolve
    to either: a deleted article's label comes from the range node that
    absorbed it, so e.g. 民法 753 and 754 both carry the label of "753:754"'s
    title. Labels and display_nums are counted together, so a clash between
    one page's label and another's display_num drops it too. An ambiguous
    alias may never produce a link.
    """
    by_alias: dict[str, set[str]] = {}
    for num, p in pages.items():
        for alias in (p.get("label"), p.get("display_num")):
            if alias:
                by_alias.setdefault(alias, set()).add(num)
    return {alias: next(iter(nums)) for alias, nums in by_alias.items() if len(nums) == 1}


# Numerals as a reference may write them: kanji, Arabic, full-width.
_NUMERALS = "〇一二三四五六七八九十百千0123456789０１２３４５６７８９"

# What may follow an alias for the ref to be about that one article. This is
# an allowlist: every other tail loses the link. A denylist of tails that name
# something else (と第八条, ノ四, 以下, の十 after の一, ...) was patched three
# times in review, once per new spelling, and a free-text ref can always
# write a new one. A missing link is acceptable; a wrong one is not.
#   1. a paragraph / item of the same article: 第一項, 第一項第二号ロ, 第一項各号
#   2. then, optionally, one phrase from a closed list that ends the ref:
#      の規定により, に定める, と同様. Free prose was allowed at first and still
#      pointed away (第7条に続く規定, 第7条を除く全ての規定, 第七条と捌條).
# Shipped data, 2026-12-09: all 1127 linked refs end in nothing or in shape 1.
_SINGLE_ARTICLE_PHRASES = ("の規定により", "の規定による", "に定める", "に規定する", "と同様")
_SINGLE_ARTICLE_TAIL = re.compile(
    f"(?:第[{_NUMERALS}]+項|各項)?"
    f"(?:第[{_NUMERALS}]+号|各号)?"
    "[イロハニホヘトチリヌルヲ]?"
    f"(?:{'|'.join(_SINGLE_ARTICLE_PHRASES)})?"
)

# How statutory Japanese joins article numbers. A ref containing any of these
# names more than one article, and `startswith` against the alias table would
# turn the whole phrase into a link to the first of them
# (第七条から第七条の四まで -> 第七条). Unresolved refs already fall back to
# plain text, which is the right outcome for a range.
#
# Statutory drafting pairs each connective with a wider one: 及び inside 並びに,
# 若しくは inside 又は. A list holding only one of each pair is half a rule --
# it guarded 第七条及び第八条 and let 第七条若しくは第八条 through. The other two
# are not drafting conventions but shapes that occur in the free-form LLM refs
# this function reads -- the nakaguro as a bare enumerator, and 乃至 as the
# pre-war spelling of から that older statutes and quotations still use.
#   から     a range: 第二百二十四条から第二百二十八条まで
#   乃至     the same range, written the old way: 第二百二十四条乃至第二百二十八条
#   及び     conjunction of two articles (inner level)
#   並びに   conjunction of groups of articles (outer level)
#   又は     disjunction of two articles (outer level)
#   若しくは disjunction of two articles (inner level)
#   、       the enumeration comma between numbers in a list
#   ・       the nakaguro, the same enumeration without the comma
#   〜 ～    a tilde range (wave dash / fullwidth tilde) and
#   ， ,     a comma list (fullwidth / ASCII): not drafting style, but ref is
#            free text from the model, so it can write them (#25)
MULTI_ARTICLE_CONNECTIVES = (
    "から",
    "乃至",
    "及び",
    "並びに",
    "又は",
    "若しくは",
    "、",
    "・",
    "〜",
    "～",
    "，",
    ",",
)


def _normalise_ref_num(raw: str) -> str:
    """The many shapes an LLM wrote an article number in, as one shape."""
    return raw.replace("-", "_").replace("の", "_").strip()


def resolve_cross_references(
    refs: list[dict], alias_to_num: dict[str, str], self_num: str
) -> tuple[list[dict], int]:
    """Decide which references may become links.

    The `article_num` these carry is free-form LLM output: it names other laws,
    it is sometimes empty, and it is written three different ways. So the label
    decides, and article_num only gets a veto.
    """
    resolved = []
    unresolved = 0
    for ref in refs:
        label = (ref.get("ref") or "").strip()
        target = None
        # A reference that opens with a law name is about another law. One that
        # mentions 附則 is about provisions this page set never covers.
        names_many = any(c in label for c in MULTI_ARTICLE_CONNECTIVES)
        # Matched without spaces: free text writes 第 8条 and 第30条の1 0.
        compact = "".join(label.split())
        if compact.startswith("第") and "附則" not in compact and not names_many:
            # Longest alias first: 民法 ships 778, 778_2, 778_3 and 778_4 at
            # once, and 第七百七十八条 is a prefix of 第七百七十八条の四.
            for alias in sorted(alias_to_num, key=len, reverse=True):
                if not compact.startswith(alias):
                    continue
                # 第七百七十八条の四 must not link to 第七百七十八条 when only the
                # parent has a page; the tail allowlist refuses "の四".
                if not _SINGLE_ARTICLE_TAIL.fullmatch(compact[len(alias):]):
                    break
                target = alias_to_num[alias]
                break
        if target == self_num:
            target = None
        raw_num = _normalise_ref_num(ref.get("article_num") or "")
        # "7782" is 778_2 with the separator missing, not a different article,
        # and 8 shipped references are written that way. "824" against 824_2 is
        # a different article and must still lose the link.
        if target is not None and raw_num and raw_num not in (target, target.replace("_", "")):
            # The two halves of the reference disagree. Do not guess.
            target = None
        if target is None:
            unresolved += 1
        resolved.append(
            {
                "ref": label,
                "article_num": ref.get("article_num", ""),
                "context": ref.get("context", ""),
                "slug": article_slug(target) if target else None,
                "has_page": target is not None,
            }
        )
    return resolved, unresolved


_SLUG_RE = re.compile(r"^[0-9]+(-[0-9]+)*$")


def _num_sort_key(article_num: str) -> tuple[int, ...]:
    """第3条 before 第241条, 第117条の2の2 between 第117条 and 第118条."""
    return tuple(int(part) for part in article_num.split("_"))


def build_law_articles(
    law_id: str, law_title: str, changes: dict[str, list[dict]], law_full_text: dict, source: dict,
    registry_entries=(),
) -> dict:
    """The shipped shape for one law.

    Takes the whole tree, not just the article index: the section path is read
    from today's text too. See the provenance table in spec §5 -- everything a
    "current" block shows comes from today's fetch or from a gated field, and
    the section path was the last one still coming from the shipped diff.
    """
    index = index_current_articles(law_full_text)
    view = (version_view(law_full_text, source.get("law_revision_id") or "")
            if registry_entries else None)
    pages: dict[str, dict] = {}
    # Removed outright (see resolve_current): no page, but listed, so the
    # shipped-data tests can tell a legitimate absence from a dropped page.
    removed: list[str] = []
    for num, history in changes.items():
        latest = history[0]
        current = resolve_current(index, num, latest["type"])
        if current["status"] == "removed":
            removed.append(num)
            continue
        current_text = "".join(p["text"] for p in current["paragraphs"])
        current_readings = []
        if view is not None and current["status"] == "present":
            body = body_text(current["paragraphs"])
            refuse_unconfirmed(view, law_id, num, body, registry_entries)
            current_readings = staged_readings_for(view, law_id, num, body, registry_entries)

        # The gate. The note and the body must be the same version, and the note
        # must not name a penalty the body no longer carries.
        matched = texts_match(latest["paragraphs_after"], current["paragraphs"])
        safe = summary_is_safe(latest["plain_summary"], current_text)
        is_tombstone = current["status"] in TOMBSTONE_STATUSES
        if is_tombstone:
            # The gate cannot speak here: both sides of the comparison are the
            # tombstone word, so texts_match returns True for a note about an
            # article that no longer exists. An article that is gone has no
            # current description, whatever the note says.
            current_summary = None
        else:
            current_summary = (
                {"text": latest["plain_summary"], "evidence_date": latest["enforcement_date"]}
                if matched and safe and latest["plain_summary"]
                else None
            )

        # What the page may call "the amendment that gave this article its
        # current text" (spec N1-N4). Only a date and a diff id are shipped; the
        # frontend reads the lines from that diff, so a regenerated diff cannot
        # leave a stale copy here.
        # Only a summary that existed and was taken away may be described as
        # withheld; saying so about one that never existed is a false claim.
        summary_withheld = bool(current_readings) and current_summary is not None
        if current_readings:
            # Today's text points at an article today's version lacks: a
            # description written about the article as amended is not about
            # this version (spec: 注記と同じ条の AI 解説).
            current_summary = None

        latest_change = (
            {"diff_id": latest["diff_id"], "enforcement_date": latest["enforcement_date"]}
            if not is_tombstone
            and matched
            and latest["diff_id"] not in SHIPPED_WITH_TABLE_CHANGES
            and not latest["moved"]
            else None
        )

        former = None
        # Keyed on the page being a tombstone, not on the amendment's type: a
        # repeal recorded as "modified" leaves the same page needing the same
        # block, and without it the reader sees 削除 and nothing else.
        if is_tombstone and latest["paragraphs_before"]:
            former = {
                "as_of": latest["date_before"],
                "label": latest.get("title_before") or "",
                "paragraphs": latest["paragraphs_before"],
            }

        pages[num] = {
            **({"current_readings": current_readings} if current_readings else {}),
            **({"current_summary_withheld": "staged_reading"} if summary_withheld else {}),
            "article_num": num,
            "slug": article_slug(num),
            "display_num": display_num(num),
            # Today's ArticleTitle only. Falling back to the diff's
            # title_before would put a past heading into the alias table and
            # reopen the hole spec §5's provenance table closed; an empty label
            # is caught by validate_articles instead.
            "label": current["source_label"],
            "caption": current["caption"],
            # Today's tree, not the diff's: 編章の移動 would otherwise leave the
            # breadcrumb describing a structure the law no longer has.
            #
            # Looked up by the number that resolved, not by `num`: a deleted
            # article is not an Article node today, so find_section_path(tree,
            # "753") returns None while the range it folded into, "753:754",
            # returns 第四編 親族 › 第二章 婚姻 › 第二節 婚姻の効力 (measured
            # 2026-09-22). Using `num` would blank the breadcrumb on exactly the
            # two pages whose breadcrumb matters most.
            "section_path": find_section_path(law_full_text, current["source_article_num"]) or [],
            "current": {
                "status": current["status"],
                "source_article_num": current["source_article_num"],
                "source_label": current["source_label"],
                "paragraphs": current["paragraphs"],
            },
            "current_summary": current_summary,
            "latest_change": latest_change,
            "former": former,
            "changes": [
                {
                    "diff_id": c["diff_id"],
                    "enforcement_date": c["enforcement_date"],
                    "year": c["year"],
                    "type": c["type"],
                    "amendment_law_title": c["amendment_law_title"],
                    # Which side of this amendment the note below describes,
                    # decided on that entry's own text -- see summary_basis().
                    # The card's time label reads this; it must never be
                    # re-derived from `type` on the TypeScript side.
                    "summary_basis": c["summary_basis"],
                    "change_description": "" if _staged_only(c) else c["change_description"],
                    **({"description_withheld": _withheld_reason(c)}
                       if _withheld_reason(c) else {}),
                    # Kept even when it cannot be the current description: on a
                    # history card it is a dated claim, which is true -- but
                    # only if it is true of the version the card is dated to.
                    # 著作権法119's note said the article defines 懲役 one line
                    # under a change_description saying that amendment renamed
                    # 懲役 to 拘禁刑. change_description is the diff's own prose
                    # and stays; the note goes.
                    "plain_summary": "" if _staged_only(c) else _card_summary(c),
                    # Plain text on the card, never links. A reference written
                    # about an older version of this article may point at an
                    # article that has since moved.
                    "cross_references": [
                        {"ref": r.get("ref", ""), "context": r.get("context", "")}
                        for r in ([] if _staged_only(c) else c["cross_references"])
                    ],
                }
                for c in history
            ],
            "related_articles": [],
            # Only a page whose text still matches may show current links. The
            # gate governs the whole "what this article is about" block, not
            # just its prose -- spec §4.
            "_refs": latest["cross_references"] if current_summary else [],
        }

    aliases = build_alias_table(pages)
    unresolved_total = 0
    attempted_total = 0
    for num, page in pages.items():
        refs = page.pop("_refs")
        attempted_total += len(refs)
        page["related_articles"], unresolved = resolve_cross_references(
            refs, aliases, num
        )
        unresolved_total += unresolved

    # A reference's `context` is one line of prose about the TARGET article,
    # written when the note was written. It survives only on positive evidence
    # that the target's text is still that version: the target has a page AND
    # that page kept its own current_summary, i.e. it went through the version
    # gate and passed. Everything else loses the sentence and keeps the link.
    #
    # Two ways it fails. The target has a page that lost its summary:
    # 著作権法121条 links to 122条の2 saying it is about 秘密保持命令違反, while
    # today's 122条の2 is about 帳簿 -- and 122条の2's own page correctly drops
    # that claim. Or the target has no page at all, so nothing ever compared it
    # against today's text: 民法740条's link to 第七百三十一条 asserts
    # 「婚姻できる年齢などの婚姻の要件を定めた条文」 and 第731条 was amended in
    # 2022. An unchecked claim is not a weaker claim; it is the same claim with
    # no evidence, so it gets the same answer.
    by_slug = {page["slug"]: page for page in pages.values()}
    dropped_contexts = 0
    for page in pages.values():
        for ref in page["related_articles"]:
            target = by_slug.get(ref["slug"]) if ref["slug"] else None
            kept = target is not None and target["current_summary"] is not None
            if ref["context"] and not kept:
                ref["context"] = ""
                dropped_contexts += 1
    print(f"  stale link descriptions dropped: {dropped_contexts}")

    # Out of attempted, not just the raw count: a law where every summary was
    # gated away attempts 0 references and would otherwise print the same
    # "0 unresolved" as a perfectly healthy law (measured: 425AC0000000027,
    # 6/6 articles lost their summary). This line is the operator's only
    # feedback during generation.
    print(f"  cross references: {unresolved_total}/{attempted_total} unresolved")

    return {
        "law_id": law_id,
        "law_title": law_title,
        "source": source,
        # Numeric order, not string order. This list is the table of contents on
        # /law/<lawId> and the only crawl path to these pages; sorting slugs as
        # strings puts 刑法第3条 after 第241条.
        "articles": [pages[n] for n in sorted(pages, key=_num_sort_key)],
        "removed_articles": sorted(removed, key=_num_sort_key),
    }


def validate_articles(doc: dict) -> list[str]:
    """Everything that must hold before anything is written."""
    errors = []
    source = doc.get("source") or {}
    for key in ("asof", "fetched_at", "law_revision_id", "amendment_enforcement_date"):
        if not source.get(key):
            errors.append(f"source.{key} is missing")
    if source.get("asof") and source.get("fetched_at"):
        if not source["fetched_at"].startswith(source["asof"]):
            errors.append("source.asof and source.fetched_at are different days")
    if source.get("amendment_enforcement_date") and source.get("asof"):
        if source["amendment_enforcement_date"] > source["asof"]:
            errors.append("source.amendment_enforcement_date is after the asof")

    pages = doc.get("articles") or []
    if not pages:
        errors.append("articles is empty")

    seen = set()
    for page in pages:
        num = page.get("article_num", "?")
        slug = page.get("slug", "")
        if not _SLUG_RE.match(slug):
            errors.append(f"{num}: slug {slug!r} is not in the canonical form")
        if slug in seen:
            errors.append(f"{num}: duplicate slug {slug!r}")
        seen.add(slug)
        try:
            expected_slug = article_slug(num)
        except ValueError as exc:
            # A range-shaped or otherwise malformed article_num should never
            # reach here (collect_changes excludes ranges), so one arriving
            # is itself a condition worth reporting -- not a silent skip.
            # validate_articles must still return a list, never raise.
            errors.append(f"{num}: article_num is not in a form a page can be built from ({exc})")
        else:
            if slug != expected_slug:
                errors.append(f"{num}: slug {slug!r} does not match article_num {num!r}")
        if page.get("current", {}).get("status") not in CURRENT_STATUSES:
            errors.append(f"{num}: unknown current.status")
        text = "".join(p.get("text", "") for p in page.get("current", {}).get("paragraphs", []))
        if not text.strip():
            errors.append(f"{num}: current text is empty")
        if not (page.get("label") or "").strip():
            errors.append(f"{num}: no label in today's text")
        if not page.get("changes"):
            errors.append(f"{num}: no changes")
        readings = page.get("current_readings")
        if readings is not None:
            if page.get("current", {}).get("status") != "present":
                errors.append(f"{num}: current_readings on a page that is not present")
            if not readings or any(not r.get("refs") or not r.get("sentence") for r in readings):
                errors.append(f"{num}: current_readings without refs or sentence")
            if page.get("current_summary") is not None or page.get("related_articles"):
                errors.append(f"{num}: current_readings beside a current summary or links")
        withheld_summary = page.get("current_summary_withheld")
        if withheld_summary is not None and (
                withheld_summary != "staged_reading" or not readings
                or page.get("current_summary") is not None):
            errors.append(f"{num}: current_summary_withheld without current_readings, "
                          "or beside a current summary")
        for change in page.get("changes", []):
            described = bool((change.get("change_description") or "").strip())
            withheld = change.get("description_withheld")
            if withheld not in (None, "table", "staged_reading"):
                errors.append(f"{num}: unknown description_withheld {withheld!r}")
            elif withheld and described:
                errors.append(f"{num}: a change is withheld and described at once")
            elif not withheld and not described:
                errors.append(f"{num}: a change has no description")
            if change.get("summary_basis") not in SUMMARY_BASES:
                errors.append(
                    f"{num}: a change has no summary_basis "
                    f"({change.get('summary_basis')!r})"
                )
        if page.get("current", {}).get("status") in TOMBSTONE_STATUSES:
            former = page.get("former")
            if not former or not former.get("paragraphs"):
                errors.append(f"{num}: a deleted article has no former text")
            if page.get("current_summary") is not None:
                errors.append(f"{num}: a deleted article still carries a current summary")
            if page.get("latest_change") is not None:
                errors.append(f"{num}: a deleted article still carries a latest change")

        # The former block (「今回の改正直前の条文」) and the top history card's
        # 改正直前／改正直後 come from different facts: today's text being a
        # tombstone, and the latest diff's own new text. Disagreement means the
        # shipped diffs are behind today's law, and the page would say 改正直前
        # about a text it does not show. "Latest" is changes[0], the same
        # history[0] build_law_articles took `former` from; the order check is
        # defence in depth for a doc that did not come from there.
        changes = page.get("changes") or []
        dates = [c.get("enforcement_date") for c in changes]
        if not all(isinstance(d, str) and d for d in dates):
            errors.append(f"{num}: a change's enforcement_date is missing or not a string")
        elif dates != sorted(dates, reverse=True):
            errors.append(f"{num}: changes are not newest first")
        latest_change = page.get("latest_change")
        if latest_change is not None and (
            not changes
            or latest_change.get("diff_id") != changes[0].get("diff_id")
            or latest_change.get("enforcement_date") != changes[0].get("enforcement_date")
        ):
            errors.append(f"{num}: the latest change is not the newest change in its history")
        latest_basis = changes[0].get("summary_basis") if changes else None
        # An empty history or a bad basis is already reported above.
        if latest_basis in SUMMARY_BASES:
            has_former = page.get("former") is not None
            if has_former and latest_basis != SUMMARY_BASIS_BEFORE:
                errors.append(
                    f"{num}: the former block is shown but the latest change's note "
                    "is about the text after it"
                )
            elif not has_former and latest_basis == SUMMARY_BASIS_BEFORE:
                errors.append(
                    f"{num}: the latest change's note is about the text before it, "
                    "but no former block is shown"
                )
    return errors


# <lawId>_<YYYY-MM-DD>_<YYYY-MM-DD>.json
_DIFF_NAME = re.compile(r"^([0-9A-Z]+)_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.json$")


def shipped_diff_docs(data_dir: Path) -> dict[str, list[dict]]:
    """law_id -> its shipped diff documents, each tagged with its diff_id."""
    by_law: dict[str, list[dict]] = {}
    for path in sorted(data_dir.glob("*.json")):
        m = _DIFF_NAME.match(path.name)
        if not m:
            continue
        doc = json.loads(path.read_text())
        doc["_diff_id"] = path.stem
        by_law.setdefault(m.group(1), []).append(doc)
    return by_law


def _write_atomic(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(payload)
    os.replace(tmp, path)


# Exit codes (part of the contract -- nothing parses them today, but a caller
# may in future):
#   2 = validation failed
#   3 = the JST date changed mid-run
#   4 = the fetch failed, or the API returned something unusable
#   5 = the invocation or its input is wrong (bad flag, a requested law with no
#       shipped diff, or a full run over an input directory with nothing to
#       build from) -- distinct from 2/3/4, which are all about a request that
#       was well-formed but failed partway through
_KNOWN_FLAGS = {"--all"}


def main():
    raw_args = sys.argv[1:]
    unknown_flags = [a for a in raw_args if a.startswith("-") and a not in _KNOWN_FLAGS]
    if unknown_flags:
        # A silently-dropped flag used to fall through to "no explicit law
        # ids" -- i.e. a full run, which ends by deleting every unrecognised
        # articles/*.json. `--dry-run` must not delete shipped data.
        print(f"error: unrecognized argument(s): {' '.join(unknown_flags)}")
        sys.exit(5)

    args = [a for a in raw_args if not a.startswith("-")]
    explicit_law_ids = bool(args)
    by_law = shipped_diff_docs(FRONTEND_DIR)
    law_ids = args or sorted(by_law)

    if not explicit_law_ids and not law_ids:
        # Nothing in FRONTEND_DIR at all is a broken invocation (wrong path,
        # empty checkout), not an instruction to unpublish every shipped law.
        print(f"error: no shipped diffs found under {FRONTEND_DIR}; refusing to run")
        sys.exit(5)

    today = datetime.datetime.now(JST).date().isoformat()
    # Once per run; build_law_articles stops on a version nobody confirmed.
    registry_entries = load_registry()["entries"]
    built: dict[str, dict] = {}

    for law_id in law_ids:
        docs = by_law.get(law_id)
        if not docs:
            if explicit_law_ids:
                # A requested law with no shipped diff is a failed request,
                # not a skip -- a typo'd law id must not exit 0.
                print(f"error: {law_id}: no shipped diff for this law id")
                sys.exit(5)
            print(f"{law_id}: no shipped diff; skipping")
            continue
        changes = collect_changes(docs, today)
        if not changes:
            # 労働基準法 has only 附則 changes. Nothing to build, nothing wrong.
            print(f"{law_id}: no 本則 change; no file")
            continue
        print(f"{law_id}: fetching today's text ({len(changes)} articles)")
        # There is deliberately no older file to fall back to: falling back is
        # how the text silently goes stale. Exit rather than let the exception
        # out, so a caller can tell "the fetch failed" (4) from "the data is
        # wrong" (2) and "the day changed" (3).
        try:
            document = fetch_law_data(law_id, today)
        except httpx.HTTPError as exc:
            print(f"  error: fetching {law_id} failed: {exc}")
            sys.exit(4)
        law_full_text = document.get("law_full_text")
        if not law_full_text:
            print(f"  error: {law_id}: the API returned no law_full_text for asof {today}")
            sys.exit(4)
        revision = document.get("revision_info") or {}

        fetched_at = datetime.datetime.now(JST).replace(microsecond=0)
        # Midnight between deciding the asof and holding the text. Checked here
        # rather than only before saving, so the run stops at the first law that
        # crossed it -- and so this never reaches validate_articles, which would
        # report it as "asof and fetched_at are different days" (exit 2) and
        # bury the one thing the caller needs to know.
        if fetched_at.date().isoformat() != today:
            print(
                f"The JST date changed during generation ({today} -> "
                f"{fetched_at.date().isoformat()}); not saving."
            )
            sys.exit(3)

        # The law's name as of today, not as of the shipped diff. 情プラ法
        # (413AC0000000137) was renamed: the diffs still say 特定電気通信役務提供者
        # の損害賠償責任の制限…, today's revision_info and the site's own /law page
        # say 特定電気通信による情報の流通によって発生する権利侵害等への対処…. A page
        # headed "現在の条文（取得日時点）" must not carry the pre-rename name.
        law_title = (revision.get("law_title") or "").strip()
        if not law_title:
            print(f"  error: {law_id}: revision_info carries no law_title")
            sys.exit(4)

        source = {
            "asof": today,
            "fetched_at": fetched_at.isoformat(),
            "law_revision_id": revision.get("law_revision_id", ""),
            "amendment_enforcement_date": revision.get("amendment_enforcement_date", ""),
        }
        doc = build_law_articles(law_id, law_title, changes, law_full_text, source,
                                 registry_entries=registry_entries)
        errors = validate_articles(doc)
        if errors:
            for e in errors:
                print(f"  error: {e}")
            sys.exit(2)
        built[law_id] = doc

    # Nothing is published until every requested law has been built and checked.
    if datetime.datetime.now(JST).date().isoformat() != today:
        print(
            f"The JST date changed during generation ({today} -> "
            f"{datetime.datetime.now(JST).date().isoformat()}); not saving."
        )
        sys.exit(3)

    for law_id, doc in built.items():
        payload = json.dumps(doc, ensure_ascii=False, indent=2)
        _write_atomic(DATA_DIR / "articles" / f"{law_id}.json", payload)
        _write_atomic(FRONTEND_DIR / "articles" / f"{law_id}.json", payload)
        print(f"  -> {law_id}: {len(doc['articles'])} articles")

    # A law that drops to zero target articles leaves its previous file behind,
    # and the stale copy keeps shipping pages the diffs no longer support.
    if not args:
        for directory in (DATA_DIR / "articles", FRONTEND_DIR / "articles"):
            if not directory.exists():
                continue
            for path in directory.glob("*.json"):
                if path.stem not in built:
                    print(f"  removing stale {path.name}")
                    path.unlink()


if __name__ == "__main__":
    main()
