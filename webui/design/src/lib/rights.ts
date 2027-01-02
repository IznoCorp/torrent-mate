// WHAT THIS ACCOUNT MAY DO — one derivation from the answer, and every surface
// reads it (§ 17; DESIGN maquette-l18 § 1.2). In `lib/`, not in the account
// feature, because every feature reads it and invariant 7 forbids a feature
// importing another.
//
// ITS INPUT IS WHAT THE SERVER ANSWERED: the role the account holds, the rights
// that role carries, and the instance's forbidden writes (ruling 23). Its output
// is a closed set of named rights. NO SURFACE COMPARES A ROLE'S NAME — the name is
// for display, and a role renamed in « Comptes » must move nothing but the words.
//
// ADMIN BYPASSES THE LIST (ruling 22: « il contourne les ACL »): the function
// never enumerates its rights, it short-circuits, so a right declared after the
// account signed in is held too. The forbidden writes subtract BEFORE the role
// adds, for every role, Admin's included — which is how the read-only instance
// stays read-only for its owner.
//
// PURE, AND IMPORTED BY THE MOCK'S GUARD TOO: the offer side (a surface draws
// the act) and the refusal side (the call answers 403) read ONE derivation, so
// they cannot disagree about who may do what.
import type { Schemas } from "./contract-schemas";

/** One right of the ACL, in the contract's own names. */
export type Right = Schemas["Right"];

/** Every right of the ACL, in the order Profil and « Comptes » list them. */
export const RIGHTS: readonly Right[] = [
  "library.read", "library.delete", "library.rescrape", "library.details",
  "acquisition.request", "acquisition.follow", "acquisition.pilot.own", "acquisition.pilot.any",
  "acquisition.see.others", "acquisition.todo.view", "acquisition.quality.own", "acquisition.pause.own",
  "acquisition.reassign", "pipeline.control", "trackers.view", "trackers.control", "trackers.upload",
  "system.view", "configuration.view", "configuration.write", "accounts.manage",
  "playback.view",
  "playback.command", "playback.stop",
];

/**
 * Every WRITE right of the ACL — what a forbidden-writes list may name (ruling
 * 23). The view rights are never forbidden writes.
 */
export const WRITE_RIGHTS: readonly Right[] = [
  "library.delete", "library.rescrape", "acquisition.request", "acquisition.follow",
  "acquisition.pilot.own", "acquisition.pilot.any", "acquisition.quality.own", "acquisition.pause.own",
  "acquisition.reassign", "pipeline.control", "trackers.control", "trackers.upload", "configuration.write",
  "accounts.manage", "playback.command", "playback.stop",
];

/** The account as `readAccount` answers it. */
type Account = Schemas["Account"];

/**
 * What one account may do.
 *
 * `known` is false until the account has been read: nothing is held then, so
 * a surface drawn before the answer offers nothing it might have to withdraw.
 */
export type Rights = {
  /** Whether the account has been read at all. */
  readonly known: boolean;
  /** The account's key — what a requester list names it by. */
  readonly id: string;
  /** Whether this environment commands its players: « Lecture » has nothing for the remote's right without it. */
  readonly remoteOn?: boolean;
  /** The instance's forbidden writes, for the ceiling's own sentence. */
  readonly forbidden: readonly Right[];
  /**
   * Whether the account holds a right.
   *
   * @param right The right asked about.
   * @returns True when its role carries it (or it is Admin) and the instance
   *     does not forbid it.
   */
  holds: (right: Right) => boolean;
  /**
   * Whether the account holds at least one of several rights.
   *
   * @param rights The rights asked about.
   * @returns True when any one is held.
   */
  holdsAny: (rights: readonly Right[]) => boolean;
};

/** The rights of an account nobody has read yet: none. */
export const NO_RIGHTS: Rights = {
  known: false,
  id: "",
  remoteOn: false,
  forbidden: [],
  holds: () => false,
  holdsAny: () => false,
};

/** What each account answered may do, derived once: whoever compares two readings of one answer finds them the same. */
const derived = new WeakMap<Account, Rights>();

/**
 * Derives what an account may do from what the server answered: the same rights for the same answer.
 *
 * @param account The answer of `readAccount`, or undefined before it lands.
 * @returns The account's rights.
 */
