// What one tab tells the others of the session they share.
//
// THE SESSION IS THE BROWSER'S, one cookie for every tab: a sign-out asked for in one ends it in all. The others learnt
// it from the server's refusals and called it an expired session (played on dev, 2026-12-29). A session ended from
// another device, or by itself, is told by no tab: each finds it out, and says so.

/**
 * What is told: this browser signs out, before the session ends; the server never confirmed that it did; or it has
 * since, asked again from the sign-in page.
 */
export type TabNews = "signing-out" | "unconfirmed" | "confirmed";

/** The channel the tabs share. */
const CHANNEL = "tm-session";

let channel: BroadcastChannel | null = null;

/**
 * Opens the channel, once.
 *
 * @returns It; null in a browser that has none, where each tab learns of the end from the server.
 */
function opened(): BroadcastChannel | null {
  if (channel === null && typeof BroadcastChannel !== "undefined") channel = new BroadcastChannel(CHANNEL);
  return channel;
}

/**
 * Tells the other tabs of this browser. The one that tells hears nothing.
 *
 * @param news What to tell.
 */
export function tellOtherTabs(news: TabNews): void {
  opened()?.postMessage(news);
}

/**
 * Hears what another tab tells.
 *
 * @param hear What to do with it.
 */
export function onOtherTab(hear: (news: TabNews) => void): void {
  opened()?.addEventListener("message", ({ data }: MessageEvent<TabNews>) => hear(data));
}
