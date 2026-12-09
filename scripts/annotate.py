"""Generate AI annotations for law diffs.

Adds:
  1. PR-style summary (what changed, why, impact on citizens)
  2. Per-article annotations explaining each change in plain language
  3. Cross-reference resolution for cited articles

Usage:
    python scripts/annotate.py <diff_json_path>

Example:
    python scripts/annotate.py data/diffs/129AC0000000089_2024-03-31_2024-04-01.json
"""

import hashlib
import sys
import json
import os
from pathlib import Path

import anthropic
from difflib import SequenceMatcher

from llm import complete_json
from pending import today_jst
from diff import table_entry_keys

MODEL = "claude-sonnet-5"

# Bump when a prompt changes so cached annotations written by the old prompt
# are not reused. Part of the fingerprint below.
PROMPT_VERSION = 2


def load_env():
    """Load .env file if present."""
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())


EXCERPT_CONTEXT = 2
EXCERPT_MAX_LINES = 60
EXCERPT_TRIMMED_NOTE = "…（変更箇所が多いため一部のみ。ここに無い変更もある）"


def _allocate(sizes: list[int], budget: int) -> list[int]:
    """Split ``budget`` lines across chunks by water-filling.

    Small chunks are kept whole and the rest share what is left evenly, so one
    large early block can no longer consume the whole budget (#11). A line left
    over after the even split goes to the larger chunk, then the earlier one.
    """
    alloc = [0] * len(sizes)
    remaining = budget
    # an empty chunk (a pure insertion seen from the other side) has nothing
    # to show, so it must not take a share of the budget
    open_ = [k for k in range(len(sizes)) if sizes[k] > 0]
    while open_ and remaining > 0:
        share = remaining // len(open_)
        if share == 0:
            break
        done = [k for k in open_ if sizes[k] - alloc[k] <= share]
        if done:
            for k in done:
                remaining -= sizes[k] - alloc[k]
                alloc[k] = sizes[k]
            open_ = [k for k in open_ if k not in done]
            continue
        for k in open_:
            alloc[k] += share
        remaining -= share * len(open_)
        break
    for k in sorted(open_, key=lambda k: (-sizes[k], k))[:remaining]:
        alloc[k] += 1
    return alloc


def _select(n_lines: int, cores: list[range]) -> tuple[list[int], bool]:
    """Line indices to show for one side, and whether it is trimmed: a changed
    line was left out, or (no change at all) the side was cut to its head.

    Changed lines come first: when they fit, every one is kept and the rest of
    the budget goes to context, nearest lines first. When they do not fit, the
    budget is shared between the changes (_allocate) and each keeps both ends
    of its changed lines, with no context — so a whole-article replacement
    keeps its tail, and a large early block no longer crowds out later changes
    (#11).
    """
    if n_lines <= EXCERPT_MAX_LINES:
        return list(range(n_lines)), False
    if not cores:
        # nothing changed at all: show the head, but say it is partial
        return list(range(EXCERPT_MAX_LINES)), True
    core_total = sum(len(c) for c in cores)
    if core_total > EXCERPT_MAX_LINES:
        picked: list[int] = []
        for core, n in zip(cores, _allocate([len(c) for c in cores], EXCERPT_MAX_LINES)):
            head = (n + 1) // 2
            picked += list(core)[:head] + list(core)[len(core) - (n - head):]
        return sorted(picked), True

    picked_set = {i for c in cores for i in c}
    wanted: set[int] = set()
    for c in cores:
        lo, hi = c.start, c.stop
        wanted |= set(range(max(0, lo - EXCERPT_CONTEXT), lo))
        wanted |= set(range(hi, min(n_lines, hi + EXCERPT_CONTEXT)))
    wanted -= picked_set
    budget = EXCERPT_MAX_LINES - len(picked_set)

    def distance(i: int) -> int:
        return min(
            (c.start - i if i < c.start else i - c.stop + 1)
            for c in cores
        )

    ordered = sorted(wanted, key=lambda i: (distance(i), i))
    picked_set |= set(ordered[:budget])
    # every changed line is here, so nothing counts as trimmed even if some
    # context did not fit: the note would claim changes that are not missing
    return sorted(picked_set), False


