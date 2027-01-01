// THE THREE SHAPES A SUGGESTION IS DRAWN IN — a row, a poster, a deck card.
//
// Découvrir offers one medium three ways and the choice is the reader's, so the
// three emitters live together: what changes between them is the shape, and
// nothing else. They were the dying engine's; they move here with the feed
// because a suggestion is Acquisitions' subject.
//
// MARKUP IS TRANSPLANTED, NOT TRANSLATED: same tags, same classes, same
// `data-*`, so the document-level delegation keeps
// reading exactly what it read before. The card STATES which panel it
// addresses and never how to build it.
//
// THE SHARED EMITTERS ARE CALLED, NEVER COPIED. The engine's `cardHTML` draws
// every card and `ui/tile.ts` every tile in this application; a copy here would
// be a second definition of one shape, and the rows they emit carry the `data-*`
// the delegation reads.
import { icons } from "../../lib/shell-doors";
import type { Schemas } from "../../lib/contract-schemas";
import i18next from "i18next";
import { posterArtwork } from "../../lib/engine-drawing";
import { escapeHtml, svgIcon } from "../../lib/markup-text";
import { ratingOf } from "../../lib/byte-size";
import { identityAttributes } from "../../lib/held-identity";
import { mediumCardMarkup } from "./card-markup";
import { richTextMarkup } from "./rich-text";
import { factsLine, reasonPieces } from "./suggestion-words";
import { followActions } from "./queries";
import { followedByOthersOnly } from "./followed-already";
import { posterArtworkMarkup } from "../../ui/poster";
import { attributesMarkup, tileMarkup } from "../../ui/tile";
import { commitRowMarkup } from "../../ui/rows";
import { deckCaption, deckCardFrame, deckFactsPlace, deckHint, deckMeta, deckPoster, deckReason, deckTitle } from "./variants";

/**
 * Who follows a suggestion the reader does not.
 *
 * @param suggestion The suggestion.
 * @returns That they do, naming them, or null.
 */
export function theirsWords(suggestion: Suggestion): string | null {
  const theirs = followedByOthersOnly(followActions?.all() ?? [], suggestion);
  return theirs === null ? null : i18next.t("screens.add.followedBy", { names: theirs.names });
}

/**
 * The line a suggestion's shapes carry: its facts, and who follows it already.
 *
 * @param suggestion The suggestion.
 * @returns The line.
 */
function lineOf(suggestion: Suggestion): string {
  return [factsLine(suggestion), theirsWords(suggestion)].filter(Boolean).join(" · ");
}

/** One suggestion, as the reserve answers it. */
export type Suggestion = Schemas["Suggestion"];

const say = (key: string, values?: Record<string, unknown>) =>
  i18next.t(`discover.${key}`, values ?? {});

/**
 * A suggestion as a LIST ROW, in the commit row a sideways swipe decides on:
 * thrown LEFT it is passed, thrown RIGHT it is rejected, and the side each travel
 * uncovers says which.
 *
 * Args:
 *     suggestion: The suggestion.
 *     position: Its index into the reserve — what both acts address it by.
 *
 * Returns:
 *     The row's markup.
 */
export function suggestionRow(suggestion: Suggestion, position: number): string {
  return commitRowMarkup(
    mediumCardMarkup({
      title: suggestion.title,
      k: suggestion.kind,
      secondaryLine: lineOf(suggestion),
      // NO RATING CAME, NONE IS DRAWN (row 940): an unknown is never a value.
      note: suggestion.rating === null ? undefined : ratingOf(suggestion.rating),
      reason: reasonPieces(suggestion.why),
      panel: `sug:${suggestion.id}`,
      poster: suggestion.poster,
      ids: suggestion.ids,
    }),
    // THE LEFT SIDE IS UNCOVERED BY A TRAVEL TO THE RIGHT, the right side by one
    // to the left: each says the act its travel commits.
    {
      left: `${svgIcon(icons.x)}${escapeHtml(say("notInterested"))}`,
      right: `${escapeHtml(say("skip"))}${svgIcon(icons.right)}`,
    },
    { "data-part": "suggestion/wrap", "data-dismissable": position },
  );
}

