import { ArticleDiff, ArticlePage, LawArticles, LawDiffData, LawTimeline } from "./types";
import fs from "fs";
import { isChangedLine } from "./diff-lines";
import { assertStagedReadings } from "./readings";
import path from "path";

const DATA_DIR = path.join(process.cwd(), "public", "data");
const TIMELINE_DIR = path.join(DATA_DIR, "timelines");
const ARTICLE_DIR = path.join(DATA_DIR, "articles");

export function getDiffIds(): string[] {
  const files = fs.readdirSync(DATA_DIR);
  return files
    .filter(
      (f) =>
        f.endsWith(".json") &&
        !f.includes("index") &&
        !f.includes("mapping")
    )
    .map((f) => f.replace(".json", ""));
}

export function getDiffData(diffId: string): LawDiffData {
  const filePath = path.join(DATA_DIR, `${diffId}.json`);
  const raw = fs.readFileSync(filePath, "utf-8");
  const data = JSON.parse(raw) as LawDiffData;
  for (const d of data.diffs) {
    assertStagedReadings(d.staged_readings, d.paragraphs_after.map((p) => p.text).join("\n"), {
      where: `${diffId} ${d.article_num}`,
      isSuppl: Boolean(d.is_suppl),
    });
  }
  return data;
}

const latestChangeDiffCache = new Map<string, LawDiffData>();

/** This article's 本則 entry in one diff, for the article page's latest-change
 *  block. Throws rather than rendering nothing: articles.py only ships a
 *  latest_change that points at exactly one such entry, so a miss means the
 *  diff and the article data disagree, and the build is the place to stop. */
export function getLatestChangeEntry(diffId: string, articleNum: string): ArticleDiff {
  let data = latestChangeDiffCache.get(diffId);
  if (!data) {
    data = getDiffData(diffId);
    latestChangeDiffCache.set(diffId, data);
  }
  const entries = data.diffs.filter((d) => d.article_num === articleNum && !d.is_suppl);
  if (entries.length !== 1) {
    throw new Error(`${diffId}: expected one 本則 entry for ${articleNum}, found ${entries.length}`);
  }
  if (!entries[0].diff.some(isChangedLine)) {
    throw new Error(`${diffId}: the entry for ${articleNum} has no changed line`);
  }
  return entries[0];
}

let pendingGeneratedOnCache: Map<string, string> | null = null;

/** Every pending.py diff id, mapped to the JST date it was built. Read once
 *  per build process: every law and theme page asks for it. */
export function getPendingGeneratedOn(): ReadonlyMap<string, string> {
  if (!pendingGeneratedOnCache) {
    const out = new Map<string, string>();
    for (const id of getDiffIds()) {
      const data = getDiffData(id);
      if (data.pending) out.set(id, data.pending.generated_on);
    }
    pendingGeneratedOnCache = out;
  }
  return pendingGeneratedOnCache;
}

export function getTimelineIds(): string[] {
  if (!fs.existsSync(TIMELINE_DIR)) return [];
  const files = fs.readdirSync(TIMELINE_DIR);
  return files
    .filter((f) => f.endsWith(".json"))
    .map((f) => f.replace(".json", ""));
}

export function getTimelineData(lawId: string): LawTimeline {
  const filePath = path.join(TIMELINE_DIR, `${lawId}.json`);
  const raw = fs.readFileSync(filePath, "utf-8");
  return JSON.parse(raw) as LawTimeline;
}

export function getArticleLawIds(): string[] {
  if (!fs.existsSync(ARTICLE_DIR)) return [];
  return fs
    .readdirSync(ARTICLE_DIR)
    .filter((f) => f.endsWith(".json"))
    .map((f) => f.replace(".json", ""));
}

export function getArticleData(lawId: string): LawArticles {
  const raw = fs.readFileSync(path.join(ARTICLE_DIR, `${lawId}.json`), "utf-8");
  const data = JSON.parse(raw) as LawArticles;
  for (const page of data.articles) {
    assertStagedReadings(
      page.current_readings,
      page.current.paragraphs.map((p) => p.text).join("\n"),
      { where: `${lawId} ${page.article_num}`, isSuppl: false, status: page.current.status }
    );
  }
  return data;
}

/** Every (lawId, articleSlug) that ships. The slug is read, never derived:
 *  article numbers are interpreted in Python and nowhere else. */
export function getArticleParams(): { lawId: string; articleSlug: string }[] {
  return getArticleLawIds().flatMap((lawId) =>
    getArticleData(lawId).articles.map((a) => ({ lawId, articleSlug: a.slug }))
  );
}

export function findArticle(lawId: string, slug: string): ArticlePage | null {
  return getArticleData(lawId).articles.find((a) => a.slug === slug) ?? null;
}

export interface OpenGikaiThread {
  thread_id: string;
  title: string;
  url: string;
  date: string;
  committee: string;
}

export interface OpenGikaiMapping {
  law_title: string;
  threads: OpenGikaiThread[];
}

export function getOpenGikaiLinks(
  lawId: string
): OpenGikaiMapping | null {
  const mappingPath = path.join(DATA_DIR, "opengikai-mapping.json");
  if (!fs.existsSync(mappingPath)) return null;
  const raw = fs.readFileSync(mappingPath, "utf-8");
  const mapping = JSON.parse(raw) as Record<string, OpenGikaiMapping>;
  return mapping[lawId] || null;
}

/** Counts of 本則 changes only.
 *
 * 附則 articles are numbered separately from the main text, so folding them in
 * claimed "2 条が変更" for an amendment that touched no article of the main text
 * at all. Every surface that shows a change count goes through this.
 *
 * The published JSON's `stats` used to have that bug and no longer does — its
 * added/modified/deleted are 本則-only too (scripts/diff.py compute_stats). This
 * function still exists because it counts from `diffs`, which every caller
 * already holds, and because it also reports `supplTotal`.
 */
export function mainChangeCounts(diffs: ArticleDiff[]) {
  const main = diffs.filter((d) => !d.is_suppl);
  const count = (type: ArticleDiff["type"]) =>
    main.filter((d) => d.type === type).length;
  return {
    total: main.length,
    added: count("added"),
    modified: count("modified"),
    deleted: count("deleted"),
    supplTotal: diffs.length - main.length,
  };
}

/** The 本則 entry best suited to preview an amendment, or null.
 *
 * 附則 is excluded: previewing 附則第一条 as if it were the substance of the
 * amendment is the same mistake as counting it — a card can otherwise say
 * "附則のみ" and then show a 施行期日 paragraph as what changed.
 */
export function previewDiff(diffs: ArticleDiff[]): ArticleDiff | null {
  const main = diffs.filter((d) => !d.is_suppl);
  const withBothSides = main.find(
    (d) =>
      d.type === "modified" &&
      d.diff.some((l) => l.startsWith("+") && !l.startsWith("+++")) &&
      d.diff.some((l) => l.startsWith("-") && !l.startsWith("---"))
  );
  return withBothSides ?? main.find((d) => d.type === "modified") ?? null;
}
