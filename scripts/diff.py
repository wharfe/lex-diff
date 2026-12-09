"""Compute structural diff between two versions of a law.

Usage:
    python scripts/diff.py <law_id> <date_before> <date_after>

A pair whose tables changed is written like any other: an article's table is
in its lines as ｜cell｜ rows, and every table change (別表 included) is in
table_changes, which the /diff page renders (#28).

Example:
    python scripts/diff.py 129AC0000000089 2024-03-31 2024-04-01
"""

import sys
import json
from pathlib import Path
from collections import Counter
from difflib import unified_diff

from lawtext import extract_text, walk_tags
from readings import (
    body_text,
    load_registry,
    refuse_unconfirmed,
    staged_readings_for,
    version_view,
)

DATA_DIR = Path(__file__).parent.parent / "data"
RAW_DIR = DATA_DIR / "raw"
DIFF_DIR = DATA_DIR / "diffs"
SHIPPED_DIR = Path(__file__).parent.parent / "frontend" / "public" / "data"


# The 附則 a law was enacted with carries no AmendLawNum; every later block has
# one. Observed across all 34 raw snapshots: exactly one such block per law,
# always first, and AmendLawNum is unique within a law.
ORIGINAL_SUPPL = "原始"

# Suffix for a 附則 block that has no Article children — the block itself is the
# unit, so it needs a key that cannot collide with any Article Num.
SUPPL_BLOCK_BODY = "本文"


def subtree_has(node: dict, tag: str) -> bool:
    """True when `tag` appears anywhere under `node` (node itself excluded)."""
    for child in node.get("children", []) or []:
        if not isinstance(child, dict):
            continue
        if child.get("tag") == tag or subtree_has(child, tag):
            return True
    return False


def suppl_key(amend_law_num: str | None, num: str) -> str:
    """Namespaced key for a 附則 article.

    Keyed by the amending law rather than by position: e-Gov inserts blocks in
    promulgation order, not at the end, so a positional index shifts between
    versions and would turn one 附則 into a spurious deleted + added pair.
    """
    return f"suppl_{amend_law_num or ORIGINAL_SUPPL}_{num}"


def index_by_num(articles: list[dict]) -> dict[str, dict]:
    """Map article number -> article, refusing to let a duplicate win silently.

    This is the shape of issue #10 itself: a dict comprehension over articles
    keyed by Num let 附則第一条 overwrite 本則第一条, and the loss was invisible
    because the output still looked like a valid diff. The namespacing above
    makes a collision unlikely, not impossible — two SupplProvision blocks can
    still carry the same AmendLawNum, and a missing AmendLawNum falls back to
    the same ORIGINAL_SUPPL bucket. Fail loudly instead of dropping a 条文.
    """
    by_num: dict[str, dict] = {}
    for a in articles:
        num = a["num"]
        if not num:
            raise ValueError(f"article with empty Num: {a.get('title')!r}")
        if num in by_num:
            raise ValueError(
                f"duplicate article key {num!r} — one of these would be dropped: "
                f"{by_num[num].get('title')!r} vs {a.get('title')!r}"
            )
        by_num[num] = a
    return by_num


