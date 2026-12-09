import type { ArticleDiff, StagedReading } from "./types";

/** Staged-enforcement readings (docs/staged-readings/spec.md). The one place
 *  their wording lives. Every fact here was computed in Python; this file only
 *  phrases it, and never writes a date: the period's end may be a 政令 date
 *  nobody has fixed yet. Pure (no fs), so the client diff viewer can use it. */

export const STAGED_NOTE_WITHHELD =
  "この条文の解説は、この版に無い条を前提にしているため表示していません。";

/** The sentence before the quoted 附則. "diff" speaks of the post-amendment
 *  text of that diff; "article" of the text shown on the article page. */
export function stagedReadingLead(r: StagedReading, where: "diff" | "article"): string {
  const subject = where === "diff" ? "改正後の本文が指す" : "この本文が指す";
  const labels = r.refs.map((ref) => ref.label).join("・");
  const unit = r.suppl_kind === "article" ? "条" : "項";
  return `${subject}${labels}は、この版にはありません。${r.law_num_label} 附則第${r.suppl_num}${unit}は次のように定めています。`;
}

/** Whether the diff card must not show this entry's AI note. The table flag
 *  has its own wording; a staged reading hides the note in every place the
 *  card shows it (the expanded card and the header line). */
export function hidesAnnotation(diff: Pick<ArticleDiff, "staged_readings">): boolean {
  return (diff.staged_readings?.length ?? 0) > 0;
}

/** Build-time check: a reading that does not fit the text it is shown beside
 *  stops the build rather than ship (spec E8). Called from lib/data.ts. */
export function assertStagedReadings(
  readings: StagedReading[] | undefined,
  bodyText: string,
  ctx: { where: string; isSuppl: boolean; status?: string }
): void {
  if (readings === undefined) return;
  const fail = (why: string) => {
    throw new Error(`staged_readings at ${ctx.where}: ${why}`);
  };
  if (readings.length === 0) fail("empty list (the key must be absent instead)");
  if (ctx.isSuppl) fail("on a 附則 entry");
  if (ctx.status !== undefined && ctx.status !== "present") fail(`page status is ${ctx.status}`);
  for (const r of readings) {
    if (r.refs.length === 0) fail("no refs");
    if (!r.sentence.includes("とあるのは")) fail("sentence is not a reading");
    if (!r.law_num_label) fail("no law number");
    // The lead prints it as 附則第{n}条; a branch number (4_2) would print raw.
    if (!/^[0-9]+$/.test(r.suppl_num)) fail(`suppl_num ${r.suppl_num} is not a plain number`);
    for (const ref of r.refs) {
      if (!bodyText.includes(ref.label)) fail(`${ref.label} is not in the text`);
    }
  }
}
