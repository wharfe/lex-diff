"use client";

import { useState } from "react";
import Link from "next/link";
import { ArticleDiff, TableChange } from "@/lib/types";
import { DiffLine } from "@/components/diff-line";
import { PENDING_MAIN_SECTION_NOTE, PENDING_NO_MAIN_CHANGE } from "@/lib/pending";
import { TABLE_NOTE_WITHHELD } from "@/lib/table-changes";
import { STAGED_NOTE_WITHHELD, hidesAnnotation } from "@/lib/readings";
import { StagedReadingNote } from "@/components/staged-reading-note";

function TypeBadge({ type }: { type: ArticleDiff["type"] }) {
  const styles = {
    added: "bg-[var(--diff-add-bg)] text-[var(--diff-add-text)]",
    modified: "bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)]",
    deleted: "bg-[var(--diff-del-bg)] text-[var(--diff-del-text)]",
  };
  const labels = {
    added: "追加",
    modified: "変更",
    deleted: "削除",
  };

  return (
    <span
      className={`inline-block rounded-full px-2.5 py-0.5 text-[12px] font-medium ${styles[type]}`}
    >
      {labels[type]}
    </span>
  );
}

function AnnotationCard({ diff }: { diff: ArticleDiff }) {
  const { annotation } = diff;
  if (hidesAnnotation(diff) && diff.staged_readings) {
    // The note was written about the article as amended, which this version
    // does not yet have (docs/staged-readings/spec.md). The table wording
    // wins when both apply: it is the older rule and covers the card. Say a
    // note is withheld only when there is one: an entry with no annotation
    // (pending diffs have none) gets the reading alone.
    const withheld =
      diff.annotation_withheld === "table" ? TABLE_NOTE_WITHHELD : annotation ? STAGED_NOTE_WITHHELD : null;
    return (
      <div className="bg-[var(--muted)] border-b border-[var(--border)] px-4 py-3 space-y-3">
        <StagedReadingNote readings={diff.staged_readings} where="diff" />
        {withheld && <p className="text-[13px] leading-[22px] opacity-70">{withheld}</p>}
      </div>
    );
  }
  if (!annotation) {
    if (diff.annotation_withheld !== "table") return null;
    return (
      <div className="bg-[var(--muted)] border-b border-[var(--border)] px-4 py-3">
        <p className="text-[13px] leading-[22px] opacity-70">{TABLE_NOTE_WITHHELD}</p>
      </div>
    );
  }

  return (
    <div className="bg-[var(--muted)] border-b border-[var(--border)] px-4 py-4 space-y-2">
      <div className="flex items-start justify-between gap-2">
        {annotation.plain_summary && (
          <p className="text-[15px] font-medium leading-[24px]">
            {annotation.plain_summary}
          </p>
        )}
        <span className="text-[11px] opacity-40 shrink-0 mt-0.5">
          AI要約
        </span>
      </div>
      {annotation.change_description && (
        <p className="text-[14px] leading-[24px] opacity-80">
          {annotation.change_description}
        </p>
      )}
      {annotation.cross_references?.length > 0 && (
        <div className="flex flex-wrap gap-2 pt-1">
          {annotation.cross_references.map((ref, i) => (
            <span
              key={i}
              className="inline-flex items-center gap-1 text-[12px] bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)] rounded px-2 py-1"
              title={ref.context}
            >
              {ref.ref}
              <span className="opacity-60 hidden md:inline">
                — {ref.context}
              </span>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export function ArticleDiffCard({
  diff,
  lawId,
  articleSlugs,
  defaultExpanded = true,
}: {
  diff: ArticleDiff;
  lawId: string;
  articleSlugs: Record<string, string>;
  defaultExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const title = diff.title_after || diff.title_before || "";
  // 附則 has no 本則 section path; show which amending law it belongs to instead,
  // otherwise several blocks would all just read "第一条".
  const sectionLabel = diff.is_suppl
    ? diff.amend_law_num || "附則"
    : diff.section_path.join("/");
  const slug = articleSlugs[diff.article_num];

  return (
    <div className="border border-[var(--border)] rounded-lg overflow-hidden">
      {/* id on the card itself: this is what /article links back to with a hash. */}
      <div id={diff.article_num} className="scroll-mt-4">
        <button
          onClick={() => setExpanded(!expanded)}
          className="w-full flex items-center gap-2 px-4 py-3 bg-[var(--muted)] hover:bg-[var(--muted)]/80 text-left cursor-pointer"
        >
          <span className="text-[13px] opacity-50 shrink-0">
            {expanded ? "▾" : "▸"}
          </span>
          <TypeBadge type={diff.type} />
          {sectionLabel && (
            <span className="text-[13px] font-mono opacity-40 hidden md:inline">
              {sectionLabel}/
            </span>
          )}
          <span className="font-mono font-medium text-[14px]">{title}</span>
          {diff.annotation?.plain_summary && !hidesAnnotation(diff) && (
            <span className="text-[13px] opacity-50 hidden lg:inline ml-2">
              — {diff.annotation.plain_summary}
            </span>
          )}
        </button>
        {slug && (
          // Outside the button, so a click goes to the page and not also to
          // the expand toggle.
          <Link
            href={`/law/${lawId}/article/${slug}`}
            className="ml-2 text-[13px] text-[var(--diff-hunk-text)]"
          >
            この条文のページ →
          </Link>
        )}
      </div>
      {expanded && (
        <div className="border-t border-[var(--border)]">
          <AnnotationCard diff={diff} />
          {diff.diff.map((line, i) => (
            <DiffLine key={i} line={line} />
          ))}
        </div>
      )}
    </div>
  );
}

/** One table change no article card shows (a 別表, or a table outside any
 *  article): its -/+ lines, the same rows diff.py writes for an article's own
 *  table. Title lines of the pooled 別表 are lines of the diff, so a hunk near
 *  one says which 別表 it is in. */
function TableChangeCard({ change }: { change: TableChange }) {
  const [expanded, setExpanded] = useState(true);
  const label = change.kind === "appdx" ? "別表" : "表";
  return (
    <div
      id={`table-${change.location}`}
      className="border border-[var(--border)] rounded-lg overflow-hidden scroll-mt-4"
    >
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full flex items-center gap-2 px-4 py-3 bg-[var(--muted)] hover:bg-[var(--muted)]/80 text-left cursor-pointer"
      >
        <span className="text-[13px] opacity-50 shrink-0">
          {expanded ? "▾" : "▸"}
        </span>
        <span className="inline-block rounded-full px-2.5 py-0.5 text-[12px] font-medium bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)]">
          {label}
        </span>
        <span className="font-mono font-medium text-[14px]">{change.title}</span>
        <span className="text-[13px] font-mono opacity-50 ml-2">
          {change.cells_added.length > 0 && `+${change.cells_added.length}`}
          {change.cells_added.length > 0 && change.cells_removed.length > 0 && " / "}
          {change.cells_removed.length > 0 && `-${change.cells_removed.length}`}
          {(change.cells_added.length > 0 || change.cells_removed.length > 0) && " セル"}
        </span>
      </button>
      {expanded && (
        <div className="border-t border-[var(--border)]">
          {change.diff.map((line, i) => (
            <DiffLine key={i} line={line} />
          ))}
        </div>
      )}
    </div>
  );
}

function SectionHeading({
  title,
  note,
  count,
  // 附則 entries are not all 条: a block with no Article of its own is one
  // entry holding several 項, so it is counted in 件 rather than 条.
  unit,
}: {
  title: string;
  note: string;
  /** Omitted where a count would mislead (表の改正: 別表 are pooled). */
  count?: number;
  unit?: string;
}) {
  return (
    <div className="flex items-baseline gap-2 flex-wrap">
      <h2 className="text-[15px] font-bold">{title}</h2>
      {count !== undefined && (
        <span className="text-[13px] font-mono opacity-40">
          {count}
          {unit}
        </span>
      )}
      <span className="text-[13px] opacity-50">{note}</span>
    </div>
  );
}

export function DiffViewer({
  diffs,
  lawId,
  articleSlugs,
  pending,
  tables,
  noMainArticleNote,
}: {
  /** A pending.py diff: what changes once (if) it takes effect. */
  pending: boolean;
  diffs: ArticleDiff[];
  /** Table changes no article card shows (lib/table-changes.ts). */
  tables: TableChange[];
  /** Says what changed when no 本則 article did (lib/table-changes.ts). */
  noMainArticleNote: string;
  lawId: string;
  articleSlugs: Record<string, string>;
}) {
  // 附則 (施行期日・経過措置) is numbered independently of the main text, so it
  // gets its own section instead of being mixed in as if it were 第1条.
  const main = diffs.filter((d) => !d.is_suppl);
  const suppl = diffs.filter((d) => d.is_suppl);
  // 本則's 別表 first, then any 附則's: the same order as the sections.
  const orderedTables = [
    ...tables.filter((t) => !t.is_suppl),
    ...tables.filter((t) => t.is_suppl),
  ];

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col gap-3">
        <SectionHeading
          title="本則の改正"
          note={pending ? PENDING_MAIN_SECTION_NOTE : "法律の中身が変わった条文"}
          count={main.length}
          unit="条"
        />
        {main.length === 0 ? (
          <p className="text-[14px] opacity-60 border border-[var(--border)] rounded-lg px-4 py-3">
            {pending
              ? PENDING_NO_MAIN_CHANGE
              : `この改正では本則の条文は変わっていません（${noMainArticleNote}）。`}
          </p>
        ) : (
          <div className="flex flex-col gap-5">
            {main.map((diff) => (
              <ArticleDiffCard
                key={diff.article_num}
                diff={diff}
                lawId={lawId}
                articleSlugs={articleSlugs}
              />
            ))}
          </div>
        )}
      </div>

      {orderedTables.length > 0 && (
        <div className="flex flex-col gap-3">
          <SectionHeading
            title="表の改正"
            // An article's own table is on that article's card above; these
            // are the rest — 別表 above all, which are often the substance
            // of the amendment (マイナンバー法).
            // No count: every 別表 of the 本則 is pooled into one entry, so
            // 「1件」 would read as one place when 別表第一 and 第二 changed.
            note="別表など、上の条文の外にある表"
          />
          <div className="flex flex-col gap-5">
            {orderedTables.map((t) => (
              <TableChangeCard key={t.location} change={t} />
            ))}
          </div>
        </div>
      )}

      {suppl.length > 0 && (
        <div className="flex flex-col gap-3">
          <SectionHeading
            title="附則"
            // Not only 施行期日: 労働基準法附則第138条 (the 中小企業 overtime
            // exemption) was the whole substance of its own amendment.
            note="いつから適用されるか・経過措置・特例など"
            count={suppl.length}
            unit="件"
          />
          <div className="flex flex-col gap-5">
            {suppl.map((diff) => (
              <ArticleDiffCard
                key={diff.article_num}
                diff={diff}
                lawId={lawId}
                articleSlugs={articleSlugs}
                // With no 本則 change the 附則 is the whole amendment (労基法
                // 附則第138条), so don't hide it. Whether a 附則 is only 施行期日
                // can't be told mechanically; an empty 本則 is the proxy (#13).
                defaultExpanded={main.length === 0}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
