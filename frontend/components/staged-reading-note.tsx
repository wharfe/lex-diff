import type { StagedReading } from "@/lib/types";
import { stagedReadingLead } from "@/lib/readings";

/** The note beside text that points at an article its own version lacks. */
export function StagedReadingNote({
  readings,
  where,
}: {
  readings: StagedReading[];
  where: "diff" | "article";
}) {
  return (
    <div className="flex flex-col gap-3">
      {readings.map((r) => (
        <div
          key={`${r.amend_law_num}-${r.suppl_kind}-${r.suppl_num}`}
          className="border-l-4 border-[var(--diff-hunk-text)] bg-[var(--muted)] px-4 py-3"
        >
          <p className="text-[13px] leading-[22px]">{stagedReadingLead(r, where)}</p>
          <blockquote className="mt-2 text-[13px] leading-[22px] opacity-80">{r.sentence}</blockquote>
        </div>
      ))}
    </div>
  );
}
