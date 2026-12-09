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
        # The raw Paragraph@Num, not extract_article_body's numbers: that
        # helper numbers a Paragraph with no Num by position, which would hide
        # an unreadable number from this check (Gate3, round 2).
        paragraphs = []
        for child in node.get("children", []) or []:
            if not (isinstance(child, dict) and child.get("tag") == "Paragraph"):
                continue
            raw = ((child.get("attr") or {}).get("Num") or "").strip()
            n = int(raw) if raw.isdigit() else kanji_to_int(raw)
            if n is None:
                # One number we cannot read may be the paragraph a ref names:
                # an empty list makes every paragraph ref count as present.
                paragraphs = []
                break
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
        if (base is None or len(parts) != 2 or not all(p.isdigit() for p in parts)
                or int(parts[0]) > int(parts[1])):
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


# ------------------------------------------------------------------ backfill


def backfill_doc(doc: dict, after_data: dict, entries) -> dict:
    """A shipped diff with staged_readings recomputed, nothing else changed.

    Stops when the snapshot is not the diff's own after-version, or when any
    本則 entry's text differs from what that snapshot gives: the note would be
    judged against text the page does not show.
    """
    from diff import find_articles  # noqa: PLC0415

    rid = (after_data.get("revision_info") or {}).get("law_revision_id")
    if rid != doc["revision_after"]["law_revision_id"]:
        raise ValueError(f"revision {rid!r} is not the diff's own "
                         f"{doc['revision_after']['law_revision_id']!r}")
    tree = after_data["law_full_text"]
    raw = {a["num"]: a for a in find_articles(tree) if not a.get("is_suppl")}
    view = version_view(tree, rid)
    law_id = doc.get("law_id") or rid.split("_")[0]
    out = json.loads(json.dumps(doc))
    for d in out["diffs"]:
        if d.get("is_suppl") or d["type"] == "deleted":
            continue
        num = d["article_num"]
        if num not in raw or raw[num]["paragraphs"] != d.get("paragraphs_after"):
            raise ValueError(f"{num}: paragraphs_after differs from the snapshot")
        body = body_text(d["paragraphs_after"])
        refuse_unconfirmed(view, law_id, num, body, entries)
        found = staged_readings_for(view, law_id, num, body, entries)
        if found:
            d["staged_readings"] = found
        else:
            d.pop("staged_readings", None)
    return out


# ------------------------------------------------------------------ scan

_READING = re.compile(r"「([^「」]+)」とあるのは")
_REF_IN_TEXT = re.compile(rf"第{_KANJI_NUM}条(?:の{_KANJI_NUM})*(?:第{_KANJI_NUM}項)?")


def _absent_labels(view: dict, x: str) -> list[str]:
    """The 条・項 cited inside x that this version does not have."""
    out = []
    for label in _REF_IN_TEXT.findall(x):
        ref = parse_ref_label(label)
        if ref and not ref_present(view, *ref):
            out.append(label)
    return out


def scan_candidates(view: dict, law_id: str, bodies: dict[str, str]) -> list[dict]:
    """附則 readings whose X sits in a 本則 article and cites something absent.

    Taken from the 附則 side, so a case nobody registered still surfaces.
    """
    found = []
    for key, sentences in view["suppl"].items():
        aln, kind, num = key.split("|")
        for sentence in sentences:
            for x in dict.fromkeys(_READING.findall(sentence)):
                absent = _absent_labels(view, x)
                if not absent:
                    continue
                where = sorted(n for n, b in bodies.items() if x in b)
                if where:
                    found.append({"law_id": law_id, "amend_law_num": aln, "kind": kind,
                                  "num": num, "x": x, "articles": where, "absent": absent,
                                  "law_revision_id": view["law_revision_id"]})
    return found


def _candidate_key(c: dict) -> tuple:
    return (c["law_id"], c["amend_law_num"], c["kind"], c["num"], c["x"])


def scan_report(candidates: list[dict], registry: dict, versions) -> list[str]:
    """Problems --scan exits 1 on. `versions` is [(view, law_id, bodies)]."""
    known = {(e["law_id"], e["suppl"]["amend_law_num"], e["suppl"]["kind"], e["suppl"]["num"], x)
             for e in registry["entries"] for x in e["xs"]}
    known |= {_candidate_key(r) for r in registry["rejected"]}
    problems = []
    for c in candidates:
        if _candidate_key(c) not in known:
            problems.append(
                f"unregistered: {c['law_id']} {c['law_revision_id']} 本則 {','.join(c['articles'])} "
                f"「{c['x']}」 ({c['amend_law_num']} 附則 {c['kind']} {c['num']}; "
                f"absent {'・'.join(c['absent'])})")
    for view, law_id, bodies in versions:
        for num, body in bodies.items():
            for e in unconfirmed(view, law_id, num, body, registry["entries"]):
                problems.append(f"unconfirmed: {law_id} {num} version {view['law_revision_id']} "
                                f"meets the reading of {e['suppl']['amend_law_num']} but is not listed")
    return problems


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


# ------------------------------------------------------------------ CLI

DIFFS_DIR = ROOT / "data" / "diffs"
RAW_DIR = ROOT / "data" / "raw"
USAGE = """usage:
  readings.py --validate
  readings.py --add LAW_ID ARTICLE_NUM AMEND_LAW_NUM KIND NUM RAW_JSON...
  readings.py --backfill
  readings.py --scan
  readings.py --dump-fragment RAW_JSON ARTICLE_NUM"""


