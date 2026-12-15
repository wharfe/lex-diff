import type { Metadata } from "next";
import Link from "next/link";
import {
  getTimelineIds,
  getTimelineData,
  getOpenGikaiLinks,
  getArticleLawIds,
  getArticleData,
  getPendingGeneratedOn,
} from "@/lib/data";
import { Timeline } from "@/components/timeline";
import { Icon } from "@/components/icon";
import { OpenGikaiLinks } from "@/components/opengikai-link";
import { getThemesForLaw } from "@/lib/life-themes";
import { BreadcrumbJsonLd } from "@/components/breadcrumb-jsonld";
import { LawExplainerSection } from "@/components/law-explainer";
import { lawSeo, assertLawSeoOverridesValid } from "@/lib/law-seo";

/** The chapter an article sits in, with everything above it, as one key.
 *
 * section_path has no fixed depth. 民法 and 刑法 put 編 at [0] and 章 at [1];
 * the other laws put 章 at [0] and 節 at [1]. Keying on [1] therefore files
 * 道路交通法's 第18条 (第三章　車両及び路面電車の交通方法) and its 第125条
 * (第九章　反則行為に関する処理手続の特例) under one 「第一節　通則」 -- measured.
 * Find the 章 by its word rather than by position, and keep the path above it
 * in the key so two chapters that share a name never merge.
 */
function chapterKey(sectionPath: string[]): string {
  const i = sectionPath.findIndex((s) => /^第.+章/.test(s));
  return i >= 0 ? sectionPath.slice(0, i + 1).join(" › ") : sectionPath[0] ?? "";
}

export function generateStaticParams() {
  const lawIds = getTimelineIds();
  // A typo'd override id would otherwise revert a ranking page in silence.
  assertLawSeoOverridesValid(lawIds);
  return lawIds.map((lawId) => ({ lawId }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ lawId: string }>;
}): Promise<Metadata> {
  const { lawId } = await params;
  const data = getTimelineData(lawId);
  const seo = lawSeo(lawId);
  const desc =
    seo?.description ||
    data.summary?.description ||
    `${data.law_title}の改正履歴を時系列で一覧。全${data.revision_count}回の改正について、いつ・どの条文が・どう変わったかをわかりやすく確認できます。`;
  // 改正履歴 stays in front: that phrasing is what the page already ranks for.
  // The hook only extends the tail, so an override cannot cost the winning query.
  const title = seo?.titleHook
    ? `${data.law_title}の改正履歴｜${seo.titleHook}から全${data.revision_count}回の改正一覧まで`
    : `${data.law_title}の改正履歴｜全${data.revision_count}回の改正一覧`;
  return {
    title,
    description: desc,
    alternates: { canonical: `/law/${lawId}` },
    openGraph: {
      title: `${data.law_title} 改正履歴 | lexdiff`,
      description: desc,
    },
  };
}

