// The door the pending edits of the settings are asked through.
//
// A SETTING CAN BE EDITED FROM MORE THAN ONE PAGE — the settings page, and the
// page that shows what the setting governs — and the frame draws the one save
// bar over every page that holds such edits (C1, `app/bottom-slot.tsx`). The
// feature that owns the pending edits fills this door; a page that offers a
// setting, and the frame that asks before a page with edits waiting is left
// (`app/leave-confirm.ts`), read it and name no feature.

import type { RequestFailure } from "./query-client";
// WHO HEARS A SAVE: a page drawing what a setting governs re-reads it once the
// setting is written, whichever page wrote it, and once the restart it waited for
// is done — the door names no feature.
const saveListeners: (() => unknown)[] = [];

/**
 * Asks to hear every save of the pending edits.
 *
 * @param listener Called once a save has landed, and once the service restarted on what was saved; it hands back
 *     the promise of its read, if it makes one.
 */
export function onEditsWritten(listener: () => unknown): void {
  saveListeners.push(listener);
}

/**
 * Says a save of the pending edits has landed, or that the service now runs it, from the feature that saved them.
 *
 * @returns When every page it told has read again, or failed to.
 */
export async function editsWritten(): Promise<void> {
  await Promise.allSettled(saveListeners.map(async (listener) => listener()));
}

/** The failure a setting's last write earned: the layer's own answer, kept whole so a surface can say its code. */
export type WriteRefusal = Pick<RequestFailure, "status" | "detail" | "code" | "params">;

/** What another page — and the frame — may ask of the pending edits, through the feature that owns them. */
export type PendingEditsDoor = {
  /** The value a setting will be written as, when an edit of it is pending. */
  pending: (identifier: string) => { value: unknown } | undefined;
  /** Files an edit of one setting — the same edit Réglages files. `kept` leaves it
   * pending although the file already reads that value, so the write is made. */
  file: (identifier: string, value: unknown, kept?: boolean) => void;
  /** The failure the last write of a setting earned — its status, its code and the
   * layer's words — until it is written again. */
  refusal: (identifier: string) => WriteRefusal | undefined;
  /** Whether the last save found this setting's file moved on disk under its edits: nothing of it was written. */
  conflicted: (identifier: string) => boolean;
  /** Whether a write carrying this setting's edit left and is not answered: in flight, or kept offline. */
  held: (identifier: string) => boolean;
  /** How many edits wait — the one answer the bar and the leave confirmation read. */
  waiting: () => number;
  /** Writes every waiting edit, as « Enregistrer » on the bar does. */
  save: () => Promise<void>;
  /** Drops every waiting edit, writing nothing. */
  drop: () => void;
  /** Told of a write another page made over a version of a file: the edits pinned on
   * that same version are pinned on the one it left. */
  written: (file: string, over: string) => Promise<void>;
};

let edits: PendingEditsDoor | undefined;

/**
 * Fills the pending edits' door, from the feature that owns them.
 *
 * @param door What the pending edits answer.
 */
export function fillPendingEditsDoor(door: PendingEditsDoor): void {
  edits = door;
}

/**
 * The pending edits, as another page asks them — ONE table of edits whichever
 * door files into it, so a setting offered on two pages is written once.
 *
 * @returns The door, or undefined before the owning feature has filled it.
 */
export function pendingEdits(): PendingEditsDoor | undefined {
  return edits;
}
