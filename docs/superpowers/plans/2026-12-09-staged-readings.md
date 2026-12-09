# 段階施行の読み替え注記 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 人が登録した段階施行の読み替えを、4 条件を満たす版の本文（差分ページ・条文ページ）に附則の原文で添え、その版についての AI 解説は表示の段で隠す。

**Architecture:** 判定は新規 `scripts/readings.py` の純関数で、入力は版の要約（`version_view`）と登録の一覧。diff.py と articles.py が結果を JSON に書き、表示（frontend）と articles.py が「解説を隠す」を決める。AI 解説のデータは消さない（annotate.py・explainer.py は変えない）。公開済みの差分には `--backfill` で `staged_readings` だけを書き足す。

**Tech Stack:** Python 3.13（uv, pytest）、Next.js App Router + TypeScript strict。

**Spec:** `docs/staged-readings/spec.md`（Gate2 は仕様 3 回で打ち切り。計画の Gate2 1 回目の high 5 件をこの版に反映）

**Branch:** `feat/staged-readings`（PR にする）

## Global Constraints

- LLM を呼ばない。注記の事実はすべて Python で決める
- 注記の文面と「解説を隠す」理由の文は `frontend/lib/readings.ts` にだけ置く。施行日・期間・「未施行」を書かない
- 注記が無い entry・ページにはキーを書かない（`staged_readings` / `current_readings`）
- 登録に無い、または 4 条件のどれかが欠けたら 0 件（失敗側に倒す）
- 公開済み差分で書き足しにより変わってよいのは `staged_readings` だけ
- **import の向き:** `readings.py` のモジュール先頭は `lawtext` だけを import する。`articles` の helper は `version_view` の中で import する（`diff → readings → articles → diff` の循環を避ける）
- JSON の書き出しは既存の書き手にそろえる: `json.dumps(data, ensure_ascii=False, indent=2)`、末尾改行なし

## Review Focus

1. 登録の `refs.article` の打ち間違い → `validate_registry` が止める（Task 1）
2. 参照先が範囲キー「27:28」の中、または「削除」だけの条 → 「ある」と数えて 0 件（Task 1）
3. 期間外の正しい版（不動産登記法 第16条の今日のページ）の解説が消える → 消えないことを固定（Task 4）
4. diff.py → annotate.py の再生成で `staged_readings` が落ちる → 網羅テストで気付く（Task 7）
5. 循環 import → import 順を変えたテストで固定（Task 1）

---

### Task 1: 判定の核（`scripts/readings.py`）

**Files:**
- Create: `scripts/readings.py`, `scripts/staged_readings.json`（`{"entries": [], "rejected": []}`）
- Create: `tests/test_readings.py`, `tests/readings_tree.py`, `tests/fixtures/staged_readings/`

**Interfaces — Produces:**
- `REGISTRY_PATH: Path`、`load_registry(path=REGISTRY_PATH) -> dict`（`{"entries", "rejected"}`）
- `version_view(law_full_text: dict, law_revision_id: str) -> dict`
  - 形: `{"law_revision_id", "articles": {num: {"paragraphs": [int…], "tombstone": bool}}, "range_keys": [str…], "suppl": {"<amend_law_num>|<kind>|<num>": [sentence…]}}`
  - 本則の条は `articles.index_current_articles`、tombstone は `articles._body_is_only_deleted(articles.extract_article_body(node))`（body の dict を渡す）。範囲キーは `articles.is_range_num`
  - 附則は `SupplProvision@AmendLawNum` の下の `Article@Num`（kind=article。Chapter の下にあっても拾う）と、Article の外にある `Paragraph@Num`（kind=paragraph）。各 `Sentence` を `lawtext.extract_text` した文字列
- `ref_present(view, article: str, paragraph: int | None) -> bool`
  - 条を先に判定する。範囲キーは番号の位置で「間に入れば」ある（`articles.resolve_current` の位置比較と同じ考え方）。`range_members` が ValueError を出す範囲は「ある」
  - 項は条がある場合に限り `max(paragraphs)` と比べる