def find_articles(
    node: dict | str,
    in_suppl: bool = False,
    amend_law_num: str | None = None,
) -> list[dict]:
    """Find all Article nodes and return structured data.

    Articles inside SupplProvision (附則) are kept in a separate number space:
    e-Gov numbers them 1, 2, 3... independently of the main provisions, so a
    flat map keyed by Num lets 附則第一条 silently overwrite 本則第一条.
    """
    if isinstance(node, str):
        return []
    tag = node.get("tag", "")
    attr = node.get("attr", {})
    results = []

    if tag == "SupplProvision":
        in_suppl = True
        amend_law_num = attr.get("AmendLawNum")
        # About a third of 附則 blocks have no Article at all — just a label and
        # bare Paragraphs (558 of 1809 blocks across the 34 raw snapshots).
        # Collecting only Article nodes dropped those blocks entirely, so an
        # amendment that changed nothing else went out as an empty diff.
        # The whole block becomes one entry; its paragraphs are its body.
        #
        # The test is over the whole subtree, not the direct children: the law
        # XML schema allows SupplProvision > Chapter > Article, and a
        # direct-child test would send such a block down the article-less path
        # and drop every 条 in it. No snapshot has that shape today, which is
        # exactly why it has to be handled structurally rather than observed.
        # Paragraphs that are not inside an Article are collected either way.
        # The law XML schema allows Article and Paragraph as siblings under
        # SupplProvision; treating "has an Article" as "is entirely Articles"
        # dropped the bare 項 (施行期日 and the like) of such a block. No
        # snapshot has that shape today — which is exactly why round 2's
        # identical assumption survived until a reviewer pointed at the schema.
        if True:
            label = ""
            paragraphs = []
            holds_table = False
            for child in walk_tags(node, {"SupplProvisionLabel", "Paragraph"},
                                   stop_at={"Article"}):
                if child.get("tag") == "SupplProvisionLabel":
                    label = label or extract_text(child).strip()
                else:
                    paragraphs.append({
                        "num": child.get("attr", {}).get("Num", ""),
                        "text": format_paragraph(child, tables=TABLE_ROWS),
                    })
                    # The same Paragraphs as the body, nested ones included.
                    holds_table = holds_table or subtree_has(child, "TableStruct")
            if paragraphs:
                title = label or "附則"
                if subtree_has(node, "Article"):
                    # The block also has 条; name this entry for what it is so
                    # it cannot be mistaken for the whole 附則.
                    title = f"{title}（条以外の項）"
                if amend_law_num:
                    title = f"{title}（{amend_law_num}）"
                results.append({
                    "num": suppl_key(amend_law_num, SUPPL_BLOCK_BODY),
                    "title": title,
                    "paragraphs": paragraphs,
                    "is_suppl": True,
                    "amend_law_num": amend_law_num,
                    "holds_table": holds_table,
                })
            if not subtree_has(node, "Article"):
                return results

    if tag == "Article":
        num = attr.get("Num", "")
        title = ""
        paragraphs = []

        for child in node.get("children", []):
            if isinstance(child, str):
                continue
            child_tag = child.get("tag", "")
            if child_tag == "ArticleTitle":
                title = extract_text(child).strip()
            elif child_tag == "ArticleCaption":
                caption = extract_text(child).strip()
                if caption:
                    title = f"{title} {caption}".strip()
            elif child_tag == "Paragraph":
                para_num = child.get("attr", {}).get("Num", "")
                para_text = format_paragraph(child, tables=TABLE_ROWS)
                paragraphs.append({"num": para_num, "text": para_text})

        results.append({
            "num": suppl_key(amend_law_num, num) if in_suppl else num,
            "title": title,
            "paragraphs": paragraphs,
            "is_suppl": in_suppl,
            "amend_law_num": amend_law_num,
            "holds_table": subtree_has(node, "TableStruct"),
        })

    for child in node.get("children", []):
        if isinstance(child, dict):
            results.extend(find_articles(child, in_suppl, amend_law_num))

    return results


# How format_paragraph renders a TableStruct. The default stays the marker:
# articles.py renders today's text with it and its version gate fails closed on
# that marker (LOSSY_TABLE_MARKER there). diff.py's own articles use the rows,
# so a changed cell is a -/+ line of its article (#54).
TABLE_MARKER = "marker"
TABLE_ROWS = "rows"


def format_table(node: dict) -> list[str]:
    """A TableStruct as lines: its title, one ｜cell｜cell｜ line per row, remarks.

    Cell text keeps its own spacing (it is for reading); the cell comparison in
    table_changes removes whitespace instead.
    """
    lines = []
    for child in walk_tags(node, {"TableStructTitle", "TableRow", "TableHeaderRow", "Remarks"}):
        tag = child.get("tag")
        if tag in ("TableRow", "TableHeaderRow"):
            cells = [
                extract_text(c).strip()
                for c in child.get("children", [])
                if isinstance(c, dict) and c.get("tag") in TABLE_CELL_TAGS
            ]
            lines.append("｜" + "｜".join(cells) + "｜")
        else:
            text = extract_text(child).strip()
            if text:
                lines.append(text)
    return lines


