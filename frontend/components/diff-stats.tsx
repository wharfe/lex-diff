import { mainChangeCounts } from "@/lib/data";
import { LawDiffData } from "@/lib/types";
import { isPendingDiff, pendingStatsLabel } from "@/lib/pending";
import { tablesOutsideArticles } from "@/lib/table-changes";

export function DiffStats({ data }: { data: LawDiffData }) {
  // Counts come from mainChangeCounts so this badge, the home page and the
  // meta description can never disagree about the same amendment.
  const { total, added, modified, deleted, supplTotal } = mainChangeCounts(
    data.diffs
  );
  // Tables no article card shows: 別表 are part of the 本則 but not 条 (#28).
  const tables = tablesOutsideArticles(data);
  const mainTables = tables.filter((t) => !t.is_suppl).length;

  return (
    <div className="flex items-center gap-3 text-[13px] flex-wrap">
      <span className="font-medium">
        {isPendingDiff(data)
          ? pendingStatsLabel(total)
          : total > 0
            ? `本則 ${total} 条が変更`
            : mainTables > 0
              ? "本則の条文の変更なし"
              : "本則の変更なし"}
      </span>
      {added > 0 && (
        <span className="text-[var(--diff-add-text)]">+{added} 追加</span>
      )}
      {modified > 0 && (
        <span className="text-[var(--diff-hunk-text)]">~{modified} 変更</span>
      )}
      {deleted > 0 && (
        <span className="text-[var(--diff-del-text)]">-{deleted} 削除</span>
      )}
      {tables.length > 0 && (
        // No count: every 別表 is pooled into one entry by diff.py.
        <span className="text-[var(--diff-hunk-text)]">表の変更あり</span>
      )}
      {supplTotal > 0 && (
        <span className="opacity-50">附則 {supplTotal} 件</span>
      )}
    </div>
  );
}