- `parse_ref_label(label: str) -> tuple[str, int | None]`（「第二十七条の四第二項」→ `("27_4", 2)`）
- `law_num_label(amend_law_num: str) -> str | None`
- `explain(view, law_id, article_num, body, entry) -> str | None`: 落ちた条件 `"revision" | "x" | "ref_present" | "sentence" | "law_num"`、成り立てば None
- `staged_readings_for(view, law_id, article_num, body, entries) -> list[dict]`（出力 1 件: `refs, amend_law_num, law_num_label, suppl_kind, suppl_num, sentence`）
- `body_text(paragraphs: list[dict]) -> str` = 段落の `text` を `"\n"` で連結
- `validate_registry(registry: dict, known_law_ids: set[str]) -> list[str]`
- `tests/readings_tree.py` の `make_tree(articles: dict, suppl: list) -> dict`（テスト用の合成木。Task 2・4・5 も使う）

- [ ] **Step 1: 合成木の helper と `version_view` の単体テストを書く**（実データから作らない。H5）
  - 範囲ノード「27:28」、「削除」だけの条、Num の無い Paragraph、附則の Chapter の下の Article、Article の外の附則 Paragraph をそれぞれ含む木で、`version_view` の各項目を等式で確かめる
- [ ] **Step 2: 判定のテストを書く**

```python
@pytest.mark.parametrize("case", ["324AC0000000228_2026-06-05", "416AC0000000123_2024-04-01", "415AC0000000057_2027-01-17"])
def test_registered_case_yields_one_note(case): ...  # fixture: 実データの view と body。refs の label が spec の表と一致
def test_later_version_is_refused():  # 2027-01-04 / 2026-04-01。id を一覧に足しても explain == "ref_present"
def test_unlisted_revision_is_refused():  # "revision"
def test_missing_x_is_refused():  # body から x を 1 字消す → "x"
def test_sentence_one_char_off_is_refused():  # "sentence"
def test_wrong_suppl_num_is_refused():  # "sentence"
def test_range_key_counts_as_present():  # 27_4 を消し range_keys=["27:28"] → ref_present True
def test_unparseable_range_counts_as_present():  # range_keys=["27:x"] → True
def test_tombstone_counts_as_present():
def test_paragraph_within_count_is_present():  # [1..8] → ("27", 8) True
def test_paragraph_beyond_count_is_absent():  # [1..6] → ("27", 8) False
def test_unknown_law_num_label_refuses():  # "law_num"
def test_parse_ref_label(): assert parse_ref_label("第二十七条の四第二項") == ("27_4", 2); assert parse_ref_label("第七十六条の六") == ("76_6", None)
def test_law_num_label():  # 令和八年六月五日法律第三〇号 / 令和三年四月二八日法律第二四号 / 令和元年… の 3 形
def test_validate_registry_unknown_law_and_empty_fields():
def test_validate_registry_catches_label_article_mismatch():  # article を "27_9" に
def test_validate_registry_requires_quoted_x_and_article_title():
def test_validate_registry_requires_label_inside_some_x():
def test_validate_registry_rejected_shape():  # rejected の必須キー欠け
@pytest.mark.parametrize("order", [("diff", "articles", "readings"), ("readings", "articles", "diff"), ("articles", "readings", "diff"), ("pending",), ("annotate",), ("explainer",)])
def test_import_order(order):  # 新しいプロセスで import し、合成木で version_view を 1 回呼んで 0 で終わる。`python scripts/articles.py --help` 相当の __main__ 起動も 1 件
```

  - 実データの fixture は木の断片（本則の全 `Article@Num` と各条の `Paragraph@Num`、対象の条の全文、附則）。Step 1 の前に、data/raw からこの断片を切り出す小さな helper（`--dump-fragment LAW DATE ARTICLE`）だけを先に実装する。登録項目（xs・sentence・refs）は fixture の中に手で書く（`staged_readings.json` は空のまま）。テストは断片を `version_view` に通してから判定する
- [ ] **Step 3: 実行して失敗を確かめる** — `uv run pytest tests/test_readings.py -v` → ImportError
- [ ] **Step 4: 実装する。** 判定は `explain` の順（revision → x → ref_present → sentence → law_num）。CLI は `--dump-view` と `--validate`（`validate_registry` を走らせ、エラーがあれば exit 1）だけ
- [ ] **Step 5: 成功を確かめる** — `uv run pytest -q` → 全件 PASS
- [ ] **Step 6: Commit** — `feat: 段階施行の読み替えを判定する readings.py を足す (#31)`

