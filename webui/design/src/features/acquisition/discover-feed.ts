// THE DÉCOUVRIR FEED — the reserve, the pile, and the gesture that spends them.
//
// The last feature surface the dying engine still DREW once the frame had gone,
// and the only one where the conversion is not « React owns the markup ».
// `advanceDeck` mutates the deck's own DOM in place — it inserts a card at the
// back, decrements every `data-depth`, writes an inline transform on the card
// and removes it 440 ms later — and **a replaced node cannot animate**. React
// owning that markup would restore the string it last rendered on the next
// repaint and undo the gesture four rules measure.
//
// SO WHAT MOVED IS OWNERSHIP, NOT THE TECHNIQUE. The containers stay React's,
// their content stays imperative, and both halves are now the FEATURE's — which
// is the whole of the move. `discover-tab.tsx` already draws the containers and
// renders zero children into them, so neither world removes the other's nodes.
//
// THE ENGINE IMPORTS THESE BACK, the way it imports `app/icons.ts` and
// `features/settings/catalog.ts`: its `render()`, its `mountLoaders()`, its
// click delegation and its swipe handlers all still call them by name, and the
// day it goes this file loses an importer rather than a subject.
import i18next from "i18next";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { actionButton, cardColumns, emptyNote, endMark, loadFooterAction, posterGrid, skeleton, surfaceError } from "../../ui/variants";
import { cx } from "../../ui/cva";
import { deckCard, deckHints, suggestionRow, suggestionTile, type Suggestion } from "./discover-cards";
import {
  hasMoreSuggestions, isReserveExhausted, isReserveRead, loadMoreSuggestions, onSourcesLanded, rebuiltWords, reserveUnavailable, suggestions,
} from "./queries";
import { discoverKindInForce, isListApart, type DiscoverKind } from "./discover-kind";
import { failureWords } from "../../lib/refusal";
import { rejectSuggestion } from "./rejection-verb";
import { onReserveReplaced } from "./reserve-positions";
import { heldRights } from "../../lib/account";
import { store } from "../../lib/store-access";
import { icons } from "../../lib/shell-doors";
import { deckPile } from "./variants";
import { adopt, drawKeyedRows, type KeyedRow, LEAVING } from "../../lib/keyed-rows";
import { escapeHtml, svgIcon } from "../../lib/markup-text";
import { heldRecommendationSources, sourcesFailedAlone } from "../../lib/recommendation-sources";

/** How many more the footer asks for at a time. */
const BATCH = 30;

/** How long a card takes to fly out, in milliseconds. */
const FLIGHT = 440;

/** How far, as a share of its height, a card turned by 20° swings past its own width. */
const FLIGHT_TURN_MARGIN = 0.35;

/** The flight's margin past the window's edge, so its curve's tail still ends outside. */
const FLIGHT_MARGIN = 1.25;

/** The key of the empty mark, which no suggestion bears. */
const NOTHING_LEFT = "";

/** How far a dismissed row travels before it is removed, in milliseconds. */
const COLLAPSE = 320;

// THE SENTINEL that asks for more when it comes into view. Module state, as it
// was engine state: one observer, disconnected before each re-arm, because two
// observers on one footer ask twice for the same batch.
let sentinel: IntersectionObserver | null = null;

// WHAT WAS LAST WRITTEN INTO THE FOOT. `discover-tab.tsx`'s effect runs on EVERY commit and asks for the feed to be
// filled: a foot rewritten with the same words would replace its nodes, and a tap landing between `pointerdown` and
// `click` would be lost. The rows have the same care, row by row (`lib/keyed-rows.ts`).
let lastFooter = "";

// WHY THE NEXT PAGE DID NOT COME, until it is asked again; null while none was refused.
let pageFailure: { words: string | undefined } | null = null;

const say = (key: string, values?: Record<string, unknown>) =>
  i18next.t(`discover.${key}`, values ?? {});
const reserve = (): Suggestion[] => (suggestions?.() ?? []) as Suggestion[];
const uiState = () => store.read().state;