export function rightsOf(account: Account | undefined): Rights {
  if (account === undefined) return NO_RIGHTS;
  const known = derived.get(account);
  if (known !== undefined) return known;
  const forbidden = account.forbiddenWrites;
  // THE ROLE'S KIND IS THE ONE THING READ OFF THE ROLE, and only here: it is
  // the contract's closed marker of the system role that bypasses the list, not
  // a name a manager can type.
  const bypass = account.role.kind === "admin";
  const carried = new Set<Right>(account.role.rights);
  const holds = (right: Right): boolean =>
    !forbidden.includes(right) && (bypass || carried.has(right));
  const rights: Rights = {
    known: true,
    id: account.id,
    remoteOn: account.remoteOn,
    forbidden,
    holds,
    holdsAny: (asked) => asked.some(holds),
  };
  derived.set(account, rights);
  return rights;
}

/** What an acquisition says of who asked for it. */
type Requested = { requesters?: readonly { id: string }[] };

/**
 * Whether an account asked for an acquisition: what a setting of ITS OWN on it needs, whatever its role pilots.
 *
 * @param acquisition A follow or a queue card.
 * @param rights What the account may do.
 * @returns True when the account is among its requesters.
 */
export function isRequester(acquisition: Requested, rights: Rights): boolean {
  return (acquisition.requesters ?? []).some((one) => one.id === rights.id);
}

/**
 * Whether an acquisition is the account's own to act on (§ 17: « own tunnel »).
 *
 * MEMBERSHIP, NOT SINGLE OWNERSHIP (F27): the account is AMONG its requesters —
 * or holds `acquisition.pilot.any`, which makes every card its own.
 *
 * @param acquisition A follow or a queue card.
 * @param rights What the account may do.
 * @returns True when the account may act on it.
 */
export function isOwn(acquisition: Requested, rights: Rights): boolean {
  return rights.holds("acquisition.pilot.any") || isRequester(acquisition, rights);
}

/**
 * Whether the account is offered « Récupérer la saison N » on a medium.
 *
 * TAKING A SEASON IS PILOTING (`grabSeasonForFollow`): on a followed medium it
 * is offered where the account is among the requesters (or pilots any); on one
 * nobody follows, the take makes the account its requester, so it asks
 * `acquisition.request` as well. Both surfaces that draw the act read this one
 * answer, so the season never offers what the server refuses.
 *
 * @param followed The follow, when the medium is followed.
 * @param rights What the account may do.
 * @returns True when the act is offered.
 */
export function seasonTakeOffered(followed: Requested | undefined, rights: Rights): boolean {
  if (!rights.holdsAny(["acquisition.pilot.own", "acquisition.pilot.any"])) return false;
  return followed === undefined ? rights.holds("acquisition.request") : isOwn(followed, rights);
}

/** A role, as the roster answers it. */
type Role = Schemas["Role"];

/**
 * Whether a role is the system's Admin — the one that bypasses the list and is
 * neither restricted nor modified (ruling 22). Read HERE, beside the bypass, so
 * no surface compares a role's kind itself.
 *
 * @param role The role.
 * @returns True for the Admin role.
 */
export function bypassesRights(role: Role): boolean {
  return role.kind === "admin";
}

/**
 * Whether two answers name the same role — by its key, the one thing that
 * identifies it (a name can be changed in « Comptes »).
 *
 * @param one A role.
 * @param other Another.
 * @returns True when both are one role.
 */
export function sameRole(one: Role, other: Role): boolean {
  return one.id === other.id;
}

/**
 * Whether an account is KNOWN not to hold a right: what hides a word or a door. Before the account is read, nothing is
 * withdrawn; no page that says these words is drawn then.
 *
 * @param rights What the account may do.
 * @param right The right asked about.
 * @returns True for an account read that does not hold it.
 */
export function lacks(rights: Rights, right: Right): boolean {
  return rights.known && !rights.holds(right);
}

/**
 * Whether a medium's sheet opens for an account: its reads are the library's.
 *
 * @param rights What the account may do.
 * @returns False for an account known not to read the library.
 */
export function sheetsOpen(rights: Rights): boolean {
  return !lacks(rights, "library.read");
}

/**
 * Whether an account may make a read that states the rights its address asks, any one of them.
 *
 * @param need The read; one that states none is any signed-in account's.
 * @param rights Says what the account may do, asked only where a right is stated.
 * @returns True when it may.
 */
export function mayRead(need: { right?: Right | readonly Right[] }, rights: () => Rights): boolean {
  return need.right === undefined || rights().holdsAny([need.right].flat());
}
