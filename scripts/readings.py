"""Staged-enforcement readings: notes on text that points at an article its own
version does not have yet (docs/staged-readings/spec.md, #31).

When an amending law takes effect in stages, a 本則 article can, for a while,
cite an article that a later stage adds. The amending law's 附則 says how to
read it in the meantime (「…中「X」とあるのは「Y」とする」); e-Gov's text does not
apply that reading, so neither do we. A person confirms each case and registers
it in staged_readings.json; this module only checks, per version, that the
registered facts hold there:

  1. the version's law_revision_id was confirmed by a person,
  2. every X occurs in the text we ship,
  3. every referenced article / paragraph is absent from that version,
  4. the 附則 sentence is there, word for word.

Anything else yields no note. No dates are computed or written.

Import rule: only lawtext at module level. articles imports diff, and diff
imports this module, so articles is imported inside the functions that need it.
"""

import json
import re
import sys
from pathlib import Path

from lawtext import extract_text, walk_tags

ROOT = Path(__file__).parent.parent
REGISTRY_PATH = Path(__file__).parent / "staged_readings.json"
FRONTEND_DIR = ROOT / "frontend" / "public" / "data"

KINDS = ("article", "paragraph")
ENTRY_KEYS = ("law_id", "article_num", "xs", "refs", "suppl", "sentence",
              "law_revision_ids", "confirmed_on")
REJECTED_KEYS = ("law_id", "amend_law_num", "kind", "num", "x", "reason")

# ------------------------------------------------------------------ numerals

_DIGITS = {c: i for i, c in enumerate("〇一二三四五六七八九")}
_UNITS = {"十": 10, "百": 100, "千": 1000}
_KANJI_NUM = "[〇一二三四五六七八九十百千]+"


def kanji_to_int(text: str) -> int | None:
    """二十八 / 百八十六 (with units) or 三〇 / 二四 (positional)."""
    if not text or any(c not in _DIGITS and c not in _UNITS for c in text):
        return None
    if not any(c in _UNITS for c in text):
        return int("".join(str(_DIGITS[c]) for c in text))
    total, digit = 0, None
    for c in text:
        if c in _UNITS:
            total += (1 if digit is None else digit) * _UNITS[c]
            digit = None
        else:
            if digit is not None:
                return None  # two digits in a row inside a unit numeral
            digit = _DIGITS[c]
    return total + (digit or 0)


def int_to_kanji(n: int) -> str:
    """186 -> 百八十六, the way article numbers are written."""
    if n == 0:
        return "〇"
    out = ""
    for value, unit in ((1000, "千"), (100, "百"), (10, "十")):
        q, n = divmod(n, value)
        if q:
            out += ("" if q == 1 else "〇一二三四五六七八九"[q]) + unit
    if n:
        out += "〇一二三四五六七八九"[n]
    return out


def article_title(article_num: str) -> str:
    """69_4 -> 第六十九条の四."""
    head, *branches = article_num.split("_")
    return f"第{int_to_kanji(int(head))}条" + "".join(f"の{int_to_kanji(int(b))}" for b in branches)


_REF_LABEL = re.compile(rf"^第({_KANJI_NUM})条((?:の{_KANJI_NUM})*)(?:第({_KANJI_NUM})項)?$")


def parse_ref_label(label: str) -> tuple[str, int | None] | None:
    """第二十七条の四第二項 -> ("27_4", 2). None for anything else."""
    m = _REF_LABEL.match(label)
    if not m:
        return None
    nums = [kanji_to_int(m.group(1))] + [kanji_to_int(b) for b in m.group(2).split("の")[1:]]
    if any(n is None for n in nums):
        return None
    para = kanji_to_int(m.group(3)) if m.group(3) else None
    if m.group(3) and para is None:
        return None
    return "_".join(str(n) for n in nums), para


_LAW_NUM = re.compile(rf"^(明治|大正|昭和|平成|令和)(元|{_KANJI_NUM})年.*?法律第({_KANJI_NUM})号$")


def law_num_label(amend_law_num: str) -> str | None:
    """令和八年六月五日法律第三〇号 -> 令和8年法律第30号. None if not a 法律."""
    m = _LAW_NUM.match(amend_law_num or "")
    if not m:
        return None
    year = 1 if m.group(2) == "元" else kanji_to_int(m.group(2))
    number = kanji_to_int(m.group(3))
    if not year or not number:
        return None
    return f"{m.group(1)}{year}年法律第{number}号"


# ------------------------------------------------------------------ the version


def _suppl_key(amend_law_num: str, kind: str, num: str) -> str:
    return f"{amend_law_num}|{kind}|{num}"


def _sentences(node: dict) -> list[str]:
    return [extract_text(s) for s in walk_tags(node, {"Sentence"})]


