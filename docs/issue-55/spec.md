# #55 houritsu とのセル照合（spec）

親: #53（M2）。上位の目的: 表の変更を含む差分を、人が公開を決める前に（#56）、独立したデータで機械的に確かめる。誤った OK がいちばん重い失敗。

## 入出力

`uv run python scripts/check_tables_houritsu.py [差分ID または JSON のパス ...] [--no-fetch]`

| 項目 | 内容 |
|---|---|
| 入力 | 差分 JSON。省略時は `data/diffs/` と `frontend/public/data/` の全差分（同じ ID は `data/diffs/` を優先）から `pending` を持つものを除いたもの（除いた件数を 1 行出し、終了コードには影響させない）。`table_changes` が無ければ空として比べる |
| 照合相手 | houritsu。`git clone --filter=blob:none` で `data/houritsu/`（.gitignore に追加）に置き、毎回 `git fetch` して `origin/main` を読む |
| 人が受け入れた記録 | `scripts/table_check_accepted.json`: 差分 ID → ハッシュと理由。ハッシュは `table_changes` と、受け入れた `UNVERIFIED` の指摘の一覧の両方にかける（houritsu 側に新しい指摘が出たら受け入れは外れる） |
| 出力 | 差分ごとに 1 行の状態と、不一致の内容（件数と例 5 つまで） |

| 状態 | 意味 | 終了コード |
|---|---|---|
| `OK` | セルと行の増減が両側で一致し、説明できない変更が無い | 0 |
| `ACCEPTED` | `UNVERIFIED` だが、同じハッシュで受け入れの記録がある | 0 |
| `MISMATCH` | セルか行の増減が一致しない | 1 |
| `UNVERIFIED` | セルでも行でも説明できない変更がある | 1 |
| `NO_COUNTERPART` | `pending` を持つ、ファイルかその日のコミットが無い、版の ID が合わない | 1 |

終了コード 2: 入力 0 件・引数の誤り・clone や fetch の失敗・履歴に分岐がある・読めない HTML（閉じない `<td>` など）。

## 照合の手順（差分 1 件）

1. 差分 JSON から `law_id`・施行日 D・`revision_before`・`revision_after` を読む。`pending` があれば `NO_COUNTERPART`
2. houritsu の `laws/*/*/<law_id>.md` に触れたコミットのうち、author date を日本時間にした日付が D のものを、履歴の順（`git log --reverse`）に集める
3. 範囲は「先頭のコミットの親」から「末尾のコミット」まで
   - 親の frontmatter の `revision_id` = `revision_before`、末尾の `revision_id` = `revision_after`。外れたら `NO_COUNTERPART`
4. 両端のファイル全体を `git show` で読み、`<tr>` ごとに `<td>` の列を取る
5. セルの正規化: タグを除き（ルビの読みは残す）、実体参照を戻し、空白をすべて除く
6. houritsu 側（両端の多重集合の差）: セル、行（正規化したセルの組）、（属性, 文字列）の組、別表・別記・様式・付録の見出し（深さを問わない）の区画で `<table>` の外にある行
7. lex-diff 側（全場所の合計）: セルは `cells_added` / `cells_removed`。行と表の外の変更は、`diff` のうちヘッダ 2 行（`diff[:2]`）と `@@`・空白で始まる行を除いた `+` / `-` 行で、`｜` で始まる行が行（数えるのは生の行数）、それ以外が表の外の変更
8. 判定（上から順に）
   - セルか行の増減が一致しない → `MISMATCH`（行の並べ替えもここに入る）
   - lex-diff に表の外の変更がある → `UNVERIFIED`
   - houritsu に別表の区画の表の外の変更がある → `UNVERIFIED`
   - ある文字列 t で、Σ_属性 |Δ(属性, t)| > |Δ(t)| → `UNVERIFIED`（属性だけの変更）
   - それ以外 → `OK`

## 守ること（不変条件）

| | 不変条件 |
|---|---|
| I1 | 照合できないもの（入力 0 件・相手なし・版の ID 不一致・`pending`）を終了コード 0 にしない |
| I2 | 両側のセル文字列の正規化が同じ（空白除去・ルビの読みを残す・`<td>` だけ） |
| I3 | houritsu 側の範囲は lex-diff の前日→当日と同じ版の組（ID で確かめる） |
| I4 | 読み取りのみ。`frontend/public/data/`・`data/diffs/` に書かない |
| I5 | セルと行で説明できない変更は、人の受け入れの記録が無い限り終了コード 0 にしない |
| I6 | lex-diff が表の変更を見落とした差分（`table_changes` なし）も比べる対象に入る |

