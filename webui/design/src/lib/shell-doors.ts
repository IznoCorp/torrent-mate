// THE SHELL'S FIVE DOORS — the message, the panel, the confirmation, the
// history and the screens.
//
// A verb that shows a message, a producer that closes the panel, a screen that
// steps back: each asks one of these. They are OWNED by the shell's hosts
// (`app/toast-host.ts`, `app/panel-host.ts`, `app/dialog-host.ts`,
// `app/history-bridge.ts`), which
// fill them when they install. They are DECLARED here because a door every
// feature passes through belongs where the frame keeps what it shares: a module
// outside `ui/` and `lib/` that every feature imported would be the hub
// invariant 8 refuses.
//
// THEY ARE `let`, AND THAT IS THE WHOLE MECHANISM — the one
// `engine/seams.ts@c0a5062ac` used. Each is filled at its host's install, after this module has evaluated;
// an ES export is a live binding, so a caller reads the filled value at call
// time, which is the only time it calls.
//
// NOTHING HERE READS `window`, and this module imports nothing.

/** What redraws the page after a verb changed what it shows. Undefined until the boot installs it. */
let redrawVerb: (() => void) | undefined;

/**
 * Redraws the page: the store's version is bumped, so every component reading
 * it reads again, and the surfaces a component cannot draw are filled again.
 * Before the boot has installed the redraw, there is nothing drawn to redraw.
 */
export function redraw(): void {
  redrawVerb?.();
}

/**
 * Fills the redraw door, from the boot.
 *
 * @param verb What redraws the page.
 */
export function fillRedrawDoor(verb: () => void): void {
  redrawVerb = verb;
}

/** The icon paths every surface draws with — the frame's own (`app/icons.ts`), empty until the boot fills it. */
export let icons: Readonly<Record<string, string>> = {};
/** The message's verbs. Undefined until the message host installs. */
export let toast: Window["__toast"];
/** The panel's verbs. */
export let panel: Window["__panel"];
/** The confirmation's verbs. */
export let dialog: Window["__dialog"];
/** A follow as a feature that may not import acquisition reads it: what says its medium, and its key. */
export type FollowedMedium = {
  title: string; kind: string; year?: number | string | null; ids?: Record<string, number | string>;
  /** A film filed since it was asked: deleted, it is not searched again. */
  filedSinceAsked?: boolean;
};
/** The media followed right now — asked by a feature that may not import acquisition. */
export let followedMedia: (() => readonly FollowedMedium[] | undefined) | undefined;
/** Reads the follows where they were never read, and settles once they answered or refused. */
export let readFollows: (() => Promise<void>) | undefined;
/**
 * Whether the environment schedules any automatic search — asked by a feature that may not import acquisition.
 * False once the scheduler has answered that none is; undefined while its answer is unread.
 */
export let searchScheduled: (() => boolean | undefined) | undefined;
/** A follow several people may hold: who else holds it, in one phrase, and whether the account does. */
export type SharedFollow = { others: string; mine: boolean };
/** Who else follows a follow's medium, by its key, null where nobody does. */
export let othersFollowing: ((key: string) => SharedFollow | null) | undefined;
/** Stops one follow, by its key — asked by a feature that may not import acquisition. */
export let stopFollow: ((key: string) => void) | undefined;
/** Rewrites the current history entry's address for a page setting — a tab, a lens. */
export let replaceAddress: (() => boolean) | undefined;
/** Records an arrival inside a page as a new history entry — a panel's link to another tab of it. */
export let recordAddress: (() => boolean) | undefined;
/** Opening the panel an element addresses — the press reads it while the gesture is still the engine's. */
export let openAddressedPanel: ((element: Element) => void) | undefined;
// A link a feature's own verb follows, landing as the `go` verb lands.
export let followLink: ((page: string, dial?: string) => void) | undefined;
/* Every feature's landing door, in the order they were filled. */
const landingDoors: ((page: string, dial?: string) => void)[] = [];

/**
 * What a page puts back at its default when a landing arrives on it — or at the
 * dial the landing names — asked of every feature that filled a landing door;
 * each answers for its own pages and ignores the others.
 *
 * @param page The page landed on.
 * @param dial The dial the landing names, if any.
 */
export function resetLandingDial(page: string, dial?: string): void {
  for (const door of landingDoors) door(page, dial);
}
/** The history primitives the navigation logic speaks through. */
export let bridge: Window["__bridge"];
/** The screen openers. */
export let screens: Window["__screens"];