def version_view(law_full_text: dict, law_revision_id: str) -> dict:
    """What the four conditions read from one version, and nothing else."""
    from articles import (  # noqa: PLC0415 - see the import rule above
        _body_is_only_deleted,
        extract_article_body,
        index_current_articles,
        is_range_num,
    )

    articles: dict[str, dict] = {}
    range_keys: list[str] = []
    for num, node in index_current_articles(law_full_text).items():
        if is_range_num(num):
            range_keys.append(num)
            continue
        body = extract_article_body(node)
        paragraphs = []
        for p in body["paragraphs"]:
            n = kanji_to_int(p["num"]) if not p["num"].isdigit() else int(p["num"])
            if n is not None:
                paragraphs.append(n)
        articles[num] = {"paragraphs": paragraphs, "tombstone": _body_is_only_deleted(body)}

    suppl: dict[str, list[str]] = {}
    for block in walk_tags(law_full_text, {"SupplProvision"}):
        aln = (block.get("attr") or {}).get("AmendLawNum") or ""
        for art in walk_tags(block, {"Article"}):
            num = (art.get("attr") or {}).get("Num") or ""
            suppl.setdefault(_suppl_key(aln, "article", num), []).extend(_sentences(art))
        for para in walk_tags(block, {"Paragraph"}, stop_at={"Article"}):
            num = (para.get("attr") or {}).get("Num") or ""
            suppl.setdefault(_suppl_key(aln, "paragraph", num), []).extend(_sentences(para))
    return {"law_revision_id": law_revision_id, "articles": articles,
            "range_keys": range_keys, "suppl": suppl}


def ref_present(view: dict, article: str, paragraph: int | None) -> bool:
    """Whether a referenced article / paragraph exists in this version.

    Fails towards "present" (no note): a tombstone, a range spanning the
    number, or a range we cannot parse all count as present.
    """
    found = view["articles"].get(article)
    if found is not None:
        if found["tombstone"] or paragraph is None or not found["paragraphs"]:
            return True
        return paragraph <= max(found["paragraphs"])
    head = article.split("_")[0]
    base = int(head) if head.isdigit() else None
    for key in view["range_keys"]:
        parts = key.split(":")
        if base is None or len(parts) != 2 or not all(p.isdigit() for p in parts):
            return True
        # By position, as articles.resolve_current does: 77:78 spans 77_2.
        if int(parts[0]) <= base <= int(parts[1]):
            return True
    return False


def body_text(paragraphs: list[dict]) -> str:
    return "\n".join(p.get("text", "") for p in paragraphs)


# ------------------------------------------------------------------ the judgement


def explain(view: dict, law_id: str, article_num: str, body: str, entry: dict) -> str | None:
    """The first of the four conditions that fails, or None when all hold."""
    if view["law_revision_id"] not in entry.get("law_revision_ids", []):
        return "revision"
    if not entry.get("xs") or not all(x and x in body for x in entry["xs"]):
        return "x"
    if not entry.get("refs") or any(
        ref_present(view, r["article"], r.get("paragraph")) for r in entry["refs"]
    ):
        return "ref_present"
    s = entry["suppl"]
    if entry["sentence"] not in view["suppl"].get(
        _suppl_key(s["amend_law_num"], s["kind"], s["num"]), []
    ):
        return "sentence"
    if law_num_label(s["amend_law_num"]) is None:
        return "law_num"
    return None


def staged_readings_for(view: dict, law_id: str, article_num: str, body: str,
                        entries) -> list[dict]:
    """The notes for one 本則 article of one version, in registry order."""
    notes = []
    for entry in entries:
        if entry.get("law_id") != law_id or entry.get("article_num") != article_num:
            continue
        if explain(view, law_id, article_num, body, entry) is not None:
            continue
        s = entry["suppl"]
        notes.append({
            "refs": [{"label": r["label"], "article": r["article"],
                      "paragraph": r.get("paragraph")} for r in entry["refs"]],
            "amend_law_num": s["amend_law_num"],
            "law_num_label": law_num_label(s["amend_law_num"]),
            "suppl_kind": s["kind"],
            "suppl_num": s["num"],
            "sentence": entry["sentence"],
        })
    return notes


def unconfirmed(view: dict, law_id: str, article_num: str, body: str, entries) -> list[dict]:
    """Entries that would hold on this version if a person had confirmed it.

    A version inside the period that nobody listed yields no note, so the page
    would quietly fall back to prose written for the absent article. Callers
    stop on a non-empty answer until the id is added to law_revision_ids.
    """
    found = []
    for entry in entries:
        if entry.get("law_id") != law_id or entry.get("article_num") != article_num:
            continue
        if explain(view, law_id, article_num, body, entry) != "revision":
            continue
        widened = dict(entry, law_revision_ids=[view["law_revision_id"]])
        if explain(view, law_id, article_num, body, widened) is None:
            found.append(entry)
    return found


def refuse_unconfirmed(view: dict, law_id: str, article_num: str, body: str, entries) -> None:
    if unconfirmed(view, law_id, article_num, body, entries):
        raise ValueError(
            f"{law_id} {article_num}: version {view['law_revision_id']} meets a registered "
            "reading but is not in its law_revision_ids — confirm it and add the id to "
            "scripts/staged_readings.json"
        )


# ------------------------------------------------------------------ the registry