/**
 * The order the pile is spent in, minus what has been dismissed.
 *
 * THE ORDER IS DERIVED FROM THE LIST, and it is kept in step with it. It used
 * to be computed once, on the first draw — safe while the list was a fixture
 * that existed before anything ran. It is a query now: the first draw happens
 * before the cards land, so an order computed then is empty and stays empty,
 * and the deck draws nothing for ever.
 *
 * A GROWN RESERVE IS APPENDED TO, NEVER REBUILT. Asking for more suggestions
 * adds pages at the end, and a wholesale re-derivation there would throw away
 * what « Passer » had arranged — the operator would press a button that says
 * it loads more and watch the pile they had ordered shuffle itself. Only a
 * reserve that SHRANK or was never ordered is derived from scratch, which is
 * the case the first draw needs.
 *
 * Returns:
 *     The positions still to be shown, in the order they will be.
 */
export function deckOrder(): number[] {
  const state = uiState();
  const order = state.sugOrder as number[] | undefined;
  const held = reserve().length;
  if (!order || order.length > held) {
    store.write({ sugOrder: reserve().map((one, index) => index) });
  } else if (order.length < held) {
    const arrived = [];
    for (let position = order.length; position < held; position += 1)
      arrived.push(position);
    store.write({ sugOrder: [...order, ...arrived] });
  }
  const gone = uiState().sugGone as Set<number>;
  return (uiState().sugOrder as number[]).filter((one) => !gone.has(one));
}

/**
 * « Passer » — sends a card to the back, so it comes round again.
 *
 * It decides NOTHING, which is the difference between it and « Pas intéressé ».
 *
 * Args:
 *     position: The card's index into the reserve.
 */
export function passerSug(position: number): void {
  const rest = deckOrder().filter((one) => one !== position);
  store.write({ sugOrder: [...rest, position] });
}

/**
 * The empty mark of a deck that CANNOT be refilled, when the layer said why (dev audit D25).
 *
 * « Aucune suggestion pour le moment » promises suggestions that no refresh will bring while no provider that
 * recommends is able to run. The sentence says there is no source and names each one's lack, from the contract's
 * codes; the secret's label is Réglages' own (`settings.secrets.*`), and every value the layer names is escaped.
 *
 * Returns:
 *     The mark, or null when the layer did not say the deck lacks a source.
 */
function noSourceHTML(): string | null {
  const unavailable = reserveUnavailable();
  if (unavailable === undefined || unavailable.reason !== "no_source") return null;
  // WHICH PROVIDER LACKS WHAT is the configuration's: an account that may not read it is told the deck's own state.
  if (!heldRights().holds("configuration.view")) {
    return `<div class="${emptyNote()}" data-part="empty-state"><b>${say("noSourceLead")}</b>
        <p>${say("noSourceUnset")}</p></div>`;
  }
  const lines = unavailable.sources.map((source) => {
    const secret = i18next.t(`settings.secrets.${source.secret}`, { defaultValue: source.secret });
    const provider = i18next.t(`settings.labels.${source.provider}`, { defaultValue: source.provider });
    return `<p data-part="empty-state/source">${escapeHtml(say(`noSourceCause.${source.cause}`, {
      provider, secret, interpolation: { escapeValue: false },
    }))}</p>`;
  });
  return `<div class="${emptyNote()}" data-part="empty-state"><b>${say("noSourceLead")}</b>
        <p>${say("noSourceRest")}</p>${lines.join("")}</div>`;
}

/**
 * The empty mark of a deck with nothing to resemble: the library is empty and nothing is followed.
 *
 * WHAT FILLS IT IS SAID: a first title filed or followed, then the next rebuild, on the schedule the layer tells.
 *
 * Returns:
 *     The mark, or null when the layer did not say so.
 */
function noSeedHTML(): string | null {
  if (reserveUnavailable()?.reason !== "no_seed") return null;
  const rebuilt = rebuiltWords();
  return `<div class="${emptyNote()}" data-part="empty-state"><b>${say("emptyReserve")}</b>
        <p>${say("noSeedRest")}</p><p>${say("noSeedNext")}${rebuilt === undefined ? "" : ` ${escapeHtml(rebuilt)}`}</p></div>`;
}

