// GA4 events for reaching an amendment diff from an article page (#50).
//
// Only fixed event names and values taken from the public URL are sent: no
// device ids, no free text, nothing read from cookies or storage.
//
// window.gtag exists only when NEXT_PUBLIC_GA_ID is set and the snippet in
// app/layout.tsx has run. Without it (local builds, blockers, the moment
// before the afterInteractive snippet) the event is dropped: pushing onto
// dataLayer ahead of the snippet's 'js' / 'config' commands is not something
// gtag.js promises to deliver, and nothing here is worth queueing for.

type GtagWindow = Window & {
  gtag?: (...args: unknown[]) => void;
};

/** Where on the article page the /diff link sat. */
export type DiffLinkSource = "latest_change" | "history" | "other";

export type AnalyticsEvent =
  | { name: "diff_block_view"; params: { law_id: string; article_slug: string } }
  | {
      name: "diff_link_click";
      params: { law_id: string; article_slug: string; link_source: DiffLinkSource };
    };

export function trackEvent(event: AnalyticsEvent): void {
  if (typeof window === "undefined") return;
  try {
    const gtag = (window as GtagWindow).gtag;
    if (typeof gtag === "function") gtag("event", event.name, event.params);
  } catch {
    // Analytics must never break the page it observes.
  }
}