### Task 2: 差分の生成に組み込む（diff.py・pending.py）

**Files:** Modify `scripts/diff.py:703-779` と `main`、`scripts/pending.py`（`build_diff_document` の呼び出し）。Test `tests/test_diff_document.py`

- [ ] **Step 1: 失敗するテスト。** 合成木で `build_diff_document(..., registry_entries=[entry])` を呼ぶと、対象 entry に `staged_readings` が 1 件付く。既定（引数なし）ではどの entry にもキーが無い。附則と deleted の entry には付かない
- [ ] **Step 2: 失敗を確かめる**
- [ ] **Step 3: 実装。** 引数 `registry_entries: Sequence[dict] = ()`（既定は空。関数は I/O を持たないまま）。本則の added・modified の entry ごとに `staged_readings_for(version_view(after_data["law_full_text"], after_revision["law_revision_id"]), law_id, num, body_text(d["paragraphs_after"]), registry_entries)`。`version_view` は差分 1 件につき 1 回だけ作る。`diff.main` は `load_registry()["entries"]` を明示的に渡す。`pending.py` は `main` で 1 回読み、`process_law` → `_process_pair` の引数で運ぶ（`_process_pair` の中で読まない）
- [ ] **Step 4: 成功を確かめる** — `uv run pytest -q`。登録が空なので `uv run python scripts/pending.py --all --check` も exit 0
- [ ] **Step 5: Commit**

### Task 3: annotate.py の再実行で注記が残ること

**Files:** Test `tests/test_annotate_tables.py`（コードは変えない）

- [ ] **Step 1: テスト。** `staged_readings` を持つ entry に `attach_annotations(data, None, {"69_4": {...}}, withheld=set())` を当てても、`staged_readings` が等しいまま残り、`annotation` は付く（データは消さない方針）
- [ ] **Step 2: 実行** — PASS を確かめる。落ちたら annotate.py が entry を作り直している。そのときは止めて報告する
- [ ] **Step 3: Commit** — `test: annotate.py が staged_readings を残すことを固定する`

### Task 4: 条文ページ（articles.py）

**Files:** Modify `scripts/articles.py:104-124`（`collect_changes`）、`:693-880`（`build_law_articles`）、`:882-960`（`validate_articles`）、`main`（登録を読んで渡す）。Test `tests/test_articles.py`、`tests/test_shipped_data.py:624`

- [ ] **Step 1: 失敗するテスト**
  - 今日の木が陽性の版（合成木）なら、ページに `current_readings` が 1 件付き、`current_summary` が None、`related_articles` が空
  - 今日の木が期間外（参照先がある）で、**latest の entry が `staged_readings` を持つ**とき、`current_readings` が無く、`current_summary` と `related_articles` は今までどおり（不動産登記法 第16条の型。Review Focus 3。カードでなく `collect_changes` で空にすると `current_summary` まで消える退行を検出する）
  - 差分の entry が `staged_readings` を持つ変更の履歴カードは、`description_withheld == "staged_reading"`、`change_description`・`plain_summary`・`cross_references` が空
  - 表の印と重なれば `"table"` を優先する
  - tombstone のページには付かない
  - `validate_articles`: `"staged_reading"` を受け付ける。`current_readings` が present 以外にある、refs が空ならエラー
- [ ] **Step 2: 失敗を確かめる**
- [ ] **Step 3: 実装**
  - `collect_changes` は `staged: bool(entry.get("staged_readings"))` を運ぶ。カードを作る所で `staged` かつ表でなければ `description_withheld="staged_reading"` にし、説明・`plain_summary`・`cross_references` を空にする
  - `current_summary` の判定は変えない（latest の `plain_summary` を使う）。そのうえで `current_readings` があれば `current_summary=None`、`_refs=[]`
  - 期間中に新しい版が出た場合の検知（M4）: `articles.py` と `diff.py` は、`explain()=="revision"` で条件 2〜4 が成り立つ条を見つけたら、条と版の id を表示して exit 1 にする（人が確かめて id を足すまで出荷しない）。テストを 1 件足す
  - `test_shipped_data.py:624` の期待値を `annotation_withheld or ("staged_reading" if staged_readings else None)` に直す