/**
 * The pile, as markup — or the end mark when it has been spent.
 *
 * ITS « LOAD MORE » IS A FOOTER'S ACTION, NOT THE SCREEN'S (B-315 a). It wore
 * `.btnprimary` — the action-button system, one scale with every primary
 * action in the product — and at the foot of a spent pile that reads as the
 * screen's main path when it is an offer to carry on reading. The operator
 * judged it too big.
 *
 * IT ASKS THE BUTTON SYSTEM FOR A SIZE RATHER THAN SPELLING ONE. The set of
 * sizes is closed in `ui/variants/controls.ts`, so this call site cannot
 * invent a thirty-fifth height and cannot be handed one; what it adds here is
 * the mood. The two halves are `actionButton({ size: "footer" })` and
 * `loadFooterAction()`, in that order, and neither sets what the other sets.
 *
 * THE FIRST REPAIR LEFT THE ICON OUT, and the icon was most of the complaint:
 * this button wears none of the legacy classes whose descendant rules size the
 * action-button system's icons, so its `<svg>` fell back to the
 * replaced-element default and the flex box stretched it to 227 px inside a
 * 245 px-tall button. The `footer` branch sizes it.
 *
 * THREE STATES, THREE CHOSEN SENTENCES: the pile with more to load keeps the
 * deck's words; the LIST says its own, which its « end of the loaded reserve »
 * footer does not contradict; an exhausted reserve says so and offers nothing.
 *
 * Args:
 *     inList: Whether the mark ends the list or the gallery rather than the pile.
 *
 * Returns:
 *     The deck's markup.
 */
/**
 * Whether the last refresh's ask of a recommendation source was refused or went unanswered and no other source answered,
 * as the server serves it. While another answered, an empty reserve is that source having nothing: the deck's own
 * empty sentence is true, and the note above it no longer speaks for it.
 *
 * @returns True when the note above the deck speaks for an empty reserve (row 916).
 */
function aSourceFailed(): boolean {
  return sourcesFailedAlone(heldRecommendationSources());
}

/**
 * The mark of a filtered deck with nothing left: it says which kind, and the way back to both.
 *
 * @param kind The kind shown alone.
 * @returns The mark.
 */
function noneOfKindHTML(kind: Exclude<DiscoverKind, "all">): string {
  return `<div class="${emptyNote()}" data-part="empty-state"><b>${say(`noneOf.${kind}`)}</b>
        <p>${say("noneOfRest")}</p>
        <button class="${cx(actionButton({ size: "footer" }), loadFooterAction())}" data-discover-kind="all">${say("showAll")}</button></div>`;
}

export function nothingLeftHTML(): string {
  const kind = discoverKindInForce(uiState());
  // AN EMPTY RESERVE IS NOT A SPENT ONE: nothing was seen and nothing waits to be loaded. And one
  // not yet answered (in flight, or refused) is not known to be empty: the mark says nothing.
  if (reserve().length === 0) {
    if (!isReserveRead()) return "";
    // NOTHING TO RESEMBLE comes before a source that failed: answering, it would have had nothing to be asked of.
    if (isListApart(kind)) return noneOfKindHTML(kind);
    const bare = noSeedHTML();
    if (bare !== null) return bare;
    if (kind !== "all") return noneOfKindHTML(kind);
    // A SOURCE THAT REFUSED OR DID NOT ANSWER IS SAID ABOVE THE DECK (`./source-note`, row 916): « Aucune suggestion
    // pour le moment » under it would say there is nothing to propose, when nothing could be asked.
    if (aSourceFailed()) return "";
    return noSourceHTML() ?? `<div class="${emptyNote()}" data-part="empty-state"><b>${say("emptyReserve")}</b></div>`;
  }
  // AN OFFER TO LOAD STANDS ONLY WHERE A PAGE IS LEFT. The list and the posters read on by themselves, so they say
  // « all seen » at the true end alone; the pile, which waits to be asked, says which of the two it is.
  const exhausted = isReserveExhausted() || !hasMoreSuggestions();
  if (exhausted && kind !== "all") return noneOfKindHTML(kind);
  const restKey = exhausted ? "allSeenRestExhausted" : "allSeenRest";
  const offer = exhausted
    ? ""
    : `<button class="${cx(actionButton({ size: "footer" }), loadFooterAction())}" data-sugmore="1">${svgIcon(icons.refresh)}${say("loadThirtyMore")}</button>`;
  return `<div class="${emptyNote()}" data-part="empty-state"><b>${say("allSeenLead")}</b>
        <p>${say(restKey, { count: reserve().length })}</p>
        ${offer}</div>`;
}