def _excerpt(entry: dict) -> tuple[str, str, bool, bool]:
    """changed_excerpt() plus two flags: trimmed (see _select — a changed line
    was left out) and omitted (any line at all was)."""
    before, after = entry["lines_before"], entry["lines_after"]
    if not before and not after:
        return "(なし)", "(なし)", False, False

    cores_b: list[range] = []
    cores_a: list[range] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(
        a=before, b=after, autojunk=False
    ).get_opcodes():
        if tag == "equal":
            continue
        cores_b.append(range(i1, i2))
        cores_a.append(range(j1, j2))

    def render(lines: list[str], cores: list[range]) -> tuple[str, bool, bool]:
        if not lines:
            return "(なし)", False, False
        chosen, trimmed = _select(len(lines), cores)
        if len(chosen) == len(lines):
            return "\n".join(lines), False, False
        # A gap at the start or end is marked like one in the middle: without
        # it the model cannot tell that the article goes on.
        out = ["…"] if chosen[0] > 0 else []
        prev = None
        for i in chosen:
            if prev is not None and i != prev + 1:
                out.append("…")
            out.append(lines[i])
            prev = i
        if trimmed:
            out.append(EXCERPT_TRIMMED_NOTE)  # starts with "…" itself
        elif chosen[-1] < len(lines) - 1:
            out.append("…")
        return "\n".join(out), trimmed, True

    b, tb, ob = render(before, cores_b)
    a, ta, oa = render(after, cores_a)
    return b, a, tb or ta, ob or oa


def changed_excerpt(entry: dict) -> tuple[str, str]:
    """Before/after text for one article, centred on the lines that changed.

    Uses SequenceMatcher opcodes rather than matching diff lines by string
    equality: a sentence that appears twice in an article would otherwise mark
    an untouched copy as changed, and a pure insertion has no "-" line at all,
    so the old side fell back to an excerpt unrelated to the change.

    A side longer than EXCERPT_MAX_LINES is cut to the changed lines plus
    EXCERPT_CONTEXT lines around each (see _select for how the budget is shared
    when even that does not fit). Every gap, including one at the start or end,
    is marked "…". A side that leaves out a changed line ends with
    EXCERPT_TRIMMED_NOTE instead. build_pr_summary_prompt words its claim about
    the evidence from _excerpt's flags, never by searching the text for the
    note, which an article could quote.
    """
    b, a, _, _ = _excerpt(entry)
    return b, a


