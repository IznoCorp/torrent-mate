// THE LIST THE PANEL STANDS BESIDE (choice 2B of 2027-01-01), between the two that know it: the page's split, which
// says which list is drawn, and the shell, which shows the detail of one of its rows (`app/docked-detail.ts`).
import type { PanelDescriptor } from "../ui/panel/contract";

/** The detail beside its list, as the store holds it (`dockedPanel`); nothing there while none stands. */
export type DockedPanel = {
  /** The row it is of; null when the list has none. */
  readonly key: string | null;
  /** Its facts; null while nothing was ever drawn, or when the row's cannot be. */
  readonly descriptor: PanelDescriptor | null;
  /** Whether the facts are the row's, those of the row before while its own are read, or could not be read. */
  readonly state: "drawn" | "waiting" | "failed";
};

/** What the shell answers about the docked detail. */
type DockedDoor = {
  /** Shows the detail of the row a control belongs to. False when it is no row's. */
  readonly chooseRowOf: (control: Element) => boolean;
  /** Shows the detail an address names. False when no row of the list has it. */
  readonly chooseAddress: (address: string) => boolean;
  /** Gives an address read on arrival to the list, which shows its row once it is read. False where none stands. */
  readonly claim: (address: string) => boolean;
  /** The control of the row shown. */
  readonly chosenControl: () => HTMLElement | null;
  /** The history moved to another entry, which says what is shown. */
  readonly landed: () => void;
};

/** The shell's half, null before it is installed. */
export let docked: DockedDoor | null = null;

/**
 * Hands over the shell's half.
 *
 * @param door The verbs; null takes them back.
 */
export function fillDockedDoor(door: DockedDoor | null): void {
  docked = door;
}

let standing: HTMLElement | null = null;
const followers = new Set<(list: HTMLElement | null) => void>();

/**
 * Says a list now stands beside the panel.
 *
 * @param list The element holding its rows.
 * @returns What says it no longer does.
 */
export function standBesidePanel(list: HTMLElement): () => void {
  standing = list;
  for (const follower of followers) follower(list);
  return () => {
    if (standing !== list) return;
    standing = null;
    for (const follower of followers) follower(null);
  };
}

/**
 * Follows which list stands beside the panel.
 *
 * @param follower Told the list, or null when none does any more.
 */
export function followListBesidePanel(follower: (list: HTMLElement | null) => void): void {
  followers.add(follower);
}
