# 段階施行の読み替えを注記する — 仕様（1ページ）

## 要は何

改正が段階的に施行されると、ある期間だけ、本文がその版に無い条・項を指すことがある。その間の読み方は、改正法の附則が「…中「X」とあるのは「Y」とする」の形で定めている。

e-Gov の本文には読み替えが入っておらず、lex-diff も本文をそのまま出している。そこで、**人が確かめて登録した読み替えを、確かめた版の本文に、附則の原文で添える**。同じ条にある AI の解説は、その版に無い条を前提に書かれているので出さない。

発見と測定は #31（2026-12-09、15 法令・109 差分で 3 件）。

| 法令・条 | 本文が指す先（その版に無い） | 附則 | 本文が指す先がある版 |
|---|---|---|---|
| 外為法 第69条の4 | 第27条の4・第28条の4 | 令和8年法律第30号 附則第4条 | 2027-01-04 から |
| 不動産登記法 第16条第2項 | 第76条の4・第76条の6 | 令和3年法律第24号 附則第6条 | 2026-04-01 から |
| 個人情報保護法 第186条 | 第27条第8項 | 令和8年法律第56号 附則第3条 | 2028-07-16 から（政令で定める日。未確定） |

### 決まったこと（2026-12-09）
- ユーザー確定（Q1〜Q4、推奨どおり）
  - 注記を付けるきっかけは「本文がその版に無い条・項を指す」こと
  - 附則の裏付けが無ければ注記を出さない
  - 決まった文面と附則の原文で示し、読み替えた本文は組み立てない
  - 条文ページと差分ページ（未施行を含む）の両方に出す
- 手段の差し替え（ユーザー確定）
  - Gate2 で同じ根の指摘が 2 回出たため、附則の文を条に結び付ける処理と、他の法令の参照を除く処理を、人の確認に置き換える
  - 確定していない日付は書かない
- Gate2 は 3 回で打ち切った（PASS ではない）
  - 3 回目の high 4 件と medium 以下は、この版に反映した
  - 反映後の仕様は再レビューしていない。Gate3 で確かめる

## 既存の仕組みの調査

読み替え（`とあるのは`）を扱うコードは scripts/・frontend/ のどこにも無い。段階施行に関わるのは `pending.unenforced_before` だけで、条文の中身には触れない。

手で管理する一覧の前例は `diff.SHIPPED_WITH_TABLE_CHANGES` と `frontend/lib/law-seo.ts`（ビルド時の検査つき）。解説を出さない前例は `annotation_withheld`／`description_withheld`（値は Python が決め、文面は `frontend/lib/` の 1 か所に置く）。

## 登録の一覧（新規 `scripts/staged_readings.json`、コミットする）

ファイルの形は `{"entries": [...], "rejected": [...]}`。`rejected` は走査の候補のうち人が対象外と判断したもので、`law_id`・`amend_law_num`・`kind`・`num`・`x`・`reason` を持つ。`entries` の 1 件の内容は次のとおり。
- `law_id`、`article_num`（本則の条）
- `xs`: 附則の「X」のうち、この条に掛かるもの（1 つ以上）
- `refs`: `[{label, article, paragraph | null}]`
- `suppl`: `{amend_law_num, kind: article | paragraph, num}`、`sentence`（附則の `<Sentence>` ノード 1 つの全文）
- `law_revision_ids`: 人が確かめた版の id（この版でだけ注記を出す）
- `confirmed_on`

`readings.py --add` が `sentence`・`xs`・版の id を data/raw から転記した雛形を出す。人はそれを確かめて `refs` を書き、`readings.py --validate` で検査する。新しい版が出たときは、`--scan` が報告した版を人が確かめてから id を足す。

一覧に無い版で条件 2〜4 が成り立つときは、注記を付けずに進めず、生成を止める（`refuse_unconfirmed`）。止める場所は diff.py・pending.py・articles.py・`--backfill` で、人が版を確かめて id を足すまで再開しない。止めないと、期間中の版で注記が消え、無い条を前提にした解説が戻ってくる。