/**
 * Fills the icons door, from the boot, before anything is drawn.
 *
 * A feature may not import `app/`, and the icon table names the pages, which
 * `lib/` may not: the table stays the frame's and only the door is here.
 *
 * @param paths The icon paths, by name.
 */
export function fillIconsDoor(paths: Readonly<Record<string, string>>): void {
  icons = paths;
}

/**
 * Fills the message door, from the message host's install.
 *
 * @param verbs What showing, hiding and reading a message call.
 */
export function fillToastDoor(verbs: NonNullable<Window["__toast"]>): void {
  toast = verbs;
}

/**
 * Fills the panel door, from the panel host's install.
 *
 * @param verbs What opening, closing and producing a panel call.
 */
export function fillPanelDoor(verbs: Window["__panel"]): void {
  panel = verbs;
}

/**
 * Fills the confirmation door, from the confirmation host's install.
 *
 * @param verbs What opening and closing a confirmation call.
 */
export function fillDialogDoor(verbs: Window["__dialog"]): void {
  dialog = verbs;
}

/**
 * Fills the followed-media door, from the follows' install.
 *
 * @param read What answers the follows held right now, undefined while unread.
 * @param ask What reads the follows where they were never read; it never refuses.
 */
export function fillFollowedMediaDoor(
  read: () => readonly FollowedMedium[] | undefined, ask: () => Promise<void>,
): void {
  followedMedia = read;
  readFollows = ask;
}

/**
 * Fills the scheduled-search door, from the follows' install.
 *
 * @param read What answers whether a search is scheduled, undefined while the scheduler's answer is unread.
 */
export function fillSearchScheduledDoor(read: () => boolean | undefined): void {
  searchScheduled = read;
}

/**
 * Fills the door that says who else follows a medium, from the follows' install.
 *
 * @param read What answers them, null where nobody else follows it.
 */
export function fillOthersFollowingDoor(read: (key: string) => SharedFollow | null): void {
  othersFollowing = read;
}

/**
 * Fills the follow-stopping door, from the follows' install.
 *
 * @param stop What stops the follow a title names, as the follows' own removal does.
 */
export function fillStopFollowDoor(stop: (key: string) => void): void {
  stopFollow = stop;
}

/**
 * Fills the address-replacing door, from the page switch.
 *
 * @param write What rewrites the current entry's address, answering whether it did.
 */
export function fillReplaceAddressDoor(write: () => boolean): void {
  replaceAddress = write;
}

/**
 * Fills the address-recording door, from the page switch.
 *
 * @param write What pushes the current state's address as a new entry, answering whether it did.
 */
export function fillRecordAddressDoor(write: () => boolean): void {
  recordAddress = write;
}

/**
 * Fills the addressed-panel door, from the frame's verbs.
 *
 * @param open What opens the panel an element addresses.
 */
export function fillAddressedPanelDoor(open: (element: Element) => void): void {
  openAddressedPanel = open;
}

/**
 * Fills the link door, from the frame's verbs.
 *
 * @param follow What lands on a page from a link — the `go` verb's landing,
 *     for a verb that does something else first (« Compléter »).
 */
export function fillFollowLinkDoor(follow: (page: string, dial?: string) => void): void {
  followLink = follow;
}

/**
 * Fills the landing door, from a feature that resets a dial on arrival.
 *
 * A page's dials are the page's own — the frame may not name one (invariant 10)
 * and the state-ownership arm reads every write by the keys it can SEE, so the
 * write is made where the dial is understood rather than forwarded as a patch.
 * A control may NAME the dial it lands on (`data-dial`); the frame carries the
 * value without reading it, and the page decides what it means.
 *
 * @param land What a feature does when a landing arrives on one of its pages,
 *     with the dial the landing names, if any.
 */
export function fillLandingDoor(land: (page: string, dial?: string) => void): void {
  landingDoors.push(land);
}

/**
 * Fills the history door, from the history bridge's install.
 *
 * @param primitives The verbs every history write goes through.
 */
export function fillBridgeDoor(primitives: Window["__bridge"]): void {
  bridge = primitives;
}

/**
 * Fills the screens door, from the screen bridge's install.
 *
 * @param openers One opener per screen.
 */
export function fillScreensDoor(openers: Window["__screens"]): void {
  screens = openers;
}