def format_paragraph(node: dict, tables: str = TABLE_MARKER) -> str:
    """Format a Paragraph node into readable text."""
    parts = []
    for child in node.get("children", []):
        if isinstance(child, str):
            parts.append(child)
            continue
        tag = child.get("tag", "")
        if tag == "ParagraphNum":
            continue  # Skip paragraph numbers in text
        if tag == "ParagraphSentence":
            parts.append(extract_text(child).strip())
        elif tag == "Item":
            item_text = format_item(child, indent=1, tables=tables)
            parts.append(item_text)
        elif tag == "TableStruct":
            if tables == TABLE_ROWS:
                parts.extend(format_table(child))
            else:
                parts.append("[表]")
        else:
            text = extract_text(child).strip()
            if text:
                parts.append(text)
    return "\n".join(parts)


def format_item(node: dict, indent: int = 1, tables: str = TABLE_MARKER) -> str:
    """Format an Item node with proper indentation."""
    prefix = "　" * indent
    parts = []
    for child in node.get("children", []):
        if isinstance(child, str):
            parts.append(child)
            continue
        tag = child.get("tag", "")
        if tag in ("ItemTitle", "ItemSentence"):
            parts.append(prefix + extract_text(child).strip())
        elif tag.startswith("Subitem"):
            parts.append(format_item(child, indent + 1, tables))
        elif tag == "TableStruct" and tables == TABLE_ROWS:
            parts.extend(prefix + line for line in format_table(child))
        else:
            text = extract_text(child).strip()
            if text:
                parts.append(prefix + text)
    return "\n".join(parts)


def article_to_lines(article: dict) -> list[str]:
    """Convert an article to lines for diff comparison."""
    lines = [article["title"]]
    for para in article["paragraphs"]:
        for line in para["text"].split("\n"):
            if line.strip():
                lines.append(line)
    return lines


def compute_diff(before_articles: list[dict], after_articles: list[dict]) -> list[dict]:
    """Compute article-level diff between two versions."""
    before_map = index_by_num(before_articles)
    after_map = index_by_num(after_articles)

    all_nums = []
    seen = set()
    for a in before_articles:
        if a["num"] not in seen:
            all_nums.append(a["num"])
            seen.add(a["num"])
    for a in after_articles:
        if a["num"] not in seen:
            all_nums.append(a["num"])
            seen.add(a["num"])

    diffs = []

    for num in all_nums:
        old = before_map.get(num)
        new = after_map.get(num)

        if old and new:
            old_lines = article_to_lines(old)
            new_lines = article_to_lines(new)
            if old_lines == new_lines:
                continue  # No change

            diff_lines = list(unified_diff(
                old_lines, new_lines,
                fromfile=f"旧 {old['title']}",
                tofile=f"新 {new['title']}",
                lineterm="",
            ))

            diffs.append({
                "type": "modified",
                "article_num": num,
                "title_before": old["title"],
                "title_after": new["title"],
                "lines_before": old_lines,
                "lines_after": new_lines,
                "diff": diff_lines,
                "paragraphs_before": old["paragraphs"],
                "paragraphs_after": new["paragraphs"],
                "is_suppl": new.get("is_suppl", False),
                "amend_law_num": new.get("amend_law_num"),
            })

        elif old and not new:
            diffs.append({
                "type": "deleted",
                "article_num": num,
                "title_before": old["title"],
                "title_after": None,
                "lines_before": article_to_lines(old),
                "lines_after": [],
                "diff": [f"-{line}" for line in article_to_lines(old)],
                "paragraphs_before": old["paragraphs"],
                "paragraphs_after": [],
                "is_suppl": old.get("is_suppl", False),
                "amend_law_num": old.get("amend_law_num"),
            })

        elif not old and new:
            diffs.append({
                "type": "added",
                "article_num": num,
                "title_before": None,
                "title_after": new["title"],
                "lines_before": [],
                "lines_after": article_to_lines(new),
                "diff": [f"+{line}" for line in article_to_lines(new)],
                "paragraphs_before": [],
                "paragraphs_after": new["paragraphs"],
                "is_suppl": new.get("is_suppl", False),
                "amend_law_num": new.get("amend_law_num"),
            })

    for entry in diffs:
        _mark_flattened_table(entry, before_map.get(entry["article_num"]),
                              after_map.get(entry["article_num"]))
    return diffs