export default async function LawPage({
  params,
}: {
  params: Promise<{ lawId: string }>;
}) {
  const { lawId } = await params;
  const data = getTimelineData(lawId);
  const themes = getThemesForLaw(lawId);
  const gikaiLinks = getOpenGikaiLinks(lawId);
  // 労働基準法 has 0 本則 changes and ships no articles/ file; calling
  // getArticleData unconditionally would throw.
  const hasArticles = getArticleLawIds().includes(lawId);
  const articleData = hasArticles ? getArticleData(lawId) : null;

  return (
    <div className="flex flex-col gap-6">
      <BreadcrumbJsonLd
        items={[
          { name: "lexdiff", url: "https://lexdiff.com" },
          {
            name: data.law_title,
            url: `https://lexdiff.com/law/${lawId}`,
          },
        ]}
      />
      {/* Repository-style header */}
      <div>
        <div className="flex items-center gap-2 text-[15px] mb-2">
          <Link href="/" className="opacity-50 hover:underline">
            lexdiff
          </Link>
          <span className="opacity-30">/</span>
          <span className="font-bold">{data.law_title}</span>
        </div>
        {/* The page had no h1 at all, and the queries it loses (「不動産登記法 改正」,
            #6) are the ones whose wording sits only in <title>. One template string
            so React emits a single text node — the acceptance check greps for it. */}
        <h1 className="text-[20px] font-bold mb-1">{`${data.law_title}の改正履歴`}</h1>
        <p className="text-[13px] opacity-40 font-mono mb-4">
          {data.law_num}
        </p>

        <div className="flex items-center gap-4 border border-[var(--border)] rounded-lg px-4 py-3 bg-[var(--muted)] text-[14px] flex-wrap">
          <div className="flex items-center gap-1.5">
            <Icon name="history" size={16} className="opacity-40" />
            <span className="font-mono font-bold">
              {data.revision_count}
            </span>
            <span className="opacity-50">commits</span>
          </div>
          {data.contributors && data.contributors.length > 0 && (
            <div className="flex items-center gap-1.5">
              <span className="font-mono font-bold">
                {data.contributors.length}
              </span>
              <span className="opacity-50">contributors</span>
            </div>
          )}
          <div className="flex items-center gap-1.5">
            <Icon name="calendar_month" size={16} className="opacity-40" />
            <span className="opacity-50">since</span>
            <span className="font-mono">{data.promulgation_date}</span>
          </div>
          <div className="ml-auto">
            <a
              href={`https://laws.e-gov.go.jp/law/${data.law_id}`}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[13px] text-[var(--diff-hunk-text)] hover:underline"
            >
              原文{" "}
              <Icon name="open_in_new" size={12} className="inline" />
            </a>
          </div>
        </div>
      </div>

      {/* README-style description */}
      {data.summary && (
        <div className="border border-[var(--border)] rounded-lg overflow-hidden">
          <div className="px-4 py-3 bg-[var(--muted)] border-b border-[var(--border)] flex items-center gap-2">
            <Icon name="description" size={16} className="opacity-40" />
            <span className="text-[14px] font-medium">この法律について</span>
            <span className="text-[11px] opacity-40 ml-auto">AI要約</span>
          </div>
          <div className="px-4 py-4 space-y-3">
            <p className="text-[15px] leading-[26px]">
              {data.summary.description}
            </p>
            {data.summary.scope && (
              <p className="text-[14px] leading-[24px] opacity-60">
                <span className="font-medium opacity-100">適用範囲：</span>
                {data.summary.scope}
              </p>
            )}
            {data.summary.keywords && data.summary.keywords.length > 0 && (
              <div className="flex flex-wrap gap-2 pt-1">
                {data.summary.keywords.map((kw) => (
                  <span
                    key={kw}
                    className="rounded-full bg-[var(--diff-hunk-bg)] text-[var(--diff-hunk-text)] px-2.5 py-0.5 text-[12px]"
                  >
                    {kw}
                  </span>
                ))}
                {data.category && (
                  <span className="rounded-full bg-[var(--muted)] border border-[var(--border)] px-2.5 py-0.5 text-[12px] opacity-50">
                    {data.category}
                  </span>
                )}
              </div>
            )}
            {themes.length > 0 && (
              <div className="flex flex-wrap gap-2 pt-1">
                {themes.map((t) => (
                  <span
                    key={t.id}
                    className="text-[12px] opacity-50"
                  >
                    {t.label}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {data.explainer && (
        <LawExplainerSection lawTitle={data.law_title} explainer={data.explainer} />
      )}

      {articleData && (
        <section>
          <h2 className="mb-3 text-lg font-bold">改正された条文</h2>
          {Object.entries(
            articleData.articles.reduce<Record<string, typeof articleData.articles>>(
              (acc, a) => {
                (acc[chapterKey(a.section_path)] ||= []).push(a);
                return acc;
              },
              {}
            )
          ).map(([section, items]) => (
            <div key={section} className="mb-4">
              {section && (
                <h3 className="mb-2 text-[13px] opacity-70">
                  {section.split(" › ").pop()}
                </h3>
              )}
              <ul className="flex flex-wrap gap-x-4 gap-y-1">
                {items.map((a) => (
                  <li key={a.slug}>
                    <Link
                      href={`/law/${lawId}/article/${a.slug}`}
                      className="text-[var(--diff-hunk-text)]"
                    >
                      {a.display_num}
                      {a.caption && `（${a.caption}）`}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      )}

      <div className="flex flex-col lg:flex-row gap-6">
        {/* Git log — main content */}
        <div className="flex-1 min-w-0">
          <div className="border border-[var(--border)] rounded-lg overflow-hidden">
            <div className="px-4 py-3 bg-[var(--muted)] border-b border-[var(--border)] text-[14px] font-medium">
              改正履歴
            </div>
            <Timeline
              entries={data.timeline}
              lawId={data.law_id}
              pendingGeneratedOn={getPendingGeneratedOn()}
            />
          </div>
        </div>

        {/* Sidebar */}
        {(data.contributors?.length || gikaiLinks) && (
          <div className="lg:w-[260px] shrink-0 space-y-4">
            {gikaiLinks && <OpenGikaiLinks mapping={gikaiLinks} />}
            {data.contributors && data.contributors.length > 0 && (
            <div className="border border-[var(--border)] rounded-lg overflow-hidden">
              <div className="px-4 py-3 bg-[var(--muted)] border-b border-[var(--border)] text-[14px] font-medium">
                Contributors
              </div>
              <div className="px-4 py-3 space-y-3">
                {data.contributors.map((c) => (
                  <div key={c.name} className="flex items-center gap-2">
                    <div className="w-6 h-6 rounded-full bg-[var(--diff-hunk-bg)] flex items-center justify-center text-[11px] font-bold text-[var(--diff-hunk-text)] shrink-0">
                      {c.name.charAt(0)}
                    </div>
                    <div className="min-w-0">
                      <div className="text-[13px] font-medium truncate">
                        {c.name}
                      </div>
                      <div className="text-[11px] opacity-40 truncate">
                        {c.position.split("・")[0]}
                      </div>
                    </div>
                    <span className="ml-auto text-[12px] font-mono opacity-40 shrink-0">
                      {c.count}
                    </span>
                  </div>
                ))}
                <p className="text-[11px] opacity-30 pt-2 border-t border-[var(--border)]">
                  法案提出当時の役職を表示。NDL国会会議録から自動抽出。
                </p>
              </div>
            </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