- [ ] **Step 4: 成功を確かめる** — `uv run pytest -q`
- [ ] **Step 5: Commit**

### Task 5: 書き足しと走査（`readings.py --add / --backfill / --scan`）

**Files:** Modify `scripts/readings.py`。Test `tests/test_readings.py`

**Interfaces — Produces:**
- `backfill_doc(doc: dict, after_data: dict, entries) -> dict`: 判定結果で `staged_readings` を上書きし、0 件ならキーを消した新しい doc（登録を変えた後の再実行で古い注記が残らない）。`after_data` の id ≠ `doc["revision_after"]["law_revision_id"]`、または `diff.find_articles(after_data["law_full_text"])` の同じ条の段落 ≠ entry の `paragraphs_after` なら `ValueError`
- `scan_candidates(view, law_id, bodies: dict[str, str]) -> list[dict]`（鍵 `(law_id, amend_law_num, kind, num, x)`）

- [ ] **Step 1: 失敗するテスト**
  - `backfill_doc` の前後で、`staged_readings` を除いた JSON が一致する
  - id 違い・段落違いで `ValueError`
  - 合成木で `scan_candidates` が「「X」とあるのは」の X のうち、本則の条にそのまま現れ、X の中の条がその版に無いものだけを返す
  - 登録済みの古い注記を、0 件になる登録で backfill するとキーが消える
  - `--scan` の判定関数（`scan_report(candidates, registry, views) -> list[str]`）: `rejected` の鍵で除外される、未知の候補で 1 件以上返る、登録済みでも一覧に無い版で条件 2〜4 が成り立てば返る。main は 1 件以上で exit 1
- [ ] **Step 2: 失敗を確かめる**
- [ ] **Step 3: 実装。** CLI は次の 3 つ
  - `--add LAW ARTICLE AMEND_LAW_NUM KIND NUM DATE…`: 雛形を標準出力に出す（refs は空。人が書いて `--validate`）
  - `--backfill`: **登録にある法令の公開済み差分だけ**を対象に、frontend の JSON、`data/diffs/X.json`、あれば `X.annotated.json` に書く。raw は `data/raw/pending/{law}_{date}.json` を先に、なければ `data/raw/{law}_{date}.json`。raw が無ければ止める
  - `--scan`: 公開済み差分の改正後の版と、同じ実行で `fetch.fetch_law_data` から取った今日の版を走査する。登録にも `rejected` にも無い候補があるか、登録済みでも一覧に無い版で条件 2〜4 が成り立てば表示し exit 1
- [ ] **Step 4: 成功を確かめる** — `uv run pytest -q`
- [ ] **Step 5: Commit**

### Task 6: 画面（frontend）

**Files:** Create `frontend/lib/readings.ts`、`frontend/components/staged-reading-note.tsx`。Modify `frontend/lib/types.ts`、`frontend/components/diff-viewer.tsx:31-60`、`frontend/components/article-history.tsx:26`、`frontend/app/law/[lawId]/article/[articleSlug]/page.tsx:112,142`

- [ ] **Step 1: 型。** `StagedReading = { refs: {label: string; article: string; paragraph: number | null}[]; amend_law_num: string; law_num_label: string; suppl_kind: "article" | "paragraph"; suppl_num: string; sentence: string }`。`ArticleDiff.staged_readings?`、`ArticlePage.current_readings?`、`ArticleChange.description_withheld?: "table" | "staged_reading"`
- [ ] **Step 2: `readings.ts`**
  - `stagedReadingLead(r, where: "diff" | "article"): string`。書き出しは diff なら「改正後の本文が指す」、article なら「この本文が指す」。label は「・」で連結。続けて「は、この版にはありません。{law_num_label} 附則第{num}{条|項}は次のように定めています。」
  - `STAGED_NOTE_WITHHELD = "この条文の解説は、この版に無い条を前提にしているため表示していません。"`
  - `assertStagedReadings(readings, bodyText, ctx: {isSuppl: boolean; status?: string}): void`: label が bodyText に含まれる、sentence が「とあるのは」を含む、附則でない、status が present。違えば throw。呼ぶ場所は `lib/data.ts` の差分と条文ページを読む getter の中（ページごとに呼ばない）