def _shows_table(lines: list[str]) -> bool:
    return any("｜" in l or "[表]" in l for l in lines)


def _mark_flattened_table(entry: dict, old: dict | None, new: dict | None) -> None:
    """Say on the entry that it holds a table its lines do not show (#56).

    A TableStruct outside a Paragraph or Item (under a StyleStruct, List …)
    is written as run-together text, so table_entry_keys could not tell from
    the lines. Written only then, so every entry whose rows already show the
    table -- every one shipped so far -- rebuilds byte-identical.
    """
    holds = any(a and a.get("holds_table") for a in (old, new))
    if holds and not _shows_table(entry["lines_before"] + entry["lines_after"]):
        entry["holds_table"] = True


def find_section_path(node: dict | str, article_num: str, path: list[str] | None = None) -> list[str] | None:
    """Find the section path (Part > Chapter > Section) for an article."""
    if path is None:
        path = []
    if isinstance(node, str):
        return None
    tag = node.get("tag", "")

    section_tags = {
        "Part": "PartTitle",
        "Chapter": "ChapterTitle",
        "Section": "SectionTitle",
        "Subsection": "SubsectionTitle",
    }

    # 附則 has its own numbering; never resolve a 本則 path from inside it
    if tag == "SupplProvision":
        return None

    current_path = path
    if tag in section_tags:
        title_tag = section_tags[tag]
        title = ""
        for c in node.get("children", []):
            if isinstance(c, dict) and c.get("tag") == title_tag:
                title = extract_text(c).strip()
        current_path = path + [title]

    if tag == "Article" and node.get("attr", {}).get("Num") == article_num:
        return current_path

    for c in node.get("children", []):
        if isinstance(c, dict):
            result = find_section_path(c, article_num, current_path)
            if result is not None:
                return result

    return None


def compute_stats(diffs: list[dict]) -> dict:
    """Change counts, with 本則 and 附則 kept apart.

    `added` / `modified` / `deleted` count 本則 only — the same numbers the site
    shows (frontend/lib/data.ts mainChangeCounts). They used to fold 附則 in,
    which made the published JSON claim "2 条が変更" for 労働基準法 2024 when the
    main text was untouched: e-Gov numbers each amending law's 附則 from 1
    independently, so they are a different axis, not more of the same articles.
    `suppl` carries how many 附則 entries there are; a per-type breakdown of
    them is deliberately not published — nothing reads it, and it is derivable
    from `diffs`, so it would be public surface with no reader.
    """
    main = [d for d in diffs if not d.get("is_suppl")]
    suppl = [d for d in diffs if d.get("is_suppl")]

    def count(entries: list[dict], type_: str) -> int:
        return sum(1 for d in entries if d["type"] == type_)

    return {
        "added": count(main, "added"),
        "modified": count(main, "modified"),
        "deleted": count(main, "deleted"),
        "main": len(main),
        "suppl": len(suppl),
    }


# Wrote a table-changed pair before that became the default (#54). Still
# accepted so an old command line does not fail; it changes nothing (#28).
INCLUDE_TABLES_FLAG = "--include-tables"


# Diffs shipped without the table change they contain: no AI prose may treat
# them as the whole of their amendment. Empty since #56 republished the two
# that were (335AC0000000105_2026-03-31_2026-04-01 and
# 415AC0000000057_2025-03-31_2025-04-01) with their table_changes, checked
# against houritsu (scripts/check_tables_houritsu.py). Kept, not deleted, so
# a diff found in the same state again has a place to be named.
SHIPPED_WITH_TABLE_CHANGES: frozenset[str] = frozenset()


def table_entry_keys(doc: dict) -> set[str]:
    """Entries of a diff with table changes that get no AI note (#56).

    An entry is one when any line carries a table row or the [表] marker --
    anywhere in the line, since a table inside an item is indented with 　 --
    in any diff: an unchanged table is still written as rows that lost their
    merged cells. Or when table_changes names it: a table under a List is
    written as plain text, so its lines alone would miss it. annotate.py,
    articles.py and the shipped-data checks all decide through this function.
    """
    locations = {c.get("location") for c in doc.get("table_changes") or []}
    keys = set()
    for e in doc.get("diffs", []):
        lines = (e.get("lines_before") or []) + (e.get("lines_after") or [])
        if (e["article_num"] in locations or e.get("holds_table")
                or _shows_table(lines)):
            keys.add(e["article_num"])
    return keys


