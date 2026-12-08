import type { Metadata } from "next";
import Link from "next/link";
import {
  getDiffIds,
  getDiffData,
  getTimelineIds,
  getTimelineData,
  mainChangeCounts,
  previewDiff,
} from "@/lib/data";
import { LIFE_THEMES } from "@/lib/life-themes";
import { mainTableCount } from "@/lib/table-changes";
import { Icon } from "@/components/icon";
import {
  PENDING_SECTION_INTRO,
  PENDING_SECTION_TITLE,
  asOfLabel,
  enforcementLinesFor,
  isPendingDiff,
  pendingName,
  UPCOMING_LINK_LABEL,
  upcomingPending,
} from "@/lib/pending";

export const metadata: Metadata = {
  alternates: { canonical: "/" },
};

function DiffPreviewLine({ line }: { line: string }) {
  const isAdd = line.startsWith("+") && !line.startsWith("+++");
  const isDel = line.startsWith("-") && !line.startsWith("---");
  const isHunk = line.startsWith("@@");
  const isMeta = line.startsWith("---") || line.startsWith("+++");
  if (isMeta) return null;

  let className = "px-3 py-0.5 text-[12px] leading-[20px] font-mono truncate ";
  if (isAdd) className += "bg-[var(--diff-add-bg)] text-[var(--diff-add-text)]";
  else if (isDel)
    className += "bg-[var(--diff-del-bg)] text-[var(--diff-del-text)]";
  else if (isHunk)
    className += "bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)]";
  else className += "opacity-60";

  const prefix = isAdd ? "+" : isDel ? "-" : isHunk ? "" : " ";
  const content = isAdd || isDel ? line.slice(1) : line;

  return (
    <div className={className}>
      <span className="inline-block w-3 select-none opacity-50">{prefix}</span>
      {content}
    </div>
  );
}

