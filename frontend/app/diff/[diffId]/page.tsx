import type { Metadata } from "next";
import {
  getDiffIds,
  getDiffData,
  mainChangeCounts,
  getArticleLawIds,
  getArticleData,
} from "@/lib/data";
import { RevisionHeader } from "@/components/revision-header";
import { PrSummaryCard } from "@/components/pr-summary";
import { DiffViewer } from "@/components/diff-viewer";
import { BreadcrumbJsonLd } from "@/components/breadcrumb-jsonld";
import {
  mainTableCount,
  noMainArticleNote,
  tablesOutsideArticles,
} from "@/lib/table-changes";
import {
  isPendingDiff,
  pendingBreadcrumb,
  pendingDescription,
  pendingTitle,
} from "@/lib/pending";

export function generateStaticParams() {
  return getDiffIds().map((diffId) => ({ diffId }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ diffId: string }>;
}): Promise<Metadata> {
  const { diffId } = await params;
  const data = getDiffData(decodeURIComponent(diffId));
  // 本則 only — see mainChangeCounts. Folding 附則 in claimed "2条が変更され
  // ました" for an amendment that changed no article of the main text at all.
  const { total: mainCount, supplTotal: supplCount } = mainChangeCounts(
    data.diffs
  );
  if (isPendingDiff(data)) {
    // No past tense, and a date only when e-Gov fixed it: an unfixed one may
    // be a 政令 deadline, and the page stays as built after it passes. The
    // 未施行 claim is dated by generated_on (lib/pending.ts).
    const title = pendingTitle(data);
    const description = pendingDescription(data);
    return {
      title,
      description,
      alternates: { canonical: `/diff/${encodeURIComponent(diffId)}` },
      openGraph: { title: `${title} | lexdiff`, description },
    };
  }
  const title = data.pr_summary?.title || data.revision_after.amendment_law_title;
  const year = data.date_after.slice(0, 4);
  // A 別表 is part of the 本則 but not an 条, so it is named apart (#28).
  // No number: diff.py pools every 別表 into one entry, so a count would
  // read 別表第一 and 別表第二 changing as one place.
  const mainTables = mainTableCount(data) > 0;
  const changeSummary =
    mainCount > 0
      ? `${title}で本則${mainCount}条${mainTables ? "と別表などの表" : ""}が変更されました。`
      : mainTables
        ? `${title}。本則の条文は変わらず、別表などの表が変更されました。`
        : supplCount > 0
          ? `${title}。本則の条文は変わらず、附則（施行期日・経過措置・特例など）${supplCount}件のみの改正です。`
          // Only a 附則's own table changed: no 附則 entry to count.
          : `${title}。本則の条文は変わらず、附則の表のみの改正です。`;
  return {
    title: `${data.law_title}【${year}年改正】${title}`,
    description: `${data.law_title}の${year}年改正による新旧条文の差分。${changeSummary}改正前後の条文を並べて確認できます。`,
    alternates: { canonical: `/diff/${encodeURIComponent(diffId)}` },
    openGraph: {
      title: `${data.law_title}【${year}年改正】${title} | lexdiff`,
      description: data.pr_summary?.summary || title,
    },
  };
}

export default async function DiffPage({
  params,
}: {
  params: Promise<{ diffId: string }>;
}) {
  const { diffId } = await params;
  const data = getDiffData(decodeURIComponent(diffId));
  // 労働基準法 has 0 本則 changes and ships no articles/ file; calling
  // getArticleData unconditionally would throw and break its two
  // 附則-only diff builds.
  const articleSlugs: Record<string, string> = getArticleLawIds().includes(
    data.law_id
  )
    ? Object.fromEntries(
        getArticleData(data.law_id).articles.map((a) => [a.article_num, a.slug])
      )
    : {};

  return (
    <div className="flex flex-col gap-6">
      <BreadcrumbJsonLd
        items={[
          { name: "lexdiff", url: "https://lexdiff.com" },
          {
            name: data.law_title,
            url: `https://lexdiff.com/law/${data.law_id}`,
          },
          {
            name: isPendingDiff(data)
              ? pendingBreadcrumb(data)
              : data.pr_summary?.title || data.date_after,
            url: `https://lexdiff.com/diff/${encodeURIComponent(diffId)}`,
          },
        ]}
      />
      <RevisionHeader data={data} />
      {data.pr_summary && <PrSummaryCard summary={data.pr_summary} />}
      <DiffViewer
        pending={isPendingDiff(data)}
        diffs={data.diffs}
        tables={tablesOutsideArticles(data)}
        noMainArticleNote={noMainArticleNote(data)}
        lawId={data.law_id}
        articleSlugs={articleSlugs}
      />
    </div>
  );
}