def tables_changed(before_tree: dict, after_tree: dict) -> bool:
    """Whether any table differs between the two texts, by its text alone.

    compute_diff only sees the tables inside articles, never 別表 (Appdx*), so
    a diff's article lines alone are not the whole of such a revision; its
    table_changes are. Callers that ground prose in article lines (explainer)
    and pending.py, which publishes no table_changes view, still skip it.
    True whenever compute_table_changes lists anything — a table that moves
    to another article, unchanged, is a change there — and also when the
    law's sequence of tables differs, so the withholding is never looser than
    what table_changes would publish. Attributes are ignored: e-Gov
    drops AppdxTable Num="1" between snapshots with no change in content. The
    row and cell structure is kept: joining the text alone reads
    ["A", "BC"] -> ["AB", "C"] as no change.
    """
    def tables(tree):
        return [_without_attrs(n) for n in _outermost_tables(tree)]
    if tables(before_tree) != tables(after_tree):
        return True
    return bool(compute_table_changes(before_tree, after_tree))


def _without_attrs(node):
    if not isinstance(node, dict):
        return node
    return [node.get("tag"), [_without_attrs(c) for c in node.get("children", [])]]


def _outermost_tables(node) -> list[dict]:
    if not isinstance(node, dict):
        return []
    tag = str(node.get("tag", ""))
    if tag in ("TableStruct", "Table") or "Appdx" in tag:
        return [node]
    found = []
    for child in node.get("children", []):
        found.extend(_outermost_tables(child))
    return found


# Rendered in rows; only TableColumn is a cell of table_changes (below).
TABLE_CELL_TAGS = ("TableColumn", "TableHeaderColumn")


def table_cells(node: dict) -> list[str]:
    """Each cell's text with every whitespace removed, in document order.

    The unit #28's houritsu cross-check measured (TableColumn text, spaces
    dropped), so #55 can compare table_changes against houritsu as is. A
    header (TableHeaderColumn) is not a cell here; a change to one still
    yields an entry, and its `diff` shows it.
    """
    return ["".join(extract_text(c).split()) for c in walk_tags(node, {"TableColumn"})]


def _tables_by_location(node, ctx: dict, out: dict) -> None:
    """location -> {kind, title, is_suppl, tables} over the outermost tables.

    A location is the article (keyed as find_articles keys it), the 附則
    block, or "appdx": every 別表 of the 本則 together, and those of one
    amending law's 附則 together. 別表 are not told apart: a title is what an
    amendment renumbers (a new 別表第二 makes the old one 第三), and pairing
    them by title or by shared cells was tried and mis-paired in two review
    rounds (#54) — similar 別表 swapped, one location reported twice. Pooled,
    the cell lists are exact, the same law-wide unit #28 measured; which 別表
    a line belongs to is in the `diff`, where each title is a line. Several
    tables in one article are pooled the same way.
    """
    if not isinstance(node, dict):
        return
    tag = str(node.get("tag", ""))
    attr = node.get("attr", {}) or {}

    def key(local: str) -> str:
        return suppl_key(ctx["amend"], local) if ctx["in_suppl"] else local

    if tag == "SupplProvision":
        amend = attr.get("AmendLawNum")
        label = next((extract_text(c).strip() for c in node.get("children", [])
                      if isinstance(c, dict) and c.get("tag") == "SupplProvisionLabel"), "")
        ctx = {"in_suppl": True, "amend": amend}
        ctx.update(location=key(SUPPL_BLOCK_BODY), kind="provision",
                   title=f"{label or '附則'}（{amend}）" if amend else (label or "附則"))
    elif tag == "Article":
        title = next((extract_text(c).strip() for c in node.get("children", [])
                      if isinstance(c, dict) and c.get("tag") == "ArticleTitle"), "")
        ctx = {**ctx, "location": key(attr.get("Num", "")), "kind": "article", "title": title}
    elif "Appdx" in tag:
        entry = out.setdefault(key("appdx"), {"kind": "appdx", "title": "別表",
                                              "is_suppl": ctx["in_suppl"], "tables": []})
        entry["tables"].append(node)
        return

    if tag in ("TableStruct", "Table"):
        entry = out.setdefault(ctx["location"], {"kind": ctx["kind"], "title": ctx["title"],
                                                 "is_suppl": ctx["in_suppl"], "tables": []})
        entry["tables"].append(node)
        return

    for child in node.get("children", []) or []:
        _tables_by_location(child, ctx, out)


