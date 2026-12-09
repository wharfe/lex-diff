import type { Metadata } from "next";
import Link from "next/link";
import { getArticleParams, getArticleData, findArticle, getLatestChangeEntry } from "@/lib/data";
import { isTombstone, type CurrentText } from "@/lib/types";
import { ArticleText, FormerArticleText } from "@/components/article-text";
import { ArticleHistory } from "@/components/article-history";
import { ArticleLatestChange } from "@/components/article-latest-change";
import { ArticleLinks } from "@/components/article-links";
import { ArticleDiffTracking } from "@/components/article-diff-tracking";
import { BreadcrumbJsonLd } from "@/components/breadcrumb-jsonld";
import { jpDate } from "@/lib/format";
import { STAGED_NOTE_WITHHELD } from "@/lib/readings";
import { StagedReadingNote } from "@/components/staged-reading-note";

export function generateStaticParams() {
  const params = getArticleParams();
  // The build is the only feedback that reaches anyone here, so make it fail.
  const seen = new Set(params.map((p) => `${p.lawId}/${p.articleSlug}`));
  if (params.length === 0 || seen.size !== params.length) {
    throw new Error(`article params are empty or contain duplicates (${params.length})`);
  }
  return params;
}

/** "民法第306条（一般の先取特権）". A tombstone reads "民法第753条（削除）":
 *  its body is that word, and the bare number told a searcher nothing. Any
 *  other article without a caption drops the parenthesis -- an empty （） is
 *  worse than no caption at all. */
function head(lawTitle: string, displayNum: string, caption: string, tombstone: boolean): string {
  const paren = tombstone ? "削除" : caption;
  return paren ? `${lawTitle}${displayNum}（${paren}）` : `${lawTitle}${displayNum}`;
}

const EXCERPT_MAX = 80;

/** The opening of the article, quoted verbatim for the meta description so a
 *  search result shows what the article says. Anything left out -- a later
 *  sentence, the items, the other paragraphs -- ends the quote with "…": a
 *  dropped ただし書 is a dropped condition, and the quote must not read as the
 *  whole article. Null for a tombstone, whose body is only the word 削除. */
function excerpt(current: CurrentText): string | null {
  if (isTombstone(current.status) || current.paragraphs.length === 0) return null;
  const full = current.paragraphs[0].text;
  let text = full.split("\n")[0];
  if (text.length > EXCERPT_MAX) {
    const end = text.lastIndexOf("。", EXCERPT_MAX - 1);
    text = end >= 0 ? text.slice(0, end + 1) : text.slice(0, EXCERPT_MAX - 1);
  }
  const omitted = text !== full || current.paragraphs.length > 1;
  return omitted ? `${text}…` : text;
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ lawId: string; articleSlug: string }>;
}): Promise<Metadata> {
  const { lawId, articleSlug } = await params;
  const data = getArticleData(lawId);
  const article = findArticle(lawId, articleSlug)!;
  const title = head(
    data.law_title,
    article.display_num,
    article.caption,
    isTombstone(article.current.status),
  );
  const years = [...new Set(article.changes.map((c) => c.year))].join("・");
  // Only what every page actually carries: the dated text and the amendment
  // years we hold. "改正前後の条文" is true of deleted articles alone, and the
  // related-article links are absent on a page whose text has moved on.
  const quote = excerpt(article.current);
  const facts = `${jpDate(data.source.asof)}時点の条文と、${years}年の改正内容。`;
  return {
    title: `${title}｜条文と改正履歴`,
    description: quote ? `${title}「${quote}」${facts}` : `${title}の${facts}`,
    alternates: { canonical: `/law/${lawId}/article/${articleSlug}` },
  };
}

export default async function ArticlePageRoute({
  params,
}: {
  params: Promise<{ lawId: string; articleSlug: string }>;
}) {
  const { lawId, articleSlug } = await params;
  const data = getArticleData(lawId);
  const article = findArticle(lawId, articleSlug)!;
  const title = head(
    data.law_title,
    article.display_num,
    article.caption,
    isTombstone(article.current.status),
  );

  return (
    <ArticleDiffTracking lawId={lawId} articleSlug={articleSlug} className="flex flex-col gap-6">
      <BreadcrumbJsonLd
        items={[
          { name: "lexdiff", url: "https://lexdiff.com" },
          { name: data.law_title, url: `https://lexdiff.com/law/${lawId}` },
          {
            name: article.display_num,
            url: `https://lexdiff.com/law/${lawId}/article/${articleSlug}`,
          },
        ]}
      />
      <header>
        <h1 className="text-2xl font-bold">{title}</h1>
        {article.section_path.length > 0 && (
          <p className="mt-1 text-[13px] opacity-70">{article.section_path.join(" › ")}</p>
        )}
      </header>

      <ArticleText
        current={article.current}
        asof={data.source.asof}
        displayNum={article.display_num}
      />

      {article.current_readings && (
        <StagedReadingNote readings={article.current_readings} where="article" />
      )}

      {article.latest_change && (
        <ArticleLatestChange
          change={article.latest_change}
          entry={getLatestChangeEntry(article.latest_change.diff_id, article.article_num)}
          asof={data.source.asof}
          articleNum={article.article_num}
        />
      )}

      {/* spec §6: a tombstone page lists 現在の姿 → 改正直前の条文 → 改正履歴 →
          /diff リンク, with no summary slot. "現行本文に対応する解説は未収録
          です" asserts a current text whose explanation is merely missing --
          false for a repealed article, so the whole section is skipped here. */}
      {!isTombstone(article.current.status) && (
        <section>
          <h2 className="text-[14px] font-bold mb-2">この条文は何をする条文か</h2>
          {article.current_summary ? (
            <p className="leading-[26px]">{article.current_summary.text}</p>
          ) : article.current_summary_withheld ? (
            // Not "未収録": a description existed, and is withheld because it
            // assumes an article this version lacks. Python writes the flag
            // only when it took one away.
            <p className="text-[13px] opacity-70">{STAGED_NOTE_WITHHELD}</p>
          ) : (
            <p className="text-[13px] opacity-70">
              現行本文に対応する解説は未収録です。
              {/* Pointing at the history is false when every card there was
                  withheld for holding a table (#56). Keyed on the flag, as
                  the history card is, not on an empty description. */}
              {article.changes.some((c) => !c.description_withheld) &&
                "収録済み改正時点の説明は改正履歴で確認できます。"}
            </p>
          )}
        </section>
      )}

      {article.former && <FormerArticleText former={article.former} />}

      {/* Marks the history cards' /diff links as such for diff_link_click. */}
      <div data-article-history="">
        <ArticleHistory changes={article.changes} anchor={article.article_num} />
      </div>
      <ArticleLinks lawId={lawId} related={article.related_articles} />

      <Link href={`/law/${lawId}`} className="text-[var(--diff-hunk-text)]">
        {data.law_title}の改正履歴をすべて見る →
      </Link>
    </ArticleDiffTracking>
  );
}