## 不変条件が破れうる場所

| 不変条件 | 場所 | 理由 |
|---|---|---|
| I1 | 新スクリプトの入力の収集・手順 1〜3 | 空の集合を返すと、lex 側も空なら一致してしまう |
| I2 | `scripts/diff.py:482` `table_cells` | lex 側のセル正規化。`extract_text` は `Rt` を残す（`scripts/lawtext.py:10`） |
| I2 | `scripts/diff.py:548` `table_lines` | lex 側の行。セルは `strip()` だけなので、比べる前に空白を除く |
| I2 | 新スクリプトの手順 4・5 | `<br>`・入れ子のタグ・実体参照・閉じない `<td>` |
| I3 | 新スクリプトの手順 2・3 | UTC の日付は 1 日ずれる（author date は前日 15:00Z）。同じ日のコミットは時刻が同じなので、順は履歴で決める |
| I5 | 新スクリプトの手順 7 | `diff` のヘッダ（`--- 旧 …` / `+++ 新 …`）を変更行と数えると全件 `UNVERIFIED`。`---` で始まる除外は `--` で始まる削除行も消す |
| I5 | `scripts/diff.py:606` `_without_attrs` | lex 側は属性の変更を見ない。houritsu 側の（属性, 文字列）の組で拾う |
| I5 | `scripts/diff.py:608-609` | 全場所を合わせて比べる。場所をまたぐ移動は lex 側だけに増減が出て `MISMATCH` に倒れる |
| I6 | 新スクリプトの入力の収集 | `table_changes` を持つものだけ集めると、見落としが対象から外れる |
| I4 | 新スクリプト全体 | 出力は標準出力だけ |

## やらないこと

- houritsu をデータ源にしない（表示は lex-diff の差分のまま）
- CI で houritsu と比べない（テストは fixture で動かす。実データとの比較は公開前に手で実行する）
- 場所（条・附則・別表）ごとの取り違えの検出。全場所の合計で比べる（場所の対応付けは #54 で 2 回取り違えた）
- 公開済みの 2 件（`SHIPPED_WITH_TABLE_CHANGES`）の作り直しと、13 件の公開（#56、人が決める）
- 同じ日の改正を改正法ごとに分けること（#28 の別論点）
- 条文の中の表で、`<table>` の外に描かれる題名・備考の変更の検出（houritsu 側では見ない。Gate2 の実測で、`table_changes` の無い差分 73 件を作り直して 0 件だった）

## 受け入れコマンド

1. `uv run pytest` が通る。ネットワークと clone を使わない。`tests/fixtures/` に、道路交通法 2026-04-01 の差分 JSON（`table_changes` 入り）と houritsu の両端の抜粋を置く。テストは次を含む
   - 正規化: ルビ・実体参照・`<br>`・空白
   - 日本時間の日付の境界、版の ID の不一致・`pending` で `NO_COUNTERPART`
   - 差分 JSON の写しを変えると `MISMATCH`: 重複セルの減を 1 つ消す・架空のセルを足す・2 行のセルを入れ替える
   - `UNVERIFIED`: `｜` で始まらない変更行を足す・houritsu 側の `rowspan` だけを変える。`--` で始まる削除行を足すと `MISMATCH` か `UNVERIFIED`（消えない）
   - `table_changes` の無い写しで `MISMATCH`、受け入れの記録と同じハッシュで `ACCEPTED`、違うハッシュで `UNVERIFIED`
   - 入力 0 件で終了コード 2、既定の入力で `pending` の差分は終了コードに影響しない
2. 13 件を `diff.py` で `data/diffs/` に作り、引数なしで実行して終了コード 0（`UNVERIFIED` が出たら、人が読んで受け入れの記録に足すか直すかを決める）

## 既存の仕組みの調査

- e-Gov API v2: 版ごとの本文だけで、差分は無い
- lex-diff 内: 表の差分を別の方法で確かめるものは無い
- houritsu: 照合相手として使う。データ源にしない理由は #28 の 2026-11-12 のコメント
