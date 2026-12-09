# #56 保留 13 件を表の差分つきで公開する — 条文ごとの説明の範囲を絞る

## 目的

表の変更を含む 13 件の差分を公開する（公開済みの 2 件は作り直す）。
いまの `annotate.refuses_tables` は、表の変更を含む差分を丸ごと拒否する。このままでは次の 2 つが起きる。

- 13 件のどの条文にも、AI の説明が付かない
- `articles.py` が「説明の無い変更」で止まり、条文ページを作れない

## 決めたこと（案 A）

どちらの規則も、`table_changes` を持つ差分か、表に関わる条文を持つ差分に適用する（表が変わらなくても、表の行は構造を落としているため。Gate2 r2・Gate3 の指摘）。公開中の差分で、これに新たに当たるものは 0 件。

| 対象 | 扱い |
|---|---|
| 差分全体の要約（pr_summary） | 作らない。入力に残っていれば消す（`annotate.withholds_pr_summary`） |
| 条文ごとの説明（表に関わる条文） | 作らない。入力に残っていれば消し、`annotation_withheld: "table"` を書く |
| 条文ごとの説明（それ以外の条文） | 作る。ただし別表が同じ日に変わった差分では、「別表も変わったが、中身は渡していない。別表について書かない」とプロンプトに書く |
| 条文ページの改正履歴カード | 説明の欠けは、旗のある改正に限って許す（条文単位ではなく改正単位）。カードと /diff の条文カードには、決まった文言を出す |

pr_summary を作らない理由: プロンプトの根拠は `diffs` だけで、別表を持たない。
表に関わる条文の説明を作らない理由: lines の表の行は、結合セルなどの構造を落としている。

**表に関わる条文**: 次のどちらかに当たるエントリ（`diff.table_entry_keys` の 1 か所で判定する）。

- `lines_before` / `lines_after` のどこかに `｜` か `[表]` がある（号の中の表は `　｜` で始まるため、行頭では判定しない）
- `article_num` が `table_changes` の `location` にある（List などの下の表は、｜ の無い平文になるため）

13 件の 107 エントリでは 3 条が該当する: 335AC0000000105 95_6、345AC0000000048 104_21、425AC0000000027 30。

## 守ること（不変条件）

- I1: 表に関わる条文には AI の説明を付けず、旗を付ける。旗は判定結果と一致する
- I2: 表の変更を含む差分には pr_summary を付けない
- I3: 旗の無い改正で説明が欠けていれば、条文ページの作成は今までどおり止まる
- I4: 説明の無いカードは空欄にしない。文言は frontend の 1 か所に置く
- I5: 未施行の差分には、今までどおり何も付けない
- I6: `SHIPPED_WITH_TABLE_CHANGES` を空にする

I6 で空にするのは、作り直して公開するので例外として残す理由が無いため。

## 不変条件が破れうる場所

| 不変条件 | 場所 | 守り方 |
|---|---|---|
| I1 | `annotate.py` main の条文ループ・保存（作成、再利用、入力に残った説明） | 単体テスト |
| I1 | 公開データ | `test_shipped_data` に検査を追加（判定を lines と table_changes から計算し直して旗と照合） |
| I2 | `annotate.py` main の pr_summary の作成と保存 | 単体テスト ＋ `test_shipped_data` |
| I3 | `articles.py` `collect_changes`（旗をコピー）・`validate_articles` | 単体テスト ＋ `test_shipped_data`（ページの旗を、公開中の差分の旗と照合） |
| I4 | `article-history.tsx`・`diff-viewer.tsx`・文言の置き場所 `frontend/lib` | build |
| I5 | `annotate.py` main の `refuses_pending`（順序を変えない） | 既存テスト |
| I6 | `diff.py`・`tests/test_articles.py` | 既存テスト |
| その他 | `test_shipped_data` の `KNOWN_SINGLE_TITLE_SAME_DAY`（作り直しで 2 法の名前が付いた）・`EXPECTED_MOVED`（345AC 122_2 が移動。条文を見て確かめてから足す）、`test_diff_tables_default` の拒否テスト、CLAUDE.md の該当の 1 文 | — |

## 相互参照の一覧

他の条文の説明を作るときに渡す「変更条文の一覧」から、表に関わる条文を除く（`annotate.related_articles_context`）。
この一覧の行は他の条文の説明の根拠になり、/diff の参照の一言説明にも出るため（Gate3）。

## やらないこと

- 表の変更を根拠にして、pr_summary や表に関わる条文の説明を作る（別 issue）
- explainer の対象にする（`raw_tables_changed` で今までどおり外す）

## 受け入れコマンド

```
uv run pytest
uv run python scripts/check_tables_houritsu.py   # 13 件を含めて exit 0
uv run python scripts/annotate.py <13 件>         # どれも exit 0。旗が付くのは 3 条だけ
uv run python scripts/articles.py <4 法令>        # exit 0
cd frontend && npm run build
```

## 既存の仕組みの調査

説明の欠けを許す仕組みは無い。未施行の差分は、条文ページの対象から外すことで同じ問題を避けている（`collect_changes`）。
施行済みの改正を履歴から外すと、改正の数が実際より少なく見える（案 B として却下済み）。