def build_pr_summary_prompt(data: dict) -> str:
    """Build prompt for generating PR-style summary."""
    # 附則 used to be dropped here as "merely procedural". That was wrong twice
    # over: some amendments change nothing BUT the 附則 (労働基準法附則第138条,
    # the 中小企業 overtime-premium exemption, is the substance of its own
    # amendment), and dropping it left the prompt empty, so the model wrote the
    # summary from memory instead of from the diff. 附則 is now included and
    # labelled, and an empty grounds list is a hard error.
    changed_articles = []
    any_trimmed = False
    any_omitted = False
    for d in data["diffs"]:
        title = d.get("title_after") or d.get("title_before") or ""
        change_type = {"added": "追加", "modified": "変更", "deleted": "削除"}[d["type"]]

        # The first 10 lines are not the change. When an article is long and
        # the amended sentence sits further down, a head-slice hands the model
        # an unchanged excerpt while the prompt below calls it "the whole of
        # the evidence" — which is an invitation to fill the gap from memory.
        before_text, after_text, trimmed, omitted = _excerpt(d)
        any_trimmed = any_trimmed or trimmed
        any_omitted = any_omitted or omitted

        if d.get("is_suppl"):
            where = f"附則（改正法 {d.get('amend_law_num') or '制定時'}）"
        else:
            where = " > ".join(d["section_path"]) if d["section_path"] else "本則"

        changed_articles.append(
            f"【{change_type}】{title}\n"
            f"所在: {where}\n"
            f"旧: {before_text}\n"
            f"新: {after_text}\n"
        )

    if not changed_articles:
        raise ValueError(
            "no changed articles to summarise — refusing to ask the model to "
            "write a summary with no grounds"
        )

    articles_text = "\n---\n".join(changed_articles)
    main_count = sum(1 for d in data["diffs"] if not d.get("is_suppl"))
    suppl_count = len(data["diffs"]) - main_count
    scope_note = (
        f"この改正で変わったのは附則{suppl_count}件だけで、"
        "本則の条文は変わっていません。その事実を踏まえて書いてください。"
        if main_count == 0
        else f"本則{main_count}条・附則{suppl_count}件が変わっています。"
    )
    # A same-day diff carries several laws' changes with nothing saying which
    # change came from which (#23). Only then does the prompt differ, so an
    # ordinary diff's prompt stays byte-identical.
    titles = data["revision_after"].get("amendment_law_titles") or []
    if len(titles) > 1:
        scope_note += (
            "\nこの日には次の法令が同時に施行されました: " + "、".join(f"「{t}」" for t in titles)
            + "。どの変更がどの法令によるものかは、この差分からは分かりません。"
            "個々の変更を特定の法令に帰属させないでください。"
        )
    # The sentence says only as much as the excerpts support (#11): a trimmed
    # excerpt lost changed lines, so it is "part of the evidence"; one that
    # left out only unchanged lines still has every change, but its gaps must
    # not be filled from memory. Only a prompt whose articles are all sent
    # whole keeps the original wording. PROMPT_VERSION is not bumped for this:
    # it keys only the per-article annotation cache (fingerprint), and those
    # prompts send the full text, never this excerpt.
    if any_trimmed:
        evidence_claim = (
            "上に挙げた条文は、この改正の根拠の一部です（「…」の箇所は省略しています）。"
            "省略された部分の内容を推測せず、"
        )
    elif any_omitted:
        evidence_claim = (
            "上に挙げた変更箇所が、この改正の根拠のすべてです。"
            "「…」は変更のない部分を省いた箇所で、その内容を推測で補わないでください。"
        )
    else:
        evidence_claim = "上に挙げた条文が、この改正の根拠のすべてです。"

    return f"""あなたは日本の法律の専門家であり、法律の改正内容を一般市民にわかりやすく説明する役割を担っています。

以下は「{data['law_title']}」の改正差分です（{data['date_before']} → {data['date_after']}）。
改正法令: {data['revision_after']['amendment_law_title']}

## 変更された条文（抜粋）

{articles_text}

## 前提

{scope_note}
{evidence_claim}ここに書かれていない数値・期限・
制度名・因果関係を、記憶や一般知識から補って書かないでください。根拠から言えない
項目は、短くするか省いてください。

## 指示

この改正について、GitHubのPull Requestの説明文のように、以下の構成でJSON形式で出力してください：

{{
  "title": "改正の要旨を1行で（例：共同親権制度の導入と嫡出推定規定の見直し）",
  "summary": "改正の全体像を3-5文で。専門用語を避け、国民生活への影響を中心に説明",
  "key_changes": [
    {{
      "theme": "変更テーマ（例：共同親権）",
      "description": "何がどう変わったかを2-3文で、具体的に"
    }}
  ],
  "impact": "この改正が国民の生活にどう影響するかを2-3文で",
  "background": "なぜこの改正が行われたかの背景を2-3文で"
}}

JSONのみを出力してください。"""


# Without it the model would explain an article that cites 別表第二 from the
# article alone, on a day the 別表 itself changed (#56 Gate2 M6). Appended
# only then, so every other prompt -- and its cache fingerprint -- is
# byte-identical; that is also why PROMPT_VERSION was not bumped (the
# fingerprint already covers the note's text).
APPDX_NOTE = """
## 注意: 別表
同じ日にこの法律の別表も改正されていますが、別表の内容と変更点はここに渡していません。
条文が別表を参照していても、別表の内容や、別表がどう変わったかは推測せず、別表について書かないでください。
"""

SUPPL_APPDX_NOTE = """
## 注意: 改正法の附則の別表
同じ日に、改正法の附則に置かれた別表も改正されていますが、その内容と変更点はここに渡していません。
条文がその別表を参照していても、別表の内容や、別表がどう変わったかは推測せず、別表について書かないでください。
"""
OTHER_TABLE_NOTE = """
## 注意: 表
同じ日に、ここに渡していない表も改正されています。
条文がその表を参照していても、表の内容や、表がどう変わったかは推測せず、その表について書かないでください。
"""


def untold_table_note(data: dict, withheld: set[str]) -> str:
    """The note for a table that changed this day and is in no prompt (#56).

    A table at a withheld entry's own location needs none: that entry gets no
    prose. The law's own 別表 is named as such; a 別表 only of an amending
    law's 附則 must not be called this law's; anything else (a table outside
    any Article) is named only as a table (Gate3 code-review).
    """
    untold = [str(c.get("location", "")) for c in data.get("table_changes") or []
              if c.get("location") not in withheld]
    if "appdx" in untold:
        return APPDX_NOTE
    if any(loc.endswith("_appdx") for loc in untold):
        return SUPPL_APPDX_NOTE
    return OTHER_TABLE_NOTE if untold else ""


