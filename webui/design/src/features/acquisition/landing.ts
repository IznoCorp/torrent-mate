// A landing that names ONE acquisition card — « Voir la carte de la saison »,
// the pointer an absorbed episode's journey and a covered release carry
// (DESIGN maquette-season-recovery § 1.4, DECIDED 2): the tab that holds the
// card, that card scrolled into view, focused and highlighted.
//
// THE TRACKERS DOOR'S SHAPE, ADAPTED: `data-dial="<tab>:<acquisition>"`, the tab
// first, the acquisition's id after the first separator — the id its card serves
// in `acquisitionId` and carries in `data-acquisition` (served-state P2).

// Between the tab and the acquisition, in a dial.
const DIAL_SEPARATOR = ":";
// How long the card is looked for once the tab is drawn — the queue may still
// be answering — and how often.
const LOOK_FOR = 3000;
const LOOK_EVERY = 100;

/**
 * Splits a landing's dial into the tab and the acquisition it names.
 *
 * @param dial The dial, as the control carries it.
 * @returns The tab, and the acquisition's id when one is named.
 */
export function dialParts(dial: string | undefined): { tab?: string; acquisition?: string } {
  if (dial === undefined) return {};
  const at = dial.indexOf(DIAL_SEPARATOR);
  return at === -1 ? { tab: dial } : { tab: dial.slice(0, at), acquisition: dial.slice(at + 1) };
}

// The page the acquisition tabs are on.
const ACQUISITION_PAGE = "acq";

/**
 * Whether the reader is still where a landing put him: on Acquisition, on the tab it opened.
 *
 * @param state The interface's state, read now.
 * @param tab The tab the landing opened.
 * @returns False once he left the page or changed tab.
 */
export function staysOn(state: { page?: unknown; acqTab?: unknown }, tab: string): boolean {
  return state.page === ACQUISITION_PAGE && state.acqTab === tab;
}

/**
 * Brings the card of one acquisition into view once the tab has drawn it,
 * focuses it and marks it landed — the card's own variant draws the ring.
 *
 * THE LOOK ENDS WHEN THE READER LEAVES THE TAB (row 781): the queue may answer after he went elsewhere, and a
 * card found then — the same acquisition's, on another tab — would be scrolled to and focused where he no
 * longer is.
 *
 * @param acquisition The acquisition's id, as its card serves it.
 * @param stays Whether the reader is still on the tab the landing opened, asked at each look.
 * @param drawn The acquisition of the card drawn for it, asked at each look: journeys that share a folder are one card.
 */
export function landOnCard(acquisition: string, stays: () => boolean, drawn: () => string = () => acquisition): void {
  const started = Date.now();
  const look = () => {
    if (!stays()) return;
    const card = [...document.querySelectorAll<HTMLElement>('#view [data-part="card"][data-acquisition]')]
      .find((one) => one.dataset.acquisition === drawn());
    if (card === undefined) {
      if (Date.now() - started < LOOK_FOR) window.setTimeout(look, LOOK_EVERY);
      return;
    }
    card.dataset.landed = "";
    card.tabIndex = -1;
    card.scrollIntoView({ block: "center" });
    card.focus({ preventScroll: true });
  };
  window.setTimeout(look, 0);
}