def load_registry(path: Path = REGISTRY_PATH) -> dict:
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or set(data) != {"entries", "rejected"}:
        raise ValueError(f"{path}: expected {{'entries': [...], 'rejected': [...]}}")
    return data


def validate_registry(registry: dict, known_law_ids: set[str]) -> list[str]:
    """Typos a person can make when registering. Empty list when clean."""
    errors: list[str] = []
    for i, e in enumerate(registry.get("entries", [])):
        where = f"entries[{i}] {e.get('law_id')} {e.get('article_num')}"
        missing = [k for k in ENTRY_KEYS if not e.get(k)]
        if missing:
            errors.append(f"{where}: empty or missing {', '.join(missing)}")
            continue
        if e["law_id"] not in known_law_ids:
            errors.append(f"{where}: unknown law_id")
        s = e["suppl"]
        if s.get("kind") not in KINDS or not s.get("amend_law_num") or not s.get("num"):
            errors.append(f"{where}: suppl needs amend_law_num, kind in {KINDS}, num")
        for x in e["xs"]:
            if f"「{x}」とあるのは" not in e["sentence"]:
                errors.append(f"{where}: sentence does not read 「{x}」とあるのは")
        try:
            title = article_title(e["article_num"])
        except ValueError:
            title = None
        if title is None or title not in e["sentence"]:
            errors.append(f"{where}: sentence does not name {title or e['article_num']}")
        for r in e["refs"]:
            if not any(r.get("label", "") in x for x in e["xs"]):
                errors.append(f"{where}: ref {r.get('label')!r} is in no x")
            elif parse_ref_label(r["label"]) != (r.get("article"), r.get("paragraph")):
                errors.append(
                    f"{where}: ref {r['label']!r} reads as {parse_ref_label(r['label'])}, "
                    f"registered as {(r.get('article'), r.get('paragraph'))}"
                )
    for i, r in enumerate(registry.get("rejected", [])):
        missing = [k for k in REJECTED_KEYS if not r.get(k)]
        if missing:
            errors.append(f"rejected[{i}]: empty or missing {', '.join(missing)}")
    return errors


def shipped_law_ids(frontend_dir: Path = FRONTEND_DIR) -> set[str]:
    return {p.name.split("_")[0] for p in frontend_dir.glob("*_*_*.json")}


# ------------------------------------------------------------------ fixtures


def fragment(law_full_text: dict, article_num: str) -> dict:
    """A small tree version_view reads exactly as it reads the whole.

    Every main-text Article keeps its Num and its Paragraph Nums; only the
    target article and tombstones keep their text. Only the 附則 blocks with a
    reading sentence are kept, whole (the rest only adds size to a fixture).
    """
    from articles import (  # noqa: PLC0415
        SKIP_SUBTREES,
        _body_is_only_deleted,
        extract_article_body,
    )

    articles = []
    for node in walk_tags(law_full_text, {"Article"}, stop_at=SKIP_SUBTREES):
        num = (node.get("attr") or {}).get("Num")
        if num == article_num or _body_is_only_deleted(extract_article_body(node)):
            articles.append(node)
            continue
        stubs = [
            {"tag": "Paragraph", "attr": dict(c.get("attr") or {}), "children": []}
            for c in node.get("children", []) or []
            if isinstance(c, dict) and c.get("tag") == "Paragraph"
        ]
        articles.append({"tag": "Article", "attr": dict(node.get("attr") or {}), "children": stubs})
    suppl = [b for b in walk_tags(law_full_text, {"SupplProvision"})
             if any("とあるのは" in t for t in _sentences(b))]
    return {"tag": "Law", "children": [{"tag": "LawBody", "children": [
        {"tag": "MainProvision", "children": articles}, *suppl]}]}


def dump_fragment(raw_path: Path, article_num: str) -> dict:
    """The fixture for one case: the fragment, the version id, the shipped body."""
    from diff import find_articles  # noqa: PLC0415

    data = json.loads(raw_path.read_text())
    tree = data["law_full_text"]
    target = [a for a in find_articles(tree) if a["num"] == article_num and not a.get("is_suppl")]
    if len(target) != 1:
        raise ValueError(f"{raw_path.name}: article {article_num!r} found {len(target)} times")
    return {
        "law_id": raw_path.stem.split("_")[0],
        "law_revision_id": data["revision_info"]["law_revision_id"],
        "body": body_text(target[0]["paragraphs"]),
        "law_full_text": fragment(tree, article_num),
    }


def main(argv: list[str]) -> int:
    if argv[:1] == ["--dump-fragment"] and len(argv) == 3:
        print(json.dumps(dump_fragment(Path(argv[1]), argv[2]), ensure_ascii=False, indent=2))
        return 0
    if argv == ["--validate"]:
        errors = validate_registry(load_registry(), shipped_law_ids())
        for e in errors:
            print(f"error: {e}")
        print(f"{len(errors)} error(s)")
        return 1 if errors else 0
    print("usage: readings.py --dump-fragment RAW_JSON ARTICLE_NUM | --validate")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