/** The pile's cards, from the one at the back to the one in hand, which is drawn over the others. */
function pileCards(): KeyedRow[] {
  return deckOrder().slice(0, 3)
    .map((position, depth) => ({ key: reserve()[position].id, markup: deckCard(reserve()[position], position, depth) }))
    .reverse();
}

/**
 * Advances the pile WITHOUT rebuilding it.
 *
 * The top card flies out, the ones behind change depth — and their CSS
 * transition carries them forward — and a new card is inserted at the back,
 * rising from under the deck. Rebuilding the markup would replace every node,
 * and a replaced node cannot animate: that is what made the pile look like it
 * was cutting rather than moving.
 *
 * Args:
 *     position: The card's index into the reserve.
 *     direction: Positive to the right, negative to the left.
 */
export function advanceDeck(position: number, direction: number): void {
  const deck = document.querySelector(".deck");
  const outgoing = deck?.querySelector<HTMLElement>('.dcard[data-depth="0"]');
  if (!deck || !outgoing) return;

  // THE CARD LEAVES THE WINDOW WHOLLY, whatever its width: a fixed 460 px left a
  // desktop's card — wider than that — standing half out of the frame for the
  // whole flight. The
  // distance is what lies between the card's far edge and the window's, plus what
  // the turn swings out, with room for the curve's last few percent — read on the
  // PILE, which the card fills at rest: the card's own box carries the drag.
  const box = deck.getBoundingClientRect();
  const toEdge = direction > 0 ? window.innerWidth - box.left : box.right;
  const distance = Math.round((toEdge + box.height * FLIGHT_TURN_MARGIN) * FLIGHT_MARGIN);
  outgoing.classList.add("out");
  outgoing.style.transform =
    `translateX(${direction > 0 ? distance : -distance}px) rotate(${direction > 0 ? 20 : -20}deg)`;
  outgoing.dataset.depth = "sortie";

  for (const card of deck.querySelectorAll<HTMLElement>(".dcard[data-depth]")) {
    const depth = Number(card.dataset.depth);
    if (!Number.isNaN(depth) && depth > 0) card.dataset.depth = String(depth - 1);
  }

  // The card that takes the place of the top one becomes the swipeable one, and
  // needs the gesture labels the outgoing card carried.
  const newHead = deck.querySelector<HTMLElement>('.dcard[data-depth="0"]');
  const top = newHead ? reserve()[Number(newHead.dataset.deck)] : undefined;
  if (newHead && top && !newHead.querySelector(".dhint"))
    newHead.insertAdjacentHTML("beforeend", deckHints(top));

  // Feed the back of the pile from the order, skipping what is already shown.
  const shown = new Set(
    [...deck.querySelectorAll<HTMLElement>(".dcard")].map((card) => Number(card.dataset.deck)),
  );
  const next = deckOrder().find((one) => !shown.has(one));
  if (next != null) {
    deck.insertAdjacentHTML("afterbegin", deckCard(reserve()[next], next, 3));
    const incoming = deck.querySelector<HTMLElement>('.dcard[data-depth="3"]');
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        if (incoming) incoming.dataset.depth = "2";
      }),
    );
  }

  // WHAT WAS MOVED BY HAND IS SAID, for an answer that lands next to keep it (`refreshDeck`), the one in flight aside.
  outgoing.classList.add(LEAVING);
  const pile = new Map(pileCards().map((row) => [row.key, row]));
  for (const card of deck.querySelectorAll<HTMLElement>(`.dcard:not(.${LEAVING})`)) {
    const row = pile.get(reserve()[Number(card.dataset.deck)]?.id);
    if (row) adopt(card, row);
  }

  window.setTimeout(() => {
    outgoing.remove();
    if (!deck.querySelector(".dcard")) refreshDeck();
  }, FLIGHT);
}