def build_article_annotation_prompt(diff_entry: dict, law_title: str, all_articles_context: str,
                                    table_note: str = "") -> str:
    """Build prompt for annotating a single article diff."""
    title = diff_entry.get("title_after") or diff_entry.get("title_before") or ""
    section = " > ".join(diff_entry["section_path"]) if diff_entry["section_path"] else ""
    change_type = {"added": "追加", "modified": "変更", "deleted": "削除"}[diff_entry["type"]]

    before_text = "\n".join(diff_entry["lines_before"]) if diff_entry["lines_before"] else "(なし)"
    after_text = "\n".join(diff_entry["lines_after"]) if diff_entry["lines_after"] else "(なし)"

    if diff_entry.get("is_suppl"):
        amend = diff_entry.get("amend_law_num") or ""
        kind = (
            f"これは本則の条文ではなく、改正法（{amend}）の**附則**です。"
            "附則は本則とは独立に番号が振られるので、本則の第○条とは別のものです。"
            "本則の条文であるかのように説明しないでください。"
            "なお附則には施行期日や経過措置のほか、実体的な特例を定めるものもあります"
            "（例: 労働基準法附則第138条）。どちらであるかは条文の内容から判断し、"
            "手続規定だと決めつけないでください。"
        )
    else:
        kind = "これは本則の条文です。"

    return f"""あなたは日本の法律の専門家です。以下の条文変更を一般市民にわかりやすく説明してください。

法令: {law_title}
条文: {title}
所在: {section}
変更種別: {change_type}
種別: {kind}

## 改正前の条文
{before_text}

## 改正後の条文
{after_text}

## 参考: 関連する他の条文（この法律内）
{all_articles_context}
{table_note}
## 指示

以下のJSON形式で出力してください：

{{
  "plain_summary": "この条文が何について定めているかを1文で（例：「子どもの父親が誰かを推定するルール」）",
  "change_description": "何がどう変わったかを2-3文で、専門用語を言い換えて説明",
  "cross_references": [
    {{
      "ref": "参照先の条文番号（例：第七百七十二条）",
      "article_num": "Num属性の値（例：772）",
      "context": "その参照が何を意味するかを1文で"
    }}
  ]
}}

JSONのみを出力してください。"""