- [ ] **Step 3: 差分カード。** `staged_readings` があれば注記を出し、`annotation_withheld !== "table"` なら `AnnotationCard` の代わりに `STAGED_NOTE_WITHHELD` を出す。**見出しボタンの要約（`diff-viewer.tsx:117-121` の `annotation.plain_summary`）も出さない**。判定は `hidesAnnotation(diff): boolean` を `readings.ts` に置き、両方がそれを使う
- [ ] **Step 4: 条文ページ。** `ArticleText` の直下に `current_readings`。`current_readings` があるとき、page.tsx:134-146 の「解説は未収録です」の枠には代わりに `STAGED_NOTE_WITHHELD` を出す。`ArticleHistory` は `"staged_reading"` で `STAGED_NOTE_WITHHELD`。page.tsx:142 の条件を `!c.description_withheld` に変える（M2）。`ArticleLatestChange` には渡さない
- [ ] **Step 5: ビルドが通ること** — `cd frontend && npm run lint && npm run build` → 成功
- [ ] **Step 6: ビルドが止まること（M5）。** 差分 JSON の 1 件に本文に無い label の `staged_readings` を、条文ページ JSON の 1 件に status が present でないページの `current_readings` を、それぞれ一時的に足して `npm run build` → 2 回とも失敗を確かめ、`git checkout` で戻す。出力を PR 本文に貼る
- [ ] **Step 7: Commit**

### Task 7: 登録・書き足し・出荷データの検査

**Files:** Modify `scripts/staged_readings.json`、公開済みデータ、`tests/test_shipped_data.py`

- [ ] **Step 1: 登録。** `--add` で 3 件の雛形を出し、附則の原文と本文を読んで `refs` を書く。`law_revision_ids` には期間中の公開済み差分の改正後の版と、外為法の今日の版の id を入れる。`readings.py --validate` → exit 0
- [ ] **Step 2: 出荷データのテストを書き、先に失敗させる**
  - 健全性: 出荷された注記はどれも登録の項目と一致し、版の id がその `law_revision_ids` に入る（差分は `revision_after`、条文ページは `source`）
  - 網羅（H4）: 登録の各項目について、`revision_after` の id が一覧に入る出荷差分で本則に `article_num` があれば `staged_readings` がある。条文ページも `source` の id が入れば `current_readings` がある
  - 注記がある条文ページは、`current_summary` が無く `related_articles` が空
  - 注記を持つ差分の `pr_summary` と、その差分を項目に持つ explainer の文に、`refs` の条名（漢数字形と算用数字形の両方）が無い
  - 登録が `validate_registry` を通る
- [ ] **Step 3: 書き足し** — `uv run python scripts/readings.py --backfill` の後、`git diff --stat` が外為法 2026-06-05・不動産登記法 2024-04-01・個人情報保護法 2027-01-17 の差分（frontend の 3 ファイル）だけであること。HEAD の JSON と、現 JSON から `staged_readings` を除いたものが一致することを Python で比べ、その出力を PR に貼る
- [ ] **Step 4: 条文ページ** — `uv run python scripts/articles.py 324AC0000000228 416AC0000000123`（個人情報保護法の 2027-01-17 は未施行で条文ページに出ない）。許す差分は `source`（asof・取得日時・版 id）、外為法 69_4 の `current_readings`・`current_summary`・`related_articles` と、69_4 を指す他の条の `context`、不動産登記法 16 の 2024-04-01 履歴カードの `staged_reading` だけ。これ以外が出たら止めて報告する。不動産登記法 16 の `current_summary` と `related_articles` は変わらない
- [ ] **Step 5: 確かめる**
  - `uv run pytest -q` → PASS
  - `uv run python scripts/pending.py --all --check` → exit 0
  - `uv run python scripts/readings.py --scan` → exit 0（候補は登録済みか、理由つきで `rejected`）
  - `cd frontend && npm run build` の後、`frontend/out` の外為法 2026-06-05 差分ページと 69_4 条文ページに注記の文と `STAGED_NOTE_WITHHELD` が出ることを grep で確かめる
- [ ] **Step 6: Commit** — 登録とデータを 1 コミット
- [ ] **Step 7: Gate3（`/code-gate`）と PR。** PR 本文に「Gate2: 仕様は 3 回で打ち切り（PASS ではない）、計画は 2 回目まで」を書く。#31 は参照だけにし、自動で閉じる語は使わない