/**
 * Throws the top card off the pile: to the right it is rejected, to the left it goes to the back. The swipe and the
 * buttons under the pile make the same act.
 *
 * Args:
 *     position: The card's index into the reserve.
 *     direction: Positive to the right, negative to the left.
 */
export function throwDeckCard(position: number, direction: number): void {
  // THE CARD IS SPENT FIRST on a rejection, so the pile is fed from the order without it.
  if (direction > 0) void rejectSuggestion(position, redrawFeed);
  else passerSug(position);
  advanceDeck(position, direction);
}

/** Forgets what the foot was last written with, so the next one is really written. */
export function forgetDrawnFeed(): void {
  lastFooter = "";
}

/** Forgets a reading's pages: what the filter changes, before the deck is read again. */
export function restartFeed(): void {
  pageFailure = null;
  sentinel?.disconnect();
  forgetDrawnFeed();
}

/**
 * Draws the pile, card by card: this runs at every answer of the server, and written whole it took the card out of the
 * hand that held it, and its text back to the top.
 */
export function refreshDeck(): void {
  // THE PILE'S OWN BODY, never the loading face or the error, which are React's: rewritten here, they threw at React's
  // next draw and took the whole application down.
  const body = document.querySelector("#deckpile");
  if (!body) return;
  const rows = pileCards();
  if (rows.length === 0) {
    body.innerHTML = nothingLeftHTML();
    return;
  }
  if (!body.querySelector(".deck")) body.innerHTML = `<div class="${deckPile()}" data-part="deck"></div>`;
  drawKeyedRows(body.querySelector(".deck") as Element, rows);
  mountDeck();
}

/**
 * Gives the deck the height actually left in the scrollport.
 *
 * Re-run on every render, on resize — a rotated phone is a different height —
 * and when the bottom bar's reserve is published (`app/tab-bar.tsx`), which
 * lands after the bar has moved. Self-correcting: whatever still overflows is
 * taken back, once — a deck that makes the page scroll is a deck that is not
 * full-screen.
 */
export function mountDeck(): void {
  const deck = document.querySelector<HTMLElement>(".deck");
  const port = document.querySelector("#port");
  if (!deck || !port) return;
  const top = deck.getBoundingClientRect().top - port.getBoundingClientRect().top;
  const height = Math.max(340, Math.round(port.clientHeight - top - 12));
  deck.style.height = height + "px";
  const overflow = port.scrollHeight - port.clientHeight;
  if (overflow > 0) deck.style.height = Math.max(340, height - overflow) + "px";
}

window.addEventListener("resize", mountDeck, { passive: true });

/** Fills the list container with whichever shape the reader chose. */
export function fillSug(): void {
  const box = document.querySelector<HTMLElement>("#sugitems");
  if (!box) return;
  const state = uiState();
  if (state.sugMode === "deck") return refreshDeck();
  const draw = state.sugMode === "poster" ? suggestionTile : suggestionRow;
  const shape = state.sugMode === "poster" ? posterGrid() : cardColumns();
  if (box.className !== shape) box.className = shape;
  // THE ONE ORDER THE DECK READS TOO, what is dismissed already out of it: a
  // suggestion passed comes round again after every one not yet passed.
  const rows = deckOrder()
    .filter((position) => position < (state.sugCount as number))
    .map((position) => ({ key: reserve()[position].id, markup: draw(reserve()[position], position) }));
  // AN EMPTY LIST SAYS SO. Dismissing every drawn suggestion left this
  // container holding nothing at all — no rows and no word — which reads as a
  // surface that has broken rather than one that has run out. It gets the
  // pile's end mark, with the list's own sentence.
  // AND ONE WITH A PAGE TO COME SAYS NOTHING YET: the foot under it is reading that page, or says why it cannot.
  // AND A SOURCE THAT FAILED IS SAID ABOVE: the mark has no words then, and nothing is drawn.
  const mark = rows.length === 0 && !hasMoreSuggestions() ? nothingLeftHTML() : "";
  if (mark !== "") rows.push({ key: NOTHING_LEFT, markup: mark });
  // ROW BY ROW, NEVER THE WHOLE: this runs at every answer of the server, a sheet read ahead included, and the whole
  // list was replaced under the finger that scrolled it.
  drawKeyedRows(box, rows);
}