def load_previous_annotations(file_name: str) -> dict:
    """Load the currently shipped diff file so unchanged articles keep their
    annotation instead of being regenerated (and re-paid for)."""
    prev_path = (
        Path(__file__).parent.parent / "frontend" / "public" / "data" / file_name
    )
    if not prev_path.exists():
        return {}
    try:
        prev = json.loads(prev_path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return {d["article_num"]: d for d in prev.get("diffs", [])}


def fingerprint(prompt: str) -> str:
    """Identity of everything that decides an annotation's content.

    The prompt already contains the article text, the section path, the 本則/
    附則 kind and the cross-reference context, so hashing it covers every input
    at once. Model and prompt version are folded in because they change the
    answer without changing the prompt body.
    """
    payload = f"{MODEL}\x00{PROMPT_VERSION}\x00{prompt}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def validate_pr_summary(summary) -> list[str]:
    """Structural check for the amendment summary before it is written.

    It goes to the same shipped file as the annotations, and pr-summary.tsx
    maps over key_changes — a string there fails the static build.
    """
    if not isinstance(summary, dict):
        return [f"pr_summary is {type(summary).__name__}, not an object"]
    errors = []
    for key in ("title", "summary", "impact", "background"):
        value = summary.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{key} is missing or not a non-empty string")
    # Absent is not "empty": pr-summary.tsx maps over key_changes, so a missing
    # key reaches the static build as undefined.map and fails it.
    if "key_changes" not in summary:
        errors.append("key_changes is missing")
    else:
        changes = summary["key_changes"]
        if not isinstance(changes, list):
            errors.append("key_changes is not a list")
        else:
            for i, change in enumerate(changes):
                if not isinstance(change, dict):
                    errors.append(f"key_changes[{i}] is not an object")
                    continue
                for key in ("theme", "description"):
                    value = change.get(key)
                    if not isinstance(value, str) or not value.strip():
                        errors.append(
                            f"key_changes[{i}].{key} is missing or not a "
                            "non-empty string"
                        )
    return errors


def validate_annotation(annotation: dict) -> list[str]:
    """Structural check before an annotation is written or reused.

    complete_json only guarantees "parses as JSON". Without this, a
    cross_references that came back as a string is stored, cached forever by
    fingerprint, and then breaks .map() in the diff viewer.
    """
    if not isinstance(annotation, dict):
        return [f"annotation is {type(annotation).__name__}, not an object"]
    errors = []
    for key in ("plain_summary", "change_description"):
        value = annotation.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{key} is missing or not a non-empty string")
    refs = annotation.get("cross_references", [])
    if not isinstance(refs, list):
        errors.append("cross_references is not a list")
    else:
        for i, ref in enumerate(refs):
            if not isinstance(ref, dict):
                errors.append(f"cross_references[{i}] is not an object")
                continue
            for key in ("ref", "article_num", "context"):
                if not isinstance(ref.get(key), str):
                    errors.append(f"cross_references[{i}].{key} is not a string")
    return errors


def annotation_is_usable(annotation: dict | None) -> bool:
    """Reject annotations that are present but broken.

    Truncated model output used to be stored as prose, so pages shipped raw
    JSON in change_description. Those must not be treated as a cache hit, or
    the damage becomes permanent: the article text never changes, so the entry
    would be reused forever.
    """
    if not annotation or validate_annotation(annotation):
        return False
    # Raw JSON that was stored as prose: the shape a truncated answer left
    # behind before the truncation guard existed.
    for key in ("plain_summary", "change_description"):
        value = annotation[key]
        # Both conditions together: prose that merely quotes a JSON fragment is
        # legitimate, but a value that *opens* as an object and carries a key
        # separator is the truncated-answer shape.
        if value.lstrip().startswith("{") and '":' in value:
            return False
    return True


def find_referenced_articles(text: str, all_articles: dict) -> str:
    """Extract articles referenced in the text and provide their content."""
    import re
    # Match patterns like 第七百七十二条, 第772条, etc.
    refs = set()
    # Full-width number references
    pattern = r'第[一二三四五六七八九十百千零〇]+条(?:の[一二三四五六七八九十百千]+)*'
    for match in re.finditer(pattern, text):
        refs.add(match.group())

    if not refs:
        return "(なし)"

    context_parts = []
    for ref in sorted(refs):
        # Try to find the article in our data
        for num, article_lines in all_articles.items():
            if ref in article_lines[0] if article_lines else False:
                context_parts.append(f"{ref}: {' '.join(article_lines[:3])}")
                break

    return "\n".join(context_parts) if context_parts else "(参照先の条文はこの差分データに含まれていません)"


def refuses_pending(data: dict, today: str) -> str | None:
    """Why this diff must not be annotated, or None.

    A pending (not yet enforced) diff ships with no AI prose by design
    (docs/pending-amendments/spec.md): its text can still change before it
    takes effect, and prose about it would read as describing the law in force.
    """
    if "pending" in data:
        return "it was built by pending.py (not yet enforced when built)"
    if data.get("date_after", "") > today:
        return f"it takes effect on {data['date_after']}, after today ({today})"
    return None


def withholds_pr_summary(data: dict) -> bool:
    """No pr_summary for a diff whose tables changed (its prompt does not carry
    the 別表) or that has any entry holding a table: the prompt is built from
    the entries' lines, and those rows have lost their structure (Gate3)."""
    return bool(data.get("table_changes")) or bool(table_entry_keys(data))


def related_articles_context(data: dict, withheld: set[str]) -> str:
    """The changed 本則 articles, one line each, for cross-reference context.

    附則 is excluded: this context is looked up by 本則 article number, and a
    附則第四条 listed alongside 本則第四条 is exactly the confusion it undoes.
    An entry holding a table is excluded too: its first lines can be table
    rows, which must not reach another article's note either (Gate3).
    """
    rows = []
    for d in data["diffs"]:
        if d.get("is_suppl") or d["article_num"] in withheld:
            continue
        lines = d.get("lines_after") or d.get("lines_before") or []
        if lines:
            rows.append(f"{lines[0]}: {' '.join(lines[1:3])}")
    return "\n".join(rows)


def attach_annotations(data: dict, pr_summary: dict | None, annotations: dict,
                       withheld: set[str]) -> None:
    """Write the generated prose into the diff, and take out what must not ship.

    Removing matters as much as adding: the input may already carry a
    pr_summary or a note from before #56, and skipping generation alone would
    leave it in place.
    """
    if pr_summary is None:
        data.pop("pr_summary", None)
    else:
        data["pr_summary"] = pr_summary
    for d in data["diffs"]:
        num = d["article_num"]
        if num in withheld:
            d.pop("annotation", None)
            d["annotation_withheld"] = "table"
            continue
        d.pop("annotation_withheld", None)
        if num in annotations:
            d["annotation"] = annotations[num]


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    load_env()

    diff_path = Path(sys.argv[1])
    if not diff_path.exists():
        print(f"Error: {diff_path} not found")
        sys.exit(1)

    data = json.loads(diff_path.read_text())
    reason = refuses_pending(data, today_jst())
    if reason:
        print(f"ERROR: {diff_path.name} is not annotated: {reason}. "
              "Pending diffs carry no AI prose; publish them with pending.py.")
        sys.exit(1)
    # #56: a diff whose tables changed gets no pr_summary (its prompt is built
    # from `diffs` alone, which do not carry the 別表), and its entries that
    # hold a table get no note (their rows have lost merged cells and the
    # like). Every other entry is annotated as usual.
    withheld = table_entry_keys(data)
    has_tables = withholds_pr_summary(data)
    table_note = untold_table_note(data, withheld)
    if withheld:
        print(f"  no note for {len(withheld)} table entries: {', '.join(sorted(withheld))}")
    client = anthropic.Anthropic()

    all_articles_text = related_articles_context(data, withheld)

    # 1. Generate PR summary
    pr_summary = None
    problems = []
    if has_tables:
        print("No PR summary: its tables changed, or an entry holds a table.")
    else:
        print("Generating PR summary...")
        pr_prompt = build_pr_summary_prompt(data)
        pr_summary = complete_json(client, MODEL, pr_prompt, max_tokens=4000)
        problems = validate_pr_summary(pr_summary)
    if problems:
        print("ERROR: pr_summary failed validation: " + "; ".join(problems))
        sys.exit(1)
    if pr_summary is not None:
        print(f"  Title: {pr_summary['title']}")

    # 2. Generate per-article annotations, reusing the ones whose text is unchanged
    previous = load_previous_annotations(diff_path.name)
    print(f"Annotating {len(data['diffs'])} articles...")
    annotations = {}
    failures: list[str] = []
    reused = 0
    for i, d in enumerate(data["diffs"]):
        num = d["article_num"]
        title = d.get("title_after") or d.get("title_before") or num
        if num in withheld:
            # Checked before the cache, so a note written for this entry
            # before #56 is never reused.
            continue

        prompt = build_article_annotation_prompt(d, data["law_title"], all_articles_text,
                                                 table_note=table_note)
        fp = fingerprint(prompt)

        prev = previous.get(num) or {}
        prev_annotation = prev.get("annotation")
        # A matching fingerprint is the only reason to reuse. The text-equality
        # fallback that used to cover fingerprint-less entries kept 11 shipped
        # annotations whose change_description was a truncated JSON fragment
        # (Gate3): they were written under a different prompt by a model that
        # ran out of tokens, and nothing about the article text said so.
        if annotation_is_usable(prev_annotation) and prev_annotation.get("fingerprint") == fp:
            annotations[num] = prev_annotation
            reused += 1
            continue

        print(f"  [{i+1}/{len(data['diffs'])}] {title}")

        try:
            annotation = complete_json(client, MODEL, prompt, max_tokens=4000)
            problems = validate_annotation(annotation)
            if problems:
                raise ValueError("; ".join(problems))
        except (ValueError, json.JSONDecodeError) as e:
            # Storing the unparsable text as prose is what shipped raw JSON to
            # readers. Nothing is written on failure; re-run after fixing.
            print(f"    ERROR: could not generate a usable annotation for {title}: {e}")
            failures.append(num)
            continue
        annotation["fingerprint"] = fp
        annotations[num] = annotation

    # 3. Save annotated data
    attach_annotations(data, pr_summary, annotations, withheld)

    print(
        f"  reused {reused} existing annotations, "
        f"generated {len(data['diffs']) - len(withheld) - reused - len(failures)}"
    )
    if failures:
        # Writing a file with holes in it looks like success on the next run,
        # because a missing annotation is indistinguishable from one that was
        # never needed. Fail the run instead and keep the shipped file as it is.
        print(f"  FAILED for {len(failures)} article(s): {', '.join(failures)}")
        sys.exit(1)

    out_path = diff_path.with_suffix(".annotated.json")
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"\nOutput: {out_path}")

    # Also copy to frontend
    frontend_data = Path(__file__).parent.parent / "frontend" / "public" / "data"
    frontend_path = frontend_data / diff_path.name
    frontend_path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Frontend: {frontend_path}")


if __name__ == "__main__":
    main()