## 判定（Python、`scripts/readings.py`、LLM 不使用）

ある版の本則の 1 条について、その法令・条の登録項目ごとに、4 条件がすべて成り立つときだけ注記を 1 件付ける。
1. 版の `law_revision_id` が `law_revision_ids` に入っている
2. `xs` のすべてが、出荷する本文（差分は `paragraphs_after`、条文ページは `current.paragraphs`）の連結にそのまま現れる
3. `refs` のすべてが、その版に無い
   - 条の判定を先に行う。本則の索引に無いことが条件
   - 範囲キー「a:b」は、番号が両端の間に位置で入れば「ある」と数える。分解できない範囲も「ある」と数える
   - 「削除」だけの条も「ある」と数える（失敗側に倒す）
   - 項は、条がある場合に限り、`Paragraph@Num` の最大値を超えていること
4. その版の附則のうち、`AmendLawNum`・`kind`・`num` が一致するものに、`sentence` と全文が等しい `<Sentence>` がある

`law_num_label`（例: 令和8年法律第30号）は Python で `amend_law_num` から変換する。変換できなければ注記を出さない。

注記が無ければ、キーは書かない（`table_changes` の前例。再生成の結果を変えない）。

### 注記と同じ条の AI 解説（Gate2 計画レビューで変更）
データの解説は消さず、**表示の段で隠す**。データから消すと、期間外の正しい版（不動産登記法 第16条の今日のページ）まで解説を失うため。
- 差分ページ: `staged_readings` を持つ entry の解説（`annotation`）を出さず、理由を 1 行出す
- 条文ページ: `current_readings` があるときだけ、現行の解説と関連条文を出さない（articles.py が Python で決める）
- 条文ページの変更履歴カード: その差分の entry が `staged_readings` を持てば、その説明を出さない（`collect_changes` が運ぶ）
- explainer と pr_summary は作り直さない。参照先の条名を書いていないことを、出荷データのテストで確かめる

## 不変条件（壊したら失敗）

1. **登録に無い注記を出さない。** 登録があっても、4 条件のどれかが欠ければ出さない
2. **注記は、判定した版の本文にだけ付ける。** 差分ページはその差分の改正後の版、条文ページは同じ実行で取得した今日の版
3. **書くのは、その版で確かめた不在と附則の原文だけ。** 施行日・期間・「未施行」は書かない
   - 注記と矛盾する AI の解説は出さない
4. **再生成で消えない・食い違わない。** 書き足しで変えてよい項目は `staged_readings` だけ

## やらないこと

- 自動の登録
- 用語の読み替え（参照先がその版にある型。個人情報保護法 第181条「措置命令」など）
- 期間の解釈、日付の表示、読み替えた本文の表示
- AI の文章の書き換え（出さないだけ）
- トップページのプレビューと、条文ページの「最新の改正」ブロック（`article-latest-change.tsx`）への表示

## 表示（文面は `frontend/lib/readings.ts` の 1 か所）

- 差分ページ: 本則の差分カード（`ArticleDiffCard`）の、解説の位置に出す
  - 「改正後の本文が指す{label の列挙}は、この版にはありません。{law_num_label} 附則第{num}{条|項}は次のように定めています。」に続けて `sentence` を引用する
- 条文ページ: 今日の本文（`ArticleText`）の直下に出す
  - 文面の書き出しを「この本文が指す」にする
- 解説を出さない理由は 1 行で書く。例:「この条文の解説は、この版に無い条を前提にしているため表示していません。」

## 変更点の一覧（不変条件を破りうる場所）

