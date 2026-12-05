"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { trackEvent, type DiffLinkSource } from "@/lib/analytics";

/** Wraps an article page and reports two things to GA4 (#50):
 *
 *  - diff_block_view: the latest-change diff block ([data-diff-block]) came
 *    into the viewport. Once per page view; a page without the block sends
 *    nothing.
 *  - diff_link_click: a link to /diff/ anywhere inside was clicked (or
 *    middle-clicked into a new tab). One
 *    delegated listener covers both the latest-change link and the history
 *    cards, so the components that render those links stay server-only. */
export function ArticleDiffTracking({
  lawId,
  articleSlug,
  className,
  children,
}: {
  lawId: string;
  articleSlug: string;
  className?: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const block = ref.current?.querySelector("[data-diff-block]");
    if (!block || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        observer.disconnect();
        trackEvent({
          name: "diff_block_view",
          params: { law_id: lawId, article_slug: articleSlug },
        });
      }
    });
    observer.observe(block);
    return () => observer.disconnect();
  }, [lawId, articleSlug]);

  function onClick(e: React.MouseEvent<HTMLDivElement>) {
    // A middle click opens a new tab and fires auxclick, never click; any
    // other auxclick (right button) only opens a menu and is not a visit.
    if (e.type === "auxclick" && e.button !== 1) return;
    const target = e.target as Element | null;
    const link = target?.closest?.('a[href^="/diff/"]');
    if (!link) return;
    const source: DiffLinkSource = link.closest("[data-latest-change]")
      ? "latest_change"
      : link.closest("[data-article-history]")
        ? "history"
        : "other";
    trackEvent({
      name: "diff_link_click",
      params: { law_id: lawId, article_slug: articleSlug, link_source: source },
    });
  }

  return (
    <div ref={ref} className={className} onClick={onClick} onAuxClick={onClick}>
      {children}
    </div>
  );
}