/**
 * Draws the feed again once the sources' outcome lands, on a deck already drawn (row 916).
 *
 * ONLY ON A READY DECK: on the loading face the body is React's skeletons, and in the slide view it wears the
 * `.deckbody` class the deck's redraw empties — the outcome landing wiped the skeletons.
 */
export function redrawOnSourcesLanded(): void {
  if (uiState().phase !== "ready") return;
  // A PILE THAT STANDS SAYS NOTHING OF THE SOURCES, its end mark alone does: rebuilt, it took the card out of the
  // finger that held it.
  if (uiState().sugMode === "deck" && document.querySelector("#deckpile .dcard")) return;
  redrawFeed();
}

/** Draws the feed again in the shape being read: a card came back, or the reserve moved. */
export function redrawFeed(): void {
  if (uiState().sugMode === "deck") {
    refreshDeck();
    return;
  }
  forgetDrawnFeed();
  fillSug();
  sugFoot();
}

onReserveReplaced(() => {
  pageFailure = null;
  redrawFeed();
});
onSourcesLanded(redrawOnSourcesLanded);

/**
 * « Pas intéressé » — a rejection, reversible because a quick gesture gets it wrong more often
 * than a pressing finger does.
 *
 * Args:
 *     position: The suggestion's index into the reserve.
 */
export function dismissSug(position: number): void {
  if (uiState().sugMode === "deck") {
    // In the deck the whole pile changes, not one row: re-render. The card keeps
    // its place in the order, so an undo restores both.
    void rejectSuggestion(position, redrawFeed);
    refreshDeck();
    return;
  }
  const row = document.querySelector<HTMLElement>(`[data-dismissable="${position}"]:not(.${LEAVING})`);
  if (!row) return;
  void rejectSuggestion(position, redrawFeed);
  sendRowAway(row);
}

/**
 * « Passer », from the list, the gallery or a panel: the suggestion goes to the back of the one order, no notification,
 * it comes round again.
 *
 * @param position The suggestion's index into the reserve; nothing is done of one that is gone.
 */
export function passSug(position: number): void {
  if (position < 0) return;
  if (uiState().sugMode === "deck") {
    passerSug(position);
    refreshDeck();
    return;
  }
  const row = document.querySelector<HTMLElement>(`[data-dismissable="${position}"]:not(.${LEAVING})`);
  if (row) sendRowAway(row);
  passerSug(position);
  fillSug();
  sugFoot();
}

/**
 * Takes a row out of the list: it closes where it stands, and nothing above it moves.
 *
 * @param row The row.
 */
function sendRowAway(row: HTMLElement): void {
  // A POSTER HAS A PLACE IN A GRID, which closes at once: only a row of the list collapses.
  if (!row.matches('[data-part="suggestion/wrap"]')) return row.remove();
  row.style.height = row.getBoundingClientRect().height + "px";
  // ITS HEIGHT IS SAID BEFORE IT CLOSES, in the same task: a drawing that lands now leaves it alone.
  void row.offsetHeight;
  row.classList.add(LEAVING);
  window.setTimeout(() => row.remove(), COLLAPSE);
}

/** Whether anything is left to draw: a card held and not drawn, or a page not read. */
function hasMoreToDraw(): boolean {
  return (uiState().sugCount as number) < reserve().length || hasMoreSuggestions();
}

/**
 * The foot of a list whose next page was refused: why, and « Réessayer ».
 *
 * @param words The server's own reason, when it gave one.
 * @returns The markup, the same surface every failed read draws.
 */