def tables_by_location(tree: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    _tables_by_location(tree, {"in_suppl": False, "amend": None, "location": "main",
                               "kind": "provision", "title": "本文"}, out)
    return out


def table_lines(node) -> list[str]:
    """Any table-like subtree as reading lines, for the -/+ view of table_changes.

    Rows become ｜cell｜cell｜ lines; an Item is its title and sentence on one
    line; every other leaf is a line of its own. Not every 別表 is cells —
    公益通報者保護法's is a list of Items, so a wording change in it moves no
    cell at all, and only these lines show it.
    """
    if not isinstance(node, dict):
        return []
    tag = str(node.get("tag", ""))
    children = [c for c in node.get("children", []) or [] if isinstance(c, dict)]
    if tag in ("TableRow", "TableHeaderRow"):
        return ["｜" + "｜".join(extract_text(c).strip() for c in children
                                 if c.get("tag") in TABLE_CELL_TAGS) + "｜"]
    if tag == "Item" or tag.startswith("Subitem"):
        head = [c for c in children if str(c.get("tag", "")).endswith(("Title", "Sentence"))]
        rest = [c for c in children if c not in head]
        line = "　".join(t for t in (extract_text(c).strip() for c in head) if t)
        return ([line] if line else []) + [l for c in rest for l in table_lines(c)]
    # Mixed content (text beside a Ruby, say) is one line: recursing into the
    # element children alone would drop the text between them.
    has_text = any(isinstance(c, str) and c.strip() for c in node.get("children", []) or [])
    if not children or has_text:
        text = extract_text(node).strip()
        return [text] if text else []
    return [l for c in children for l in table_lines(c)]


def _multiset_minus(xs: list[str], ys: list[str]) -> list[str]:
    """xs without ys, multiplicity kept, in xs's order."""
    remaining = Counter(ys)
    result = []
    for x in xs:
        if remaining[x]:
            remaining[x] -= 1
        else:
            result.append(x)
    return result


def compute_table_changes(before_tree: dict, after_tree: dict) -> list[dict]:
    """Every location whose tables differ, with the cells added and removed.

    Whether a location changed is judged on the whole table without attributes
    (the same rule as tables_changed), so a change outside the cells — a title,
    remarks, the Items of a list-style 別表 — still yields an entry, possibly
    with both cell lists empty; its `diff` (table_lines, unified) shows what
    moved. The cell lists are multiset differences.
    """
    before = tables_by_location(before_tree)
    after = tables_by_location(after_tree)
    changes = []
    for location in [*before, *(k for k in after if k not in before)]:
        old = before.get(location)
        new = after.get(location)
        old_tables = old["tables"] if old else []
        new_tables = new["tables"] if new else []
        if [_without_attrs(t) for t in old_tables] == [_without_attrs(t) for t in new_tables]:
            continue
        old_cells = [c for t in old_tables for c in table_cells(t)]
        new_cells = [c for t in new_tables for c in table_cells(t)]
        meta = new or old
        old_lines = [l for t in old_tables for l in table_lines(t)]
        new_lines = [l for t in new_tables for l in table_lines(t)]
        changes.append({
            "location": location,
            "kind": meta["kind"],
            "title": meta["title"],
            "is_suppl": meta["is_suppl"],
            "cells_added": _multiset_minus(new_cells, old_cells),
            "cells_removed": _multiset_minus(old_cells, new_cells),
            "diff": list(unified_diff(
                old_lines, new_lines,
                fromfile=f"旧 {meta['title']}", tofile=f"新 {meta['title']}", lineterm="",
            )),
        })
    return changes


def amendment_titles_on(
    revisions: list[dict], date: str, own_title: str, own_revision_id: str | None = None
) -> list[str]:
    """Every amending law that takes effect on `date`, the snapshot's own first.

    The asof snapshot names one amendment, but e-Gov can enforce several on the
    same day (刑法 2025-06-01: the 拘禁刑 merger and a 刑事訴訟法 amendment),
    and a diff between the day before and that day carries all their changes
    with no way to tell them apart. Naming only one would credit it with all.

    One entry per revision, not per title: two different laws can share a
    title on the same day (著作権法 2020-04-28), so a repeated title is kept.
    """
    titles = [own_title] if own_title else []
    own_seen = False
    for rev in revisions:
        title = rev.get("amendment_law_title")
        if rev.get("amendment_enforcement_date") != date or not title:
            continue
        is_own = (
            rev.get("law_revision_id") == own_revision_id
            if own_revision_id
            else title == own_title and not own_seen
        )
        if is_own and not own_seen:
            own_seen = True
            continue
        titles.append(title)
    return titles


def build_diff_document(
    law_id: str,
    date_before: str,
    date_after: str,
    before_data: dict,
    after_data: dict,
    revisions: list[dict],
    registry_entries=(),
) -> dict:
    """The published diff JSON for one pair of snapshots, with no I/O.

    registry_entries are staged_readings.json's entries; the caller loads them
    so that this stays free of I/O. Each 本則 entry that is in the after
    snapshot gets the readings that hold for that snapshot (readings.py).

    Refusals that delete files (a table changed, nothing changed) stay with the
    caller, which owns the files; this only assembles. Raises ValueError when a
    key collides (compute_diff) or the revision list does not name the after
    snapshot's revision — without it, same-day amendments cannot be counted.
    """
    law_title = before_data["revision_info"]["law_title"]
    before_revision = before_data["revision_info"]
    after_revision = after_data["revision_info"]
    diffs = compute_diff(
        find_articles(before_data["law_full_text"]),
        find_articles(after_data["law_full_text"]),
    )
    own_id = after_revision.get("law_revision_id")
    if not own_id or not any(r.get("law_revision_id") == own_id for r in revisions):
        raise ValueError(f"the revision list does not list revision {own_id!r}")
    titles = amendment_titles_on(
        revisions,
        date_after,
        after_revision.get("amendment_law_title") or "",
        after_revision.get("law_revision_id"),
    )

    # Add section paths
    for d in diffs:
        if d.get("is_suppl"):
            d["section_path"] = []
            continue
        num = d["article_num"]
        source = after_data if d["type"] != "deleted" else before_data
        section_path = find_section_path(source["law_full_text"], num)
        d["section_path"] = section_path or []

    if registry_entries:
        view = version_view(after_data["law_full_text"], own_id)
        for d in diffs:
            if d.get("is_suppl") or d["type"] == "deleted":
                continue
            body = body_text(d.get("paragraphs_after") or [])
            refuse_unconfirmed(view, law_id, d["article_num"], body, registry_entries)
            found = staged_readings_for(view, law_id, d["article_num"], body,
                                        registry_entries)
            if found:
                d["staged_readings"] = found

    # Build output
    stats = compute_stats(diffs)
    table_changes = compute_table_changes(
        before_data["law_full_text"], after_data["law_full_text"]
    )

    output = {
        "law_id": law_id,
        "law_title": law_title,
        "date_before": date_before,
        "date_after": date_after,
        "revision_before": {
            "law_revision_id": before_revision.get("law_revision_id"),
            "amendment_law_title": before_revision.get("amendment_law_title"),
            "amendment_enforcement_date": before_revision.get("amendment_enforcement_date"),
        },
        "revision_after": {
            "law_revision_id": after_revision.get("law_revision_id"),
            # Every display reads this one field, so a same-day diff names
            # all its laws here; amendment_law_titles keeps them separate.
            "amendment_law_title": "／".join(titles) or after_revision.get("amendment_law_title"),
            "amendment_enforcement_date": after_revision.get("amendment_enforcement_date"),
        },
        "stats": stats,
        "diffs": diffs,
    }
    if len(titles) > 1:
        output["revision_after"]["amendment_law_titles"] = titles
    # Only when there is one: pending.py --check compares rebuilt documents to
    # shipped ones, none of which carry the key.
    if table_changes:
        output["table_changes"] = table_changes

    return output


def main():
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    unknown = [f for f in flags if f != INCLUDE_TABLES_FLAG]
    if len(args) != 3 or unknown:
        print(__doc__)
        sys.exit(1)

    law_id, date_before, date_after = args

    before_path = RAW_DIR / f"{law_id}_{date_before}.json"
    after_path = RAW_DIR / f"{law_id}_{date_after}.json"

    if not before_path.exists() or not after_path.exists():
        print(f"Error: Run fetch.py first to download law data.")
        sys.exit(1)

    before_data = json.loads(before_path.read_text())
    after_data = json.loads(after_path.read_text())

    # Extract metadata
    law_title = before_data["revision_info"]["law_title"]
    before_revision = before_data["revision_info"]
    after_revision = after_data["revision_info"]

    print(f"Law: {law_title}")
    print(f"Before: {before_revision.get('amendment_law_title', 'original')} ({date_before})")
    print(f"After:  {after_revision.get('amendment_law_title', 'original')} ({date_after})")

    # Extract articles
    before_articles = find_articles(before_data["law_full_text"])
    after_articles = find_articles(after_data["law_full_text"])
    print(f"Articles: {len(before_articles)} -> {len(after_articles)}")

    # Compute diff. A key collision means one 条文 would be silently dropped —
    # the shape of issue #10 — so it stops this law rather than shipping a diff
    # with a hole in it. It is deliberately fatal for this law only: the caller
    # loops over laws, and the message names the colliding key.
    try:
        diffs = compute_diff(before_articles, after_articles)
    except ValueError as e:
        print(f"Error: {law_id} {date_before}->{date_after}: {e}")
        sys.exit(1)
    print(f"Changed articles: {len(diffs)}")
    out_path = DIFF_DIR / f"{law_id}_{date_before}_{date_after}.json"
    # A table change is written, not withheld (#28): the /diff page renders
    # table_changes. A 別表-only amendment changes no article, so diffs is
    # empty while table_changes is not; that is a change, not "no changes".
    if not diffs and not compute_table_changes(
        before_data["law_full_text"], after_data["law_full_text"]
    ):
        # Nothing to show or to ground a summary in: no diff page, and the
        # timeline leaves the revision unlinked.
        # A stale file from an earlier run must not survive. Only data/diffs
        # is touched: unpublishing a shipped page is a human call.
        out_path.unlink(missing_ok=True)
        shipped = SHIPPED_DIR / out_path.name
        if shipped.exists():
            # A published page for a pair that now has no changes would go on
            # showing changes that do not exist; removing it is a human call.
            print(f"Error: {shipped} is published but this pair now has no changes.")
            sys.exit(1)
        print("No article changes — no diff written.")
        return

    # fetch.py writes this in the same run as the snapshots.
    rev_path = RAW_DIR / f"{law_id}_revisions.json"
    if not rev_path.exists():
        print(f"Error: {rev_path} missing. Run fetch.py first.")
        sys.exit(1)
    revisions = json.loads(rev_path.read_text()).get("revisions", [])
    own_id = after_revision.get("law_revision_id")
    if not own_id or not any(r.get("law_revision_id") == own_id for r in revisions):
        # Without this revision in the list we cannot tell whether other laws
        # took effect the same day, and "cannot tell" must not read as "one".
        print(f"Error: {rev_path} does not list revision {own_id!r}. Re-run fetch.py.")
        sys.exit(1)
    output = build_diff_document(
        law_id, date_before, date_after, before_data, after_data, revisions,
        registry_entries=load_registry()["entries"],
    )
    stats = output["stats"]

    DIFF_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2))
    print(f"\nOutput: {out_path}")
    print(
        f"Stats (本則): +{stats['added']} added, ~{stats['modified']} modified, "
        f"-{stats['deleted']} deleted / 附則: {stats['suppl']}"
    )
    for t in output.get("table_changes", []):
        print(f"Table {t['location']}: +{len(t['cells_added'])} / -{len(t['cells_removed'])} cells")


if __name__ == "__main__":
    main()