| # | 場所 | 不変条件 | 対処 |
|---|---|---|---|
| E1 | `scripts/diff.py:703` `build_diff_document`（`pending.py:188` も同じ関数を使う） | 1, 2 | `after_data` と `paragraphs_after` で判定する |
| E2 | `scripts/annotate.py` | 4 | 変えない。annotate を再実行しても `staged_readings` が残ることを単体テストで固定する |
| E3 | 新規 `readings.py --backfill` | 2, 4 | 登録にある法令の公開済み差分（施行済み・未施行）に、frontend の JSON と `data/diffs/X.json`、あれば `X.annotated.json` へ書き足す。書く前に、raw の id が `revision_after` と等しいことと、`diff.find_articles` で作った条の段落が `paragraphs_after` と等しいことを確かめ、違えば止める |
| E4 | `scripts/pending.py:206` `comparable` | 4 | 除外しない。E3 の後に `--check` が 0 で終わること |
| E5 | `scripts/articles.py:693` `build_law_articles`・`:115` `collect_changes`・`:882` `validate_articles` | 2, 3 | 今日の版から判定する。`current_readings` があれば現行の解説と関連条文を出さない。履歴カードに `staged_reading` の印を運ぶ。検査を足す |
| E6 | `scripts/explainer.py`・pr_summary | 3 | 変えない。出荷データのテストで、参照先の条名が文中に無いことを確かめる |
| E7 | `frontend/lib/types.ts`・`diff-viewer.tsx:31,117,136`（117 は見出しの AI 要約。注記があれば出さない）・`article/[articleSlug]/page.tsx:112` | 3 | `staged_readings?` と `current_readings?` を読む。`article-latest-change.tsx` には渡さない |
| E8 | `frontend/lib/readings.ts`（ビルド時の検査） | 1, 3 | 注記ごとに、label が本文に含まれること、sentence が「とあるのは」を含むこと、附則の entry でないこと、条文ページなら status が present であることを確かめる。満たさなければ build を失敗させる |

## 受け入れ条件

```bash
uv run pytest
cd frontend && npm run lint && npm run build
uv run python scripts/readings.py --scan     # 公開前（CI では走らない）。今日の版は同じ実行で取得する
uv run python scripts/pending.py --all --check
```

### `tests/test_readings.py`
- fixture は、その版の対象の条、附則、本則の全 `Article@Num` と各条の `Paragraph@Num`（属性だけ）
- 陽性: 3 件で注記が 1 件ずつ出る
- 陰性: 陽性を 1 か所変えて作り、どの条件で落ちたかまで確かめる
  - 版の id が一覧に無い（条件 1）、x が無い（条件 2）
  - 参照先がある（後の版）、27_4 と範囲 27:28、「削除」だけの条、項が足りている（条件 3）
  - sentence が 1 文字違う、附則の番号が違う（条件 4）

### 登録の一覧の検査（pytest と `--validate`）
- 法令 id が既知で、項目が空でない
- sentence が各 x について `「{x}」とあるのは` を含み、対象の条の見出し番号（例: 第六十九条の四）を含む
- 各 label が、いずれかの x に含まれる
- label を漢数字から数に機械で変換した結果が、`article`・`paragraph` と一致する

### `tests/test_shipped_data.py`
- 出荷された注記の版の id が、どれも登録の `law_revision_ids` に入っている
  - 差分は `revision_after`、条文ページは `source` の id で照らす
- 網羅: 登録の版の id を持つ出荷差分・条文ページで、対象の条があれば注記がある（再生成で落ちたら気付く）
- 注記がある条文ページは、現行の解説が無く、`related_articles` が空
- 注記を持つ差分の pr_summary と、その差分を項目に持つ explainer の文に、`refs` の条名が無い

### その他
- `--backfill` の前後で、許した項目以外の JSON が一致する
- `--scan` の候補は附則の側から取る
  - 対象: 「「X」とあるのは」の X が、ある版の本則の条にそのまま現れ、X の中の条・項がその版に無いもの
  - 登録にも `rejected`（鍵は law・AmendLawNum・附則番号・x）にも無ければ、終了コード 1 にする
  - 登録済みでも、版の id が一覧に無い版で 4 条件のうち 2〜4 が成り立てば報告する
