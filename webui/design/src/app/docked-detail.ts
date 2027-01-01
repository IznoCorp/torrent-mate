// THE DETAIL OF A LIST'S ROW, BESIDE THE LIST (choice 2B of 2027-01-01) — the panel a tap on the row opens, produced by
// the same producer and drawn by the same sheet, standing as a part of the page.
//
// IT IS NO LAYER: nothing is pushed on the history, no scrim is raised, the page keeps its focus and its keys. So
// `panelOpen` stays false and the detail has its own place in the store (`dockedPanel`); every reader that asks whether
// a layer is open answers as if none were, which is the truth.
//
// WHICH ROW is `docked-choice.ts`'s. Here are the list as the document draws it, the producers, the store and the
// address. A ROW IS FOUND BY THE ADDRESS ITS CARD CARRIES, never by a title.
//
// ASKED AGAIN AT EACH CHANGE OF THE LIST, read off the document: a row comes and goes with the reads, the filters, a
// fold and the acts of anyone, and the list's markup is the one thing they all end in.
import type { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";

import { heldRights } from "../lib/account";
import { addressOf, addressSeam, isScreenPath } from "../lib/addresses";
import { panelFitsBeside } from "../lib/beside";
import { fillDockedDoor, followListBesidePanel, type DockedPanel } from "../lib/docked-list";
import { panelLeft } from "../lib/panel-opening";
import { mayRead } from "../lib/rights";
import { bridge, panel, toast } from "../lib/shell-doors";
import { namedBy, needsFor, producerFor } from "../ui/panel/contract";
import { addressedProducer } from "./addressed-producers";
import { reopenAddressedPanel } from "./addressed-panels";
import { createDockedChoice } from "./docked-choice";
import { unwindLayer } from "./layers";
import { lastModality, POINTER_ARRIVAL } from "./input-modality";
import { walk } from "./page-switch";
import { followStaleReads, isTypingInPanel, standAgain } from "./panel-stale-read";
import type { Store } from "./store";

/** A card of the list, whatever it holds. */
const CARD = '[data-part="card"]';
/** What a card is read and walked by. */
const BODY = '[data-part="card/body"]';
/** What stands where a list is still being read. */
const READING = "[data-skeleton]";
/** What says a card is the one shown, for its drawing. */
const CHOSEN = "data-chosen";
/** How long a walk by the arrows waits before its row is written: browsers refuse an address rewritten at each repeat. */
const WALK_REST_MS = 250;

/** What the panel host asks of the detail beside its list. */
export type DockedDetail = {
  /** Draws it again from the cache, where one stands. */
  readonly redraw: () => void;
  /** Asks everything it reads again, a right of the account having moved. */
  readonly standAgain: () => void;
};

/**
 * The address a card opens its detail at: its body's, else the first its controls carry.
 *
 * @param card The card.
 * @returns The address, the row's key; undefined for a card that opens nothing.
 */
function keyOf(card: Element): string | undefined {
  const of = (element: Element | null) => (element as HTMLElement | null)?.dataset.panel || undefined;
  const key = of(card.querySelector(`${BODY}[data-panel]`)) ?? of(card.querySelector("[data-panel]"));
  return key !== undefined && addressedProducer(key) !== null ? key : undefined;
}

/**
 * Installs the detail beside its list.
 *
 * @param store The single owner of the mutable state.
 * @param queryClient The cache the producers read.
 * @returns What the panel host asks of it.
 */
export function installDockedDetail(store: Store, queryClient: QueryClient): DockedDetail {
  const held = <Result>(key: readonly unknown[]): Result | undefined => queryClient.getQueryData<Result>(key as unknown[]);
  let list: HTMLElement | null = null;
  let observer: MutationObserver | null = null;
  /** The row whose facts are drawn, and what they named then. */
  let drawn: { key: string; kind: string; subject: string; named: string | null } | null = null;
  /** Numbers what is asked for, so that an answer come late draws nothing. */
  let asked = 0;
  let walking = 0;
  /** The rows whose reads answered and say nothing of them: their card's address is all there is. */
  const unreadable = new Set<string>();

  const cards = (): HTMLElement[] => (list === null ? [] : [...list.querySelectorAll<HTMLElement>(CARD)]);
  const now = () => (store.read().state.dockedPanel ?? null) as DockedPanel | null;
  const put = (next: DockedPanel | null) => store.write({ dockedPanel: next });
  const produced = (key: string) => {
    const from = addressedProducer(key);
    return from === null ? null : producerFor(from.kind)?.(from.subject, { held }) ?? null;
  };

  /** Asks what a row's producer needs. */
  const read = async (key: string): Promise<void> => {
    const from = addressedProducer(key);
    if (from !== null) {
      await Promise.all(needsFor(from.kind, from.subject).filter((need) => mayRead(need, heldRights))
        .map((need) => queryClient.prefetchQuery(need)));
    }
    if (produced(key) === null) unreadable.add(key);
    else unreadable.delete(key);
  };

  /** Whether the entry stood on is the page's own: a layer's and a screen's are theirs. */
  const onPageEntry = (): boolean =>
    (history.state as { layer?: unknown } | null)?.layer === undefined && !isScreenPath(location.pathname);

  /** Writes the page's address, naming a detail or none, on its own entry. */
  const writeNow = (address: string | undefined): void => {
    if (!onPageEntry()) return;
    const { state } = store.read();
    try {
      bridge.replace(history.state, addressOf(String(state.page ?? ""), state, address));
    } catch (error) {
      // ENGLISH, and not in `fr.json`: a console message is a tool message.
      console.error("docked detail: naming the row refused", error);
    }
  };

  /** Marks the row shown, on a markup that knows nothing of it. */
  const mark = (key: string | null): void => {
    for (const card of cards()) {
      const shown = key !== null && keyOf(card) === key;
      card.toggleAttribute(CHOSEN, shown);
      const body = card.querySelector(BODY);
      if (shown) body?.setAttribute("aria-current", "true");
      else body?.removeAttribute("aria-current");
    }
  };

  const bodyOf = (key: string | null): HTMLElement | null =>
    (key === null ? null : cards().find((card) => keyOf(card) === key)?.querySelector<HTMLElement>(BODY)) ?? null;

  /** Draws the facts of a row, or says none could be read. */
  const draw = (key: string): boolean => {
    const from = addressedProducer(key);
    const descriptor = produced(key);
    if (from === null || descriptor === null) return false;
    const before = now();
    drawn = { key, ...from, named: namedBy(from.kind, from.subject, { held }) };
    // THE SAME FACTS ARE NOT DRAWN TWICE: the list is asked about at each of its changes, most of which are not the row's.
    const same = before?.key === key && before.state === "drawn"
      && JSON.stringify(before.descriptor) === JSON.stringify(descriptor);
    if (!same) put({ key, descriptor, state: "drawn" });
    readStale(from.kind, from.subject);
    return true;
  };

  const show = (key: string | null): void => {
    mark(key);
    const before = now();
    if (key !== null && key === before?.key && before.state === "waiting") return;
    if (key !== null && key === drawn?.key && (isTypingInPanel() || draw(key))) return;
    // ANOTHER ROW'S: what was typed for the one before goes with it.
    if (drawn !== null && drawn.key !== key && !panel.isOpen()) panelLeft();
    asked += 1;
    if (key === null) {
      drawn = null;
      if (before?.key !== null || before.descriptor !== null || before.state !== "drawn") put({ key, descriptor: null, state: "drawn" });
      return;
    }
    if (draw(key)) return;
    const mine = asked;
    drawn = null;
    put({ key, descriptor: before?.descriptor ?? null, state: "waiting" });
    void read(key).then(() => {
      if (mine !== asked) return;
      // SETTLED AGAIN ONCE DRAWN: only its facts say the address it travels at.
      if (draw(key)) choice.settle();
      else put({ key, descriptor: null, state: "failed" });
    });
  };

  const choice = createDockedChoice({
    rows: () => {
      const all = cards().flatMap((card) => {
        const key = keyOf(card);
        return key === undefined ? [] : [{ key, drawn: card.getClientRects().length > 0 }];
      });
      const keys = (rows: typeof all) => [...new Set(rows.map((row) => row.key))];
      return { all: keys(all), drawn: keys(all.filter((row) => row.drawn)) };
    },
    loading: () => list?.querySelector(READING) != null,
    addressOf: (key) => produced(key)?.address ?? (unreadable.has(key) ? key : undefined),
    read: (key) => void read(key).then(() => choice.settle()),
    addressed: () => (onPageEntry() ? addressSeam.parse(location.pathname, location.search).panel || undefined : undefined),
    show,
    write: (address) => {
      // A WALK WRITES WHERE IT STOPS.
      if (walking === 0) writeNow(address);
    },
    // NO ROW HAS IT — a card that left, a detail another list holds: it opens over the page, as it does anywhere.
    unclaimed: (address) => openOver(address),
  });

  /**
   * Opens over the page the panel an address names, the page's own entry keeping none.
   *
   * @param address The address.
   */
  const openOver = (address: string): void => {
    writeNow(undefined);
    reopenAddressedPanel(`?${new URLSearchParams({ [addressSeam.panelParameter]: address }).toString()}`, false);
  };

  /** Asks the list again, and gives the focus to the row that took the place of one it was in. */
  const settle = (): void => {
    const before = choice.chosen();
    choice.settle();
    const after = choice.chosen();
    if (before === null || after === null || after === before) return;
    // ONCE DRAWN: an act of the detail leaves with the row it was of.
    window.setTimeout(() => {
      if (choice.chosen() === after && document.activeElement === document.body) focusRow(bodyOf(after));
    });
  };

  const readStale = followStaleReads(queryClient, {
    open: () => (drawn === null || now() === null ? null : { ...drawn, drawn: now()?.descriptor }),
    redraw: settle,
  });

  // A CARD WHOSE BODY OPENS NOTHING shows, beside its list, the detail another of its controls leads to.
  const tapped = (event: Event): void => {
    const body = (event.target as Element | null)?.closest?.(`${BODY}:not([data-panel])`);
    if (body != null) chooseRowOf(body);
  };

  followListBesidePanel((next) => {
    observer?.disconnect();
    list?.removeEventListener("click", tapped);
    const before = list;
    mark(null);
    list = next;
    if (next === null) {
      window.clearTimeout(walking);
      walking = 0;
      const { chosen: row, waiting } = choice.leave();
      const address = row === null ? undefined : produced(row)?.address ?? row;
      asked += 1;
      drawn = null;
      if (now() !== null) put(null);
      // ANOTHER TAB OR PAGE has its own address; the same one without its panel keeps what it was asked.
      if (before?.isConnected !== true || !onPageEntry()) return;
      // THE WINDOW GREW NARROW: what the reader had chosen opens over the list, as it does there. By default, nothing.
      // AND AN ADDRESS THE LIST HAD NOT ANSWERED FOR, read empty, opens as it does over any page.
      if (waiting !== undefined) openOver(waiting);
      else if (address !== undefined && !panelFitsBeside()) openOver(address);
      return;
    }
    next.addEventListener("click", tapped);
    drawn = null;
    put({ key: null, descriptor: null, state: "waiting" });
    choice.arrive();
    observer = new MutationObserver(settle);
    observer.observe(next, {
      // A FOLD OPENED shows its rows; the marks set here are not among what is followed.
      subtree: true, childList: true, attributes: true, attributeFilter: ["data-panel", "open", "hidden", "aria-expanded"],
    });
  });

  /**
   * Shows the detail of the row a control belongs to.
   *
   * @param control The control.
   * @returns False when it is no row's.
   */
  const chooseRowOf = (control: Element): boolean => {
    const card = control.closest(CARD);
    if (list === null || card === null || !list.contains(card)) return false;
    const key = keyOf(card);
    if (key === undefined) return false;
    window.clearTimeout(walking);
    walking = window.setTimeout(() => {
      walking = 0;
      choice.settle();
    }, WALK_REST_MS);
    choice.choose(key);
    return true;
  };

  fillDockedDoor({
    chooseRowOf,
    chooseAddress(address) {
      if (list === null || panel.isOpen() || !onPageEntry()) return false;
      if (!cards().some((card) => keyOf(card) === address)) return false;
      window.clearTimeout(walking);
      walking = 0;
      choice.choose(address);
      return true;
    },
    claim(address) {
      if (list === null) return false;
      // ON THE PANEL'S OWN ENTRY — a page loaded again once its window has widened — that entry goes first.
      if ((history.state as { layer?: unknown } | null)?.layer === "sheet") {
        unwindLayer("sheet");
        walk.afterUnwind = () => {
          choice.claim(address);
          return true;
        };
        return true;
      }
      choice.claim(address);
      return true;
    },
    chosenControl: () => bodyOf(choice.chosen()),
    landed() {
      if (list === null) return;
      choice.landed();
      window.setTimeout(settle);
    },
  });

  /** Asks what the detail reads again, a right having moved, and says so when its row left with the right. */
  const withdraw = async (): Promise<void> => {
    const shown = drawn;
    const from = location.pathname;
    let gone = false;
    await standAgain(queryClient, {
      open: () => (drawn === null || now() === null ? null : { ...drawn, drawn: now()?.descriptor }),
      redraw: settle,
    }, () => {
      gone = true;
      settle();
    });
    // THE LIST IS READ AGAIN TOO, and may have let the row go before the panel's own reads were done.
    gone ||= shown !== null && shown.named !== null && namedBy(shown.kind, shown.subject, { held }) === null;
    if (gone && location.pathname === from) toast?.show({ message: i18next.t("navigation.panelWithdrawn") });
  };

  return {
    redraw: () => {
      if (list !== null) settle();
    },
    standAgain: () => void withdraw(),
  };
}

/**
 * Gives the focus to a row, without moving the list nor ringing it after a pointer.
 *
 * @param row The row's control, if there is one.
 */
function focusRow(row: HTMLElement | null): void {
  if (row === null) return;
  if (lastModality() !== "keyboard") {
    row.setAttribute(POINTER_ARRIVAL, "");
    row.addEventListener("blur", () => row.removeAttribute(POINTER_ARRIVAL), { once: true });
  }
  row.focus({ preventScroll: true });
}