/**
 * A suggestion as a POSTER, in the gallery every other gallery is drawn like.
 *
 * Args:
 *     suggestion: The suggestion.
 *     position: Its index into the reserve.
 *
 * Returns:
 *     The tile's markup.
 */
export function suggestionTile(suggestion: Suggestion, position: number): string {
  return tileMarkup({
    title: suggestion.title,
    subtitle: lineOf(suggestion),
    artwork: posterArtwork(icons, suggestion.poster, suggestion.title, suggestion.kind),
    badge: suggestion.rating === null ? null : { tone: "overlay", text: ratingOf(suggestion.rating) },
    // The sheet before the panel: the registry answers the first registered
    // key in attribute order, and `data-dismissable` is a gesture's marker
    // rather than a verb, so it answers nothing.
    attributes: {
      "data-dismissable": position,
      "data-mediasheet": suggestion.title,
      ...identityAttributes(suggestion.ids, suggestion.kind),
      "data-panel": `sug:${suggestion.id}`,
    },
  });
}

/**
 * A suggestion as a DECK CARD — one card fills the surface, the next ones stack
 * behind it.
 *
 * Tapping the card opens the sheet; a swipe to the left passes it and one to the
 * right rejects it, exactly as in the list, and the next card rises from the
 * deck; a long press opens the panel, exactly as in a gallery.
 *
 * Args:
 *     suggestion: The suggestion.
 *     position: Its index into the reserve.
 *     depth: How far back in the pile it sits — 0 is the one being read.
 *
 * Returns:
 *     The card's markup.
 */
export function deckCard(
  suggestion: Suggestion,
  position: number,
  depth: number,
): string {
  const escape = escapeHtml;
  const artwork = posterArtwork(icons, suggestion.poster, suggestion.title, suggestion.kind);
  const poster = posterArtworkMarkup(
    suggestion.posterHighDefinition ? { ...artwork, source: suggestion.posterHighDefinition } : artwork,
  );
  // THE GESTURE LABELS BELONG TO THE TOP CARD ALONE — it is the only one a
  // finger can reach, and `advanceDeck` moves them with the place rather than
  // with the card.
  const hints =
    depth === 0
      ? `<span class="${deckHint({ side: "left" })}">${say("skip")}</span>` +
        `<span class="${deckHint({ side: "right" })}">${say("notInterested")}</span>`
      : "";
  return `<article class="${deckCardFrame()}" data-part="deck/card" data-deck="${position}" data-depth="${depth}" data-panel="sug:${suggestion.id}">
      <button class="p ${deckPoster()}" data-mediasheet="${escape(suggestion.title)}"${attributesMarkup(identityAttributes(suggestion.ids, suggestion.kind))} aria-label="Fiche de ${escape(suggestion.title)}">
        ${poster}
        <span class="cap ${deckCaption()}">
          <span class="t ${deckTitle()}" data-part="deck/title">${escape(suggestion.title)}</span>
          <span class="m ${deckMeta()}">${escape(lineOf(suggestion))}${suggestion.rating === null ? "" : ` · ${escape(ratingOf(suggestion.rating))}${say("onTmdb")}`}</span>
          <span class="why ${deckReason()}">${richTextMarkup(reasonPieces(suggestion.why))}</span>
        </span>
      </button>
      <div class="${deckFactsPlace()}" data-part="deck/facts" data-deck-facts="${escape(suggestion.id)}" data-verb-fence></div>
      ${hints}
    </article>`;
}

/** The gesture labels the card that takes the top place has to inherit. */
export function deckHints(): string {
  return (
    `<span class="${deckHint({ side: "left" })}">${say("skip")}</span>` +
    `<span class="${deckHint({ side: "right" })}">${say("notInterested")}</span>`
  );
}