function pageRefusedHTML(words: string | undefined): string {
  return `<div class="${surfaceError()}" data-part="surface-error" role="alert"><b>${
    escapeHtml(i18next.t("surfaces.error.lead", { subject: say("nextPageSubject"), interpolation: { escapeValue: false } }))
  }</b><span data-part="surface-error/detail">${escapeHtml(words ?? i18next.t("surfaces.error.body"))}</span>
    <button data-part="surface-error/retry" data-sugretry="">${escapeHtml(i18next.t("surfaces.error.retry"))}</button></div>`;
}

/** The footer: the end mark, why the next page did not come, or the sentinel that asks for more. */
export function sugFoot(): void {
  const foot = document.querySelector<HTMLElement>("#sugload");
  if (!foot) return;
  if (!hasMoreToDraw()) {
    // THE SENTENCE IS THE SAMPLE'S: a server's reserve says nothing at its end. And a deck that cannot be refilled
    // has no « reserve loaded of 503 » to speak of: the empty mark above says why it is empty.
    // NOR ONE WHOSE SOURCE REFUSED OR DID NOT ANSWER (row 916): the note above the deck says why it is empty.
    const end = readsTheMocksSample() && reserveUnavailable() === undefined && !(reserve().length === 0 && aSourceFailed())
      ? `<p class="${endMark()}">${say("endOfReserve", { loaded: reserve().length })}</p>`
      : "";
    // AN EMPTY FOOT CLEARS ONE STILL STANDING (row 916), as the list above does.
    if (end !== lastFooter || (foot.innerHTML !== "") !== (end !== "")) {
      lastFooter = end;
      foot.innerHTML = end;
    }
    return;
  }
  if (pageFailure !== null) {
    sentinel?.disconnect();
    const refused = pageRefusedHTML(pageFailure.words);
    if (refused !== lastFooter || foot.innerHTML === "") {
      lastFooter = refused;
      foot.innerHTML = refused;
    }
    return;
  }
  // CLASSES, never `style=`: the page is served under a Content-Security-Policy that refuses an
  // inline style attribute. The `!` makes the row's own 62px height yield to the sentinel's 104px.
  const waiting =
    `<div class="flex flex-col gap-[14px]">` +
    `${`<div class="${skeleton({ shape: "row" })} h-[104px]!" data-skeleton=""></div>`.repeat(2)}</div>`;
  if (waiting !== lastFooter || foot.innerHTML === "") {
    lastFooter = waiting;
    foot.innerHTML = waiting;
  }
  sentinel?.disconnect();
  sentinel = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) loadMoreSug();
    },
    { root: document.querySelector("#port"), rootMargin: "260px" },
  );
  sentinel.observe(foot);
}

/** Asks for the next batch, once: the cards held and not drawn yet, else the next page. */
export function loadMoreSug(): void {
  if (uiState().sugLoading || pageFailure !== null || !hasMoreToDraw()) return;
  store.write({ sugLoading: true });
  sentinel?.disconnect();
  const reveal = () => {
    store.write({
      sugLoading: false,
      sugCount: Math.min(reserve().length, (uiState().sugCount as number) + BATCH),
    });
    forgetDrawnFeed();
    fillSug();
    sugFoot();
  };
  // WHAT IS HELD FIRST, THEN THE NEXT PAGE, one at a time and only as the reader comes to it: the header announced
  // 270 films over a list that ended at the twentieth, because nothing here ever sent the cursor back.
  if ((uiState().sugCount as number) < reserve().length) {
    window.setTimeout(reveal, 420);
    return;
  }
  void loadMoreSuggestions().then(reveal, (failure: unknown) => {
    pageFailure = { words: failureWords(failure) };
    reveal();
  });
}

/** Asks again for the page that was refused. */
export function retryMoreSug(): void {
  pageFailure = null;
  loadMoreSug();
  sugFoot();
}

/** Re-arms the sentinel from scratch — the engine's own `mountLoaders`. */
export function remountSuggestionLoader(): void {
  sentinel?.disconnect();
  sentinel = null;
  if (document.querySelector("#sugitems")) {
    fillSug();
    sugFoot();
  }
}
