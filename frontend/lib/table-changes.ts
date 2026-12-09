import type { LawDiffData, TableChange } from "./types";

/** Shown where an article's AI note would be, when annotate.py withheld it
 *  because the entry holds a table (#56). The one place this wording lives. */
export const TABLE_NOTE_WITHHELD =
  "この条文は表を含むため、AI による説明を付けていません。変更の内容は条文の差分で確認してください。";

/** Table changes no article card already shows (#28).
 *
 *  diff.py writes an Article's own table as ｜cell｜ lines of that article, so
 *  an `article`-kind change whose article is in `diffs` is already on its
 *  card. Only that kind: a 附則 block's key (`suppl_…_本文`) is shared by the
 *  block's card and by its `provision`-kind tables, and a shared key is no
 *  proof the card holds the table. Everything else — every 別表 (`appdx`),
 *  any table outside an Article — is shown only through this list. Pure (no
 *  fs), so the client diff viewer can call it too. */
export function tablesOutsideArticles(
  data: Pick<LawDiffData, "diffs" | "table_changes">
): TableChange[] {
  const shown = new Set(data.diffs.map((d) => d.article_num));
  return (data.table_changes ?? []).filter(
    (t) => !(t.kind === "article" && shown.has(t.location))
  );
}

/** How many of those belong to the 本則 (別表 included), not to a 附則. */
export function mainTableCount(
  data: Pick<LawDiffData, "diffs" | "table_changes">
): number {
  return tablesOutsideArticles(data).filter((t) => !t.is_suppl).length;
}

/** What a page says when no 本則 article changed. "変更は附則のみ" was the
 *  only case before #28; a 別表-only amendment (マイナンバー法 2026-02-14)
 *  would have been called 附則-only while its 別表 changed. */
export function noMainArticleNote(
  data: Pick<LawDiffData, "diffs" | "table_changes">
): string {
  const tables = tablesOutsideArticles(data);
  if (!tables.some((t) => !t.is_suppl)) return "変更は附則のみ";
  const suppl =
    data.diffs.some((d) => d.is_suppl) || tables.some((t) => t.is_suppl);
  return suppl ? "変更は表と附則" : "変更は表のみ";
}
