// Which badge a follow's tile wears over its poster.
//
// THE TONE A FOLLOW'S STATUS NAMES is the page's vocabulary, so it is read here
// — the same `STATUS_TONE` its chip reads — and the tile only hears which of
// its declared tones to paint. A rating's `note` tone reads over the picture on
// the neutral scrim. Every status tone was drawn with a fill naming a custom
// property no stylesheet declared, so it painted none (B-498).
import type { TileBadgeTone } from "../../ui/variants";
import type { LegendEntry } from "../../ui/legend";
import type { FollowSubject } from "./types";
import { followStatusLabel, gridBadge, STATUS_TONE } from "./follow-vocabulary";

/* The tones the tile draws; a status naming another is drawn neutral. */
const DRAWN: readonly TileBadgeTone[] = ["warning", "info", "waiting", "neutral"];

/**
 * The tile's badge for a status badge.
 *
 * @param badge The status badge, or null when the follow has none. Its tone is
 *     a follow status, or a tone already (`neutral`, `note`).
 * @returns The tile's badge, or null.
 */
export function tileBadgeOf(
  badge: { tone: string; txt?: string } | null | undefined,
): { tone?: TileBadgeTone; text: string } | null {
  if (!badge) return null;
  if (badge.tone === "note") return { tone: "overlay", text: String(badge.txt) };
  const tone = (STATUS_TONE[badge.tone] ?? badge.tone) as TileBadgeTone;
  return { tone: DRAWN.includes(tone) ? tone : "neutral", text: String(badge.txt) };
}

/**
 * What the colours of a grid's badges mean: a colour alone cannot be guessed (a member, 2027-01-01).
 *
 * @param follows The follows the grid draws.
 * @returns One entry per colour present, in the grid's order, with every state it says here.
 */
export function badgeLegend(follows: readonly FollowSubject[]): LegendEntry[] {
  const words = new Map<TileBadgeTone, string[]>();
  for (const follow of follows) {
    const tone = tileBadgeOf(gridBadge(follow))?.tone;
    if (tone === undefined) continue;
    const said = words.get(tone) ?? [];
    const word = followStatusLabel(follow);
    words.set(tone, said.includes(word) ? said : [...said, word]);
  }
  return [...words].flatMap(([tone, said]) => (tone === "overlay" ? [] : [{ key: tone, tone, label: said.join(" · ") }]));
}
