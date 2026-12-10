# lex-diff - Project Instructions for Claude Code

## Project Overview

lex-diff is an open-source tool that visualizes Japanese law amendments in a GitHub-style diff format. It fetches law data from the e-Gov Law API v2 and computes structural diffs between different versions of laws, presenting changes in a familiar +/- format.

Related project: [open-gikai](../open-gikai/) — parliamentary proceeding viewer. Future integration planned (link amendments to the Diet sessions that discussed them).

## Tech Stack

- **Frontend**: Next.js (App Router), TypeScript, Tailwind CSS
- **Deployment**: Static Site Generation (SSG)
- **Data Pipeline**: Python 3.13+ scripts (managed with `uv`)
- **Data Source**: [e-Gov Law API v2](https://laws.e-gov.go.jp/api/2/) — point-in-time law text retrieval

## Development Commands

```bash
# Python pipeline
uv run python scripts/fetch.py <law_id> <date_before> <date_after>
uv run python scripts/diff.py <law_id> <date_before> <date_after>
uv run python scripts/timeline.py <law_id>     # Amendment history (keeps later-added fields; links only shipped diffs)
uv run python scripts/explainer.py <law_id>    # Plain-language "recent amendments" section
uv run python scripts/law_summary.py <law_id>  # /law overview — fetches today's text itself
uv run python scripts/articles.py --all        # Per-article pages — fetches today's text itself
uv run python scripts/pending.py --all         # Not-yet-enforced amendments as diffs (no AI); then timeline.py, enrich.py
uv run python scripts/pending.py --all --check # Rebuild them from e-Gov and compare content; exit 1 on any drift
uv run python scripts/check_upcoming_page.py frontend/out  # After a build: /upcoming against the shipped data (not run in CI)
uv run python scripts/check_tables_houritsu.py [diff_id ...]  # Before publishing table changes: table_changes vs houritsu's history (not run in CI)
uv run pytest                                  # Python tests

# Frontend (in frontend/ directory)
cd frontend
npm run dev    # Development server
npm run build  # Static build
npm run lint   # Lint
```

## Project Structure

```
/
├── CLAUDE.md              This file
├── pyproject.toml         Python project config (uv)
├── scripts/               Python data pipeline
│   ├── fetch.py           Fetch law data from e-Gov API
│   ├── diff.py            Compute structural diff between law versions
│   ├── annotate.py        Per-article annotations
│   ├── timeline.py        Build amendment history for a law
│   ├── proposer.py        Bill sponsors/contributors via the NDL API
│   ├── enrich.py          Merge supplementary data into a diff
│   ├── law_summary.py     AI-generated law overview
│   ├── explainer.py       AI-generated "recent amendments" section (see below)
│   ├── llm.py             Shared Claude API helpers for the three scripts above
│   ├── lawtext.py         Reading the e-Gov law tree (shared by diff/law_summary)
│   ├── articles.py        Per-article pages (current text + this article's history)
│   ├── pending.py         Not-yet-enforced amendments as diffs, and their freshness check
│   ├── check_upcoming_page.py  Built /upcoming HTML vs shipped pending diffs
│   └── requirements.txt   Python dependencies (legacy, use pyproject.toml)
├── tests/                 pytest suite — the pure functions in scripts/, plus
│                          test_shipped_data.py over frontend/public/data/
│                          (run in CI on every PR)
├── data/                  Generated data (not committed — all subdirs gitignored)
│   ├── raw/               Raw API responses
│   ├── diffs/             Computed diff JSON files
│   ├── timelines/         Amendment history per law
│   ├── proposers/         Bill sponsor data from the NDL API
│   └── articles/          Per-article pages (current text + history)
└── frontend/              Next.js application
    ├── app/               Pages and layouts
    ├── components/        React components
    ├── lib/               Types and data utilities, plus law-seo.ts — the one
    │                      place holding hand-written (not generated) copy
    └── public/data/       Static diff + timeline data for SSG (committed)
```

Scripts that write to `data/` also mirror their output into `frontend/public/data/`
when the destination file already exists — that mirrored copy is what ships.

## AI-Generated Content

`law_summary.py`, `annotate.py`, and `explainer.py` call the Claude API
(key in `.env`) through the shared helpers in `llm.py`. All three are
hallucination-sensitive and are structured defensively; changes must preserve
that shape:

- Facts that must not be invented (enforcement year, whether a diff backs the
  entry, which articles changed) are computed in Python; the LLM only writes
  prose from the evidence it is handed.
- **Never call the model with an empty evidence list.** `annotate.py` raises
  instead. An amendment whose 本則 is untouched still has its 附則 as evidence —
  dropping it left the prompt empty and the model wrote from memory.
- The evidence excerpt must contain the change. `changed_excerpt()` centres on
  the SequenceMatcher opcodes and fills its 60-line budget with changed lines
  before context (#69). The prompt's claim follows what was cut (#70): changed
  lines dropped → 「根拠の一部」; only unchanged lines cut → the changes are the whole evidence
  and 「…」 marks gaps not to be filled in; nothing cut → the original wording.
- A truncated answer is a failure, not a cheaper answer. `llm.response_text()`
  raises on `stop_reason == "max_tokens"`; storing the fragment as prose once
  shipped raw JSON to readers.
- Output is validated before it is written and before a cached entry is reused
  (`validate_annotation` / `validate_pr_summary` / `validate_explainer` /
  `validate_summary`); a failure exits non-zero and saves nothing.
- `law_summary.py` builds its evidence from the law itself — the table of
  contents, every article caption, and article 1 in full (`build_evidence`).
  Article 1 is the purpose / scope clause, so it is the direct basis for the
  summary's `scope`. The whole text is never sent: 民法 is 226,000 characters.
  Its validation is in two layers because they can run in different places —
  `validate_summary_shape` (form + the abolished penalty names) needs no
  evidence and so also runs over shipped data in CI, while `validate_summary`
  adds the grounding rule: **every keyword must occur in the evidence**. Prose
  is not checked word by word (「事業者」「日常生活」 would be false positives);
  a keyword is a noun, so it can be. The penalty-name ban is deliberately
  scoped to `law_summary.py`: a diff's `pr_summary` legitimately says 懲役 when
  describing the amendment that renamed it.
- **The evidence has to be current, and `law_summary.py` fetches it itself** —
  in the same call as the generation, rather than reading `data/raw`. Deciding
  from disk whether the text was current was tried twice and failed twice, for
  one reason: nothing stored on disk records *when it was obtained*. Comparing
  against `<law_id>_revisions.json` trusted a second file whose own freshness
  nobody guarantees (`timeline.py` reuses an existing one indefinitely), and
  failed open when it was missing or malformed. Requiring the newest asof to be
  today's date only checked the filename — asof is the point in time being
  asked about, not the moment of asking, and
  `129AC0000000089_2026-04-01.json` was written on 2026-03-26. This mattered:
  10 of 12 laws were summarised from text older than their latest enforced
  revision, and every 刑法 snapshot predated the 2025-06-01 merger into 拘禁刑,
  so the prompt asked for current law while handing over repealed penalty names
  and banning their use in the same breath. A failed fetch raises rather than
  falling back to an older file, "today" is Asia/Tokyo (these are Japanese
  enforcement dates), and main() refuses to save if the JST date changed while
  the model was answering.
- **An explainer item is one enforced diff whose 本則 changed, never one
  amending law** (`docs/issue-35/spec.md`). Matching amendments by title folded
  distinct laws that share one (11 of 13 laws), and an amending law could only
  be grounded by one stage: a 附則-only stage went to the model as 「本則は変わらない」
  while its 本則 was still pending (公益通報者保護法, days before 12/1). A diff
  says what changed on its own day and nothing more. Skipped: pending entries
  and diffs, diffs with no 本則 change, and diffs whose tables changed
  (`raw_tables_changed`; `diff.SHIPPED_WITH_TABLE_CHANGES`, empty since #56). The model writes only per-item prose — an
  intro and FAQ written over the whole law generalised past the items
  (「制度の仕組み自体は大きく変わらない」) — and the page writes the intro and
  the 「{generated_on}時点で施行済み」 note from `frontend/lib/pending.ts`.
  `validate_explainer_shape` rejects 予定/見込 and **any date or year at all**
  (the page prints each item's date; telling future from past in free text
  failed twice, one notation at a time — 令和, 「2026（令和8）年」, 十二月一日),
  while durations and counts (2年以内, 小学3年生) pass. It also runs over shipped
  data, and fails closed on legitimate prose too (建築基準法's evidence says
  「見込まれる中」, so a run may need a retry). `validate_explainer` adds two
  checks that need the evidence: the model's item count before normalising, and
  that every field naming 過料 keeps 「正当な理由」 when the evidence has it. A law
  with no such diff ships no explainer.
- Annotations are cached by a fingerprint of model + prompt version + prompt
  text. Changing a prompt means bumping `PROMPT_VERSION` in `annotate.py`.
- `articles.py` reuses those annotations beside **today's** text, so it adds a
  version-agreement gate on top (spec §4): the note ships only when today's body
  equals the diff's `paragraphs_after` and names no abolished penalty. 36 of 163
  pages ship with no explanation — that is the gate working. Three of its rules
  exist because the same failure was shipped once each, and all three are the
  same shape — **a lossy representation compared against itself, or a decision
  keyed on the amendment's recorded `type` instead of on the text**:
  - An article whose body is only 「削除」 is a tombstone however the amendment
    was typed (e-Gov records some repeals as `modified`, replacing the body
    *with* that word). `_DELETED_BODY` / `TOMBSTONE_STATUSES` hold that rule
    once; never compare against the status literals directly.
  - `diff.format_paragraph` collapses every table to `LOSSY_TABLE_MARKER`
    (`[表]`), so a table-only amendment would compare equal. The gate fails
    closed when either side carries the marker.
  - Whether a history card describes the text *before* or *after* an amendment
    is decided in Python from that change's own paragraphs (`summary_basis`),
    never from `type`, and the penalty check runs against the side it names.
    The frontend renders the field and falls back to 改正直前, the weaker claim.
  - An article removed outright (a branch number cut with no 削除 body and no
    range left behind — 建築基準法 第七十七条の五十九の二) gets no page and is
    listed in `removed_articles`. Only when the latest diff says deleted AND no
    node or range sits at that number; anything else unfound still stops the run.
- **A diff names its own amendment, and every consumer reads it from the diff.**
  Several laws can take effect on one day (刑法 2025-06-01: the 拘禁刑 merger
  plus a 刑事訴訟法 amendment), and one diff cannot tell their changes apart.
  `diff.py` writes every one of them (`amendment_law_titles`, one per revision,
  not per title), the pr_summary and explainer prompts forbid attributing a
  change to one law, and such a diff carries no proposer (`enrich.diff_proposer`
  counts same-day timeline entries). Patching consumers one at a time leaked
  twice in review before this was made the rule.
- **Tables are in the diff and on its page** (#54, #28). `diff.py` renders an
  article's 条文中の表 as `｜cell｜cell｜` lines, and `table_changes` lists per
  location (article, 附則 block, or `appdx` = all 別表 pooled, because pairing
  them by title or content mis-paired) the cells added/removed —
  TableColumn text with whitespace removed, as a multiset — plus a `-`/`+` view
  for 別表 that are Items rather than cells. A pair whose tables changed is
  written by default; the /diff page draws every entry not already on an
  Article's card (`frontend/lib/table-changes.ts`), and a 別表 change is never
  called 「附則のみ」. Such a diff gets no pr_summary, an entry holding a table
  (`diff.table_entry_keys`) no note but `annotation_withheld`; explainer skips
  it, pending.py withholds it (#56).
  `format_paragraph` keeps `[表]` by default because `articles.py` renders
  today's text with it, so its version gate stays closed on a table article.
- A diff's proposer is copied from its timeline entry (searched by promulgation
  year); searching NDL by the diff's enforcement year found another year's bill
  for titles that pass every year.
- **A pending (not yet enforced) diff carries no AI prose and grounds nothing**
  (`docs/pending-amendments/spec.md`). `pending.py` publishes it directly with a
  `pending` block; `annotate.refuses_pending` refuses it; `explainer.select_changes`
  skips it (and every pending entry); `articles.collect_changes`
  skips it even past its date. Its date may be a 政令 deadline (e-Gov then sets
  `amendment_scheduled_enforcement_date` and a comment, and copies the scheduled
  date into `amendment_enforcement_date`), so a pending title carries a date only
  when e-Gov fixed it (no comment; else 「施行日未確定」, #51), never says
  「…に施行」, and every 未施行 claim is dated ("{generated_on}時点で未施行") — a
  static page is not rebuilt when the date passes. All of that wording lives in `frontend/lib/pending.ts`.
  The D-1 text already contains every amendment scheduled before D, so it is not
  today's law; `unenforced_before` lists them and the page says so. Freshness is
  judged by content: `--check` rebuilds and compares, because e-Gov updates a
  pending revision's text without changing its id.
- A cross-reference links only when the label resolves to exactly one article:
  a ref naming several (`MULTI_ARTICLE_CONNECTIVES`) stays plain text, so does
  one whose tail after the alias (label or Arabic `display_num`) is not on the
  `_SINGLE_ARTICLE_TAIL` allowlist (#72: 第7条と第8条, ノ四, 以下), and a
  `context` sentence survives only when its target's own page kept its summary.
  A missing link is fine; a wrong one is the failure this feature most fears.

Hand-written copy is the blind spot of all of the above: `frontend/lib/law-seo.ts`
supplies a page's `<title>` tail and meta description, and no validator sees it.
Its legal claims must be written from the article text in `frontend/public/data/`,
with the conditions intact — 「怠ると過料」 for 「正当な理由がないのに怠ったときは
十万円以下の過料」 is the same class of error as an abolished penalty name. Facts
the page already computes (the amendment count) belong in the template, not in
the prose. `assertLawSeoOverridesValid` fails the build on an unknown law id or a
blank field, because a typo would silently revert a page that took months to rank.

## Key Concepts

- **law_id**: e-Gov identifier (e.g., `129AC0000000089` = Civil Code)
- **asof**: Point-in-time parameter for the API — returns the law as enacted on that date
- **Article (条)**: Primary unit of comparison; diffs are computed per-article
- **Section path**: Hierarchical location (Part > Chapter > Section) of each article
- **本則 / 附則**: e-Gov numbers the 附則 (supplementary provisions) of each
  amending law from 1 independently of the main text, so a flat map keyed by
  article number lets 附則第一条 overwrite 本則第一条. `diff.py` therefore keys
  附則 as `suppl_<AmendLawNum>_<num>` (`suppl_key`), carries `is_suppl` and
  `amend_law_num` on every entry, and refuses a duplicate key rather than
  dropping an article. Every change count is 本則-only, on both sides: the
  frontend's `mainChangeCounts` and the published JSON's
  `stats.added/modified/deleted` (`compute_stats` in `diff.py`; `stats.suppl` is
  how many 附則 entries there are, and a per-type breakdown of them is
  deliberately not published). 附則 is not merely procedural — 労働基準法
  附則第138条 was the whole substance of its own amendment.

## Git Conventions

- **Conventional Commits**: `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`, `test:`
- **Branch strategy**: Direct to main for now; PRs for larger changes

## Coding Conventions

- TypeScript strict mode for frontend
- Code comments in English
- User-facing text in Japanese
- Tailwind CSS for styling
- Python: type hints, f-strings, pathlib for file paths

## Data Pipeline Flow

```
e-Gov API v2  →  fetch.py (raw JSON)  →  diff.py (structured diff)  →  frontend/public/data/

articles.py reads the shipped diffs back and pairs each amended article with
today's text, fetched in the same run  →  frontend/public/data/articles/
```

## API Notes

- e-Gov Law API v2 base URL: `https://laws.e-gov.go.jp/api/2`
- No authentication required
- Law text is structured XML represented as JSON (`tag`/`attr`/`children` tree)
- `GET /law_data/{law_id}?asof=YYYY-MM-DD` for point-in-time retrieval
- `GET /law_revisions/{law_id}` for amendment history
- Law texts are not copyrighted (Copyright Act Article 13)
