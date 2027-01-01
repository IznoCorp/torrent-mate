// What a screen holds unsaved, kept until its reader has said what becomes of it.
//
// A SCREEN'S DRAFT DIED WITH THE SCREEN: a tick made on a follow's quality page, or a weight typed in the ranking, was
// component state, and « Retour » dropped it without a word (played on dev, 2026-12-26) where Réglages asks. The
// draft lives here instead, under the address of the screen that holds it: a Retour has already stepped off the screen
// when the ladder hears of it, so the screen drawn again finds what was typed, and the frame asks (`app/leave-confirm.ts`).
//
// THE FRAME READS THIS AND NAMES NO SCREEN: each says its name, how many changes wait, and how they are saved.
import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";

/** What a screen says of the draft it holds. */
type Held = {
  /** The translation key of the screen's name, as the question says it. */
  nameKey: string;
  /** How many changes wait to be saved. */
  waiting: number;
  /**
   * Saves them; false when one was not taken, and the reader stays to see why. ABSENT FOR A FORM: what is typed in a
   * creation is nothing yet, and only its own button creates.
   */
  save?: () => Promise<boolean>;
};

const values = new Map<string, unknown>();
const held = new Map<string, Held>();
const underWay = new Map<string, Promise<boolean>>();
const listeners = new Set<() => void>();
/** The address of the last screen drawn that can hold a draft. */
let lastDrawn: string | null = null;

/** Tells every reader the drafts moved. */
function moved(): void {
  for (const listener of [...listeners]) listener();
}

/**
 * Subscribes to the drafts.
 *
 * @param listener What to call when one moves.
 * @returns The unsubscribe.
 */
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Asks to hear every move of the drafts.
 *
 * @param listener What to call.
 */
export function onDraftsMoved(listener: () => void): void {
  listeners.add(listener);
}

/**
 * Keeps a screen's draft.
 *
 * @param address The screen's address.
 * @param value What it holds unsaved.
 */
export function keepDraft(address: string, value: unknown): void {
  values.set(address, value);
  moved();
}

/**
 * Says a screen is drawn, and what it holds unsaved.
 *
 * @param address The screen's address.
 * @param screen Its name, how many changes wait, and how they are saved.
 */
export function sayDrawn(address: string, screen: Held): void {
  lastDrawn = address;
  const before = held.get(address)?.waiting ?? 0;
  held.set(address, screen);
  // A COUNT THAT MOVED IS SAID: the guard of a reload reads it (`app/unload-guard.ts`).
  if (before !== screen.waiting) moved();
}

/**
 * Drops a screen's draft: what it held was saved, or created.
 *
 * @param address The screen's address.
 */
export function forgetDraft(address: string): void {
  values.delete(address);
  held.delete(address);
  moved();
}

/**
 * Saves a screen's draft; while its save is under way, answers that one: the screen's own button and the question
 * asked at the leave never write twice.
 *
 * @param address The screen's address.
 * @param save The screen's save.
 * @returns Whether everything was taken.
 */
function saveOnce(address: string, save: () => Promise<boolean>): Promise<boolean> {
  const already = underWay.get(address);
  if (already !== undefined) return already;
  const saving = save().finally(() => underWay.delete(address));
  underWay.set(address, saving);
  return saving;
}

/** What the frame asks about before the reader leaves: the drafts, as the pending edits' door says its own. */
export type DraftsLeft = {
  /** The translation key of the name of the screen left. */
  nameKey: string;
  /** How many changes wait. */
  waiting: number;
  /** Saves them, and says whether everything was taken; absent when one of them is a form nothing but its button sends. */
  save?: () => Promise<boolean>;
  /** Drops them. */
  drop: () => void;
};

/**
 * What the drafts at some addresses come to.
 *
 * @param addresses The addresses.
 * @returns What to ask about, or null when nothing waits.
 */
function leftAt(addresses: string[]): DraftsLeft | null {
  const waiting = addresses.filter((address) => (held.get(address)?.waiting ?? 0) > 0);
  if (waiting.length === 0) return null;
  const screens = waiting.map((address) => [address, held.get(address)!] as const);
  return {
    nameKey: screens[screens.length - 1][1].nameKey,
    waiting: screens.reduce((count, [, screen]) => count + screen.waiting, 0),
    save: screens.some(([, screen]) => screen.save === undefined) ? undefined : async () => {
      for (const [address, screen] of screens) {
        if (!(await saveOnce(address, screen.save!))) return false;
        forgetDraft(address);
      }
      return true;
    },
    drop: () => waiting.forEach(forgetDraft),
  };
}

/**
 * The draft of the screen a Retour has just stepped off.
 *
 * THE SCREEN LEFT ALONE, never the last one that held a draft: that one may have been left without being asked (a jump
 * of the history), and the Retour of a page gone to since would be held for it.
 *
 * @param left The address the Retour left.
 * @param landed The address the Retour landed on.
 * @returns The draft that would be lost, or null.
 */
export function draftSteppedOff(left: string, landed: string): DraftsLeft | null {
  return left === landed ? null : leftAt([left]);
}

/**
 * Every draft a change of page would lose: the screen drawn's, and those of the screens under it.
 *
 * ASKED OVER THE SCREEN ALONE: a draft whose screen was left some other way waits there, drawn when one comes back, and
 * holds no page one goes to since.
 *
 * @param drawn The address the reader is at.
 * @returns The drafts, or null when none waits, or no screen that can hold one is drawn.
 */
export function draftsHeld(drawn: string): DraftsLeft | null {
  return lastDrawn === drawn ? leftAt([...held.keys()]) : null;
}

/**
 * Every draft held, drawn or left under another screen: what a sign-out would lose.
 *
 * @returns The drafts, or null when none waits.
 */
export function everyDraft(): DraftsLeft | null {
  return leftAt([...held.keys()]);
}

/** Whether any screen, drawn or left under another, holds a change that is not saved. */
export function anyDraft(): boolean {
  return [...held.values()].some((screen) => screen.waiting > 0);
}

/** Drops every draft: a session's end, or a measured state's start. */
export function forgetDrafts(): void {
  values.clear();
  held.clear();
  lastDrawn = null;
  moved();
}

/**
 * Holds a screen's unsaved changes, under the address it is drawn at.
 *
 * @param address The screen's address, decoded.
 * @param empty What it holds before anything is changed; one object, the same at every render.
 * @returns The draft, and what replaces it.
 */
export function useScreenDraft<Draft>(address: string, empty: Draft): [Draft, (next: Draft) => void] {
  const snapshot = () => (values.has(address) ? (values.get(address) as Draft) : empty);
  const draft = useSyncExternalStore(subscribe, snapshot, snapshot);
  const keep = useCallback((next: Draft) => keepDraft(address, next), [address]);
  return [draft, keep];
}

/**
 * Tells the frame what the screen drawn holds unsaved.
 *
 * @param address The screen's address, decoded.
 * @param screen Its name, how many changes wait, and how they are saved.
 * @returns The save, for the screen's own button: one at a time, whoever asks it.
 */
export function useDraftSaid(address: string, screen: Held): () => Promise<boolean> {
  const latest = useRef(screen);
  useEffect(() => {
    latest.current = screen;
    sayDrawn(address, screen);
  });
  return useCallback(() => saveOnce(address, async () => (await latest.current.save?.()) ?? false), [address]);
}