def shipped_diffs(law_id: str) -> list[Path]:
    return sorted(FRONTEND_DIR.glob(f"{law_id}_????-??-??_????-??-??.json"))


def raw_for(doc: dict, law_id: str) -> Path | None:
    """The after snapshot of a shipped diff: pending.py's copy for a pending diff."""
    name = f"{law_id}_{doc['date_after']}.json"
    dirs = [RAW_DIR / "pending", RAW_DIR] if "pending" in doc else [RAW_DIR, RAW_DIR / "pending"]
    return next((d / name for d in dirs if (d / name).exists()), None)


def main_bodies(tree: dict) -> dict[str, str]:
    from diff import find_articles  # noqa: PLC0415

    return {a["num"]: body_text(a["paragraphs"]) for a in find_articles(tree)
            if not a.get("is_suppl")}


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_add(law_id: str, article_num: str, aln: str, kind: str, num: str,
            raws: list[str]) -> int:
    """A template for a person to check and complete (refs stay empty)."""
    ids, sentence, xs = [], None, []
    for raw in raws:
        data = json.loads(Path(raw).read_text())
        rid = data["revision_info"]["law_revision_id"]
        view = version_view(data["law_full_text"], rid)
        body = main_bodies(data["law_full_text"]).get(article_num, "")
        hits = [s for s in view["suppl"].get(_suppl_key(aln, kind, num), [])
                if "とあるのは" in s and article_title(article_num) in s]
        if len(hits) != 1:
            print(f"error: {raw}: {len(hits)} reading sentences name {article_title(article_num)}")
            return 1
        if sentence not in (None, hits[0]):
            print(f"error: {raw}: the sentence differs between versions")
            return 1
        sentence = hits[0]
        xs = [x for x in dict.fromkeys(_READING.findall(sentence))
              if x in body and _absent_labels(view, x)]
        ids.append(rid)
    print(json.dumps({"law_id": law_id, "article_num": article_num, "xs": xs, "refs": [],
                      "suppl": {"amend_law_num": aln, "kind": kind, "num": num},
                      "sentence": sentence, "law_revision_ids": ids, "confirmed_on": ""},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_backfill() -> int:
    entries = load_registry()["entries"]
    changed = 0
    for law_id in sorted({e["law_id"] for e in entries}):
        for path in shipped_diffs(law_id):
            doc = json.loads(path.read_text())
            raw = raw_for(doc, law_id)
            if raw is None:
                print(f"error: {path.name}: no raw snapshot for {doc['date_after']}")
                return 1
            after = json.loads(raw.read_text())
            targets = [path] + [p for p in (DIFFS_DIR / path.name,
                                            DIFFS_DIR / f"{path.stem}.annotated.json") if p.exists()]
            for target in targets:
                current = json.loads(target.read_text())
                try:
                    updated = backfill_doc(current, after, entries)
                except ValueError as e:
                    print(f"error: {target}: {e}")
                    return 1
                if updated != current:
                    _write(target, updated)
                    changed += 1
                    print(f"updated {target.relative_to(ROOT)}")
    print(f"{changed} file(s) updated")
    return 0


def cmd_scan() -> int:
    import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    from fetch import fetch_law_data  # noqa: PLC0415

    registry = load_registry()
    today = datetime.datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    candidates, versions, problems = [], [], []
    for law_id in sorted(shipped_law_ids()):
        trees = {}
        for path in shipped_diffs(law_id):
            doc = json.loads(path.read_text())
            raw = raw_for(doc, law_id)
            if raw is None:
                problems.append(f"missing raw: {path.name}")
                continue
            data = json.loads(raw.read_text())
            trees[data["revision_info"]["law_revision_id"]] = data["law_full_text"]
        try:
            data = fetch_law_data(law_id, today)
        except Exception as e:  # noqa: BLE001 - reported, and the scan fails
            problems.append(f"fetch failed: {law_id} {today}: {e}")
        else:
            trees[data["revision_info"]["law_revision_id"]] = data["law_full_text"]
        for rid, tree in trees.items():
            view = version_view(tree, rid)
            bodies = main_bodies(tree)
            candidates += scan_candidates(view, law_id, bodies)
            versions.append((view, law_id, bodies))
    # One line per (case, version) is noise; one per case is enough to act on.
    seen, unique = set(), []
    for c in candidates:
        if _candidate_key(c) not in seen:
            seen.add(_candidate_key(c))
            unique.append(c)
    problems += scan_report(unique, registry, versions)
    for p in problems:
        print(p)
    print(f"{len(versions)} version(s) scanned, {len(problems)} problem(s)")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    if argv == ["--backfill"]:
        return cmd_backfill()
    if argv == ["--scan"]:
        return cmd_scan()
    if argv[:1] == ["--add"] and len(argv) >= 7:
        return cmd_add(*argv[1:6], argv[6:])
    if argv[:1] == ["--dump-fragment"] and len(argv) == 3:
        print(json.dumps(dump_fragment(Path(argv[1]), argv[2]), ensure_ascii=False, indent=2))
        return 0
    if argv == ["--validate"]:
        errors = validate_registry(load_registry(), shipped_law_ids())
        for e in errors:
            print(f"error: {e}")
        print(f"{len(errors)} error(s)")
        return 1 if errors else 0
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