export default function Home() {
  const timelineIds = getTimelineIds();
  const timelines = timelineIds
    .map((id) => ({
      id,
      data: getTimelineData(id),
    }))
    .sort((a, b) => b.data.revision_count - a.data.revision_count);

  const diffIds = getDiffIds();
  const allDiffs = diffIds.map((id) => ({ id, data: getDiffData(id) }));
  // "Recent" and the hero are enforced amendments only: a pending diff sorts
  // first by date but is not a change that has happened (lib/pending.ts).
  const diffs = allDiffs
    .filter(({ data }) => !isPendingDiff(data))
    .sort((a, b) => b.data.date_after.localeCompare(a.data.date_after));
  // Overdue ones (past their date, not yet rebuilt) are left out: they are
  // no longer "upcoming", and whether they took effect is unknown.
  const upcoming = upcomingPending(allDiffs).slice(0, 5);

  // Pick the most interesting diff for the hero preview (most changes)
  const heroDiff = diffs.length > 0
    ? diffs.reduce((best, curr) =>
        mainChangeCounts(curr.data.diffs).total >
        mainChangeCounts(best.data.diffs).total
          ? curr : best
      )
    : null;

  // Get preview lines that show both additions and deletions
  const previewLines: string[] = [];
  const heroPreview = heroDiff ? previewDiff(heroDiff.data.diffs) : null;
  if (heroDiff) {
    const modified = heroPreview;
    if (modified) {
      let visibleCount = 0;
      for (const line of modified.diff) {
        // Skip meta lines (--- / +++) as they are hidden in render
        const isMeta = line.startsWith("---") || line.startsWith("+++");
        if (!isMeta) visibleCount++;
        if (visibleCount > 8) break;
        previewLines.push(line);
      }
    }
  }

  return (
    <div className="space-y-10">
      {/* Hero: concept at a glance */}
      <section className="relative">
        <div className="flex flex-col md:flex-row gap-6 items-start">
          <div className="flex-1 pt-2">
            <h1 className="text-[22px] md:text-[26px] font-bold leading-tight">
              法律が変わった。
              <br />
              何が変わったか、一目でわかる。
            </h1>
            <p className="mt-3 text-[15px] leading-[26px] opacity-60">
              法令の改正履歴を差分表示で可視化。
              いつ・どの条文が・どう変わったかを追えます。
            </p>
            {heroDiff && (
              <Link
                href={`/diff/${encodeURIComponent(heroDiff.id)}`}
                className="inline-flex items-center gap-1.5 mt-4 px-4 py-2 rounded-lg bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)] text-[14px] font-medium hover:opacity-80 transition-opacity"
              >
                <Icon name="difference" size={16} />
                最新のdiffを見る
              </Link>
            )}
          </div>

          {/* Live diff preview */}
          {previewLines.length > 0 && heroDiff && (
            <Link
              href={`/diff/${encodeURIComponent(heroDiff.id)}`}
              className="w-full md:w-[340px] lg:w-[400px] shrink-0 border border-[var(--border)] rounded-lg overflow-hidden hover:border-[var(--diff-hunk-text)] transition-colors"
            >
              <div className="bg-[var(--muted)] px-3 py-2 border-b border-[var(--border)] text-[12px] font-mono opacity-60 truncate">
                {/* Same entry the lines below come from — the heading and the
                    body used to be picked separately and could disagree. */}
                {heroPreview?.title_after || ""}
              </div>
              <div>
                {previewLines.map((line, i) => (
                  <DiffPreviewLine key={i} line={line} />
                ))}
              </div>
            </Link>
          )}
        </div>
      </section>

      {/* Recent diffs — card with inline preview */}
      {diffs.length > 0 && (
        <section>
          <h2 className="text-[17px] font-bold mb-4">最近の改正</h2>
          <div className="grid gap-4">
            {diffs.slice(0, 6).map(({ id, data }) => {
              const firstMod = previewDiff(data.diffs);
              const preview = firstMod?.diff.filter(
                (l) => !l.startsWith("---") && !l.startsWith("+++")
              ).slice(0, 4) || [];
              return (
                <Link
                  key={id}
                  href={`/diff/${encodeURIComponent(id)}`}
                  className="block border border-[var(--border)] rounded-lg overflow-hidden hover:border-[var(--diff-hunk-text)]/50 transition-colors"
                >
                  <div className="px-4 py-3">
                    <div className="flex items-center gap-3 mb-1 flex-wrap">
                      <span className="text-[16px] font-bold">
                        {data.law_title}
                      </span>
                      <span className="text-[12px] font-mono opacity-40">
                        {data.date_after}
                      </span>
                      <div className="flex items-center gap-2 text-[12px] font-mono ml-auto">
                        {(() => {
                          const c = mainChangeCounts(data.diffs);
                          return (
                            <>
                              {c.added > 0 && (
                                <span className="text-[var(--diff-add-text)]">
                                  +{c.added}
                                </span>
                              )}
                              {c.modified > 0 && (
                                <span className="text-[var(--diff-hunk-text)]">
                                  ~{c.modified}
                                </span>
                              )}
                              {c.deleted > 0 && (
                                <span className="text-[var(--diff-del-text)]">
                                  -{c.deleted}
                                </span>
                              )}
                              {c.total === 0 && (
                                <span className="opacity-40">
                                  {mainTableCount(data) > 0 ? "表の変更" : "附則のみ"}
                                </span>
                              )}
                            </>
                          );
                        })()}
                      </div>
                    </div>
                    <p className="text-[14px] opacity-60">
                      {data.pr_summary?.title ||
                        data.revision_after.amendment_law_title}
                    </p>
                  </div>
                  {/* Inline diff preview */}
                  {preview.length > 0 && (
                    <div className="border-t border-[var(--border)]">
                      {preview.map((line, i) => (
                        <DiffPreviewLine key={i} line={line} />
                      ))}
                    </div>
                  )}
                </Link>
              );
            })}
          </div>
        </section>
      )}

      {/* Pending amendments — every claim dated (lib/pending.ts) */}
      {upcoming.length > 0 && (
        <section data-home-upcoming="">
          <h2 className="text-[17px] font-bold mb-2">{PENDING_SECTION_TITLE}</h2>
          <p className="text-[13px] opacity-50 mb-4">
            {PENDING_SECTION_INTRO}
          </p>
          <div className="border border-[var(--border)] rounded-lg overflow-hidden">
            {upcoming.map(({ id, data }, i) => (
              <Link
                key={id}
                href={`/diff/${encodeURIComponent(id)}`}
                className={`block px-4 py-3 hover:bg-[var(--muted)] transition-colors ${
                  i < upcoming.length - 1 ? "border-b border-[var(--border)]" : ""
                }`}
              >
                <div className="flex items-center gap-3 flex-wrap">
                  <span className="font-bold text-[14px]">{data.law_title}</span>
                  <span className="text-[13px] opacity-70">{pendingName(data)}</span>
                  <span className="rounded-full bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)] px-2 py-0.5 text-[11px]">
                    {asOfLabel(data.pending.generated_on)}
                  </span>
                </div>
                <p className="text-[12px] opacity-50 mt-1">
                  {enforcementLinesFor(data)}
                </p>
              </Link>
            ))}
          </div>
          <Link href="/upcoming" className="inline-block mt-3 text-[13px] text-[var(--diff-hunk-text)]">
            {UPCOMING_LINK_LABEL}
          </Link>
        </section>
      )}

      {/* Life themes */}
      <section>
        <h2 className="text-[17px] font-bold mb-2">
          あなたの生活に関わる法律
        </h2>
        <p className="text-[13px] opacity-50 mb-4">
          気になるテーマから、関連する法律の改正履歴を確認できます
        </p>
        <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
          {LIFE_THEMES.map((theme) => (
            <Link
              key={theme.id}
              href={`/theme/${theme.id}`}
              className="border border-[var(--border)] rounded-lg p-4 hover:bg-[var(--muted)] transition-colors"
            >
              <div className="mb-2 opacity-60">
                <Icon name={theme.icon} size={24} />
              </div>
              <div className="font-bold text-[14px]">{theme.label}</div>
              <div className="text-[12px] opacity-50 mt-1">
                {theme.description}
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* All laws */}
      <section>
        <h2 className="text-[17px] font-bold mb-4">法令一覧</h2>
        <div className="border border-[var(--border)] rounded-lg overflow-hidden">
          {timelines.map(({ id, data }, i) => (
            <Link
              key={id}
              href={`/law/${id}`}
              className={`flex items-center justify-between px-4 py-3 hover:bg-[var(--muted)] transition-colors ${
                i < timelines.length - 1
                  ? "border-b border-[var(--border)]"
                  : ""
              }`}
            >
              <div className="flex items-center gap-3">
                <Icon name="folder" size={16} className="opacity-30" />
                <span className="font-medium text-[14px]">
                  {data.law_title}
                </span>
              </div>
              <span className="text-[12px] font-mono opacity-50">
                {data.revision_count} commits
              </span>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
