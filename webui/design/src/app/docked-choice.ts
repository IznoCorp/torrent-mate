// WHICH ROW'S DETAIL STANDS BESIDE ITS LIST (choice 2B of 2027-01-01), and what the address says of it.
//
// The first row is shown by default and that default is written nowhere: only a row the reader chose is named by the
// address, in place of the one before. The list stays a list when a row leaves it: the one after it is shown.
//
// IT TOUCHES NEITHER THE DOCUMENT NOR THE HISTORY: `docked-detail.ts` hands it both.

/** The list, as the choice reads it, and what it asks of the shell. */
export type DockedList = {
  /** The rows' keys in the order drawn: all of them, and those a reader sees (a closed fold hides its own). */
  readonly rows: () => { readonly all: readonly string[]; readonly drawn: readonly string[] };
  /** Whether the list is still being read. */
  readonly loading: () => boolean;
  /** The address the detail of a row travels at; undefined while its facts are not read, which alone say it. */
  readonly addressOf: (key: string) => string | undefined;
  /** Reads a row's facts; the choice is settled again once they are, or cannot be. */
  readonly read: (key: string) => void;
  /** The detail the entry stood on names, if it is the page's own. */
  readonly addressed: () => string | undefined;
  /** Shows a row's detail, or none. Asked again for the same row, it draws it on what is now held. */
  readonly show: (key: string | null) => void;
  /** Writes the detail's address in place, or takes it off. */
  readonly write: (address: string | undefined) => void;
  /** An address no row of the list has. */
  readonly unclaimed: (address: string) => void;
};

/** The choice's verbs. */
export type DockedChoice = {
  /** A list now stands beside its detail. */
  readonly arrive: () => void;
  /** Gives a detail's address to the list, which shows its row once it is read. */
  readonly claim: (address: string) => void;
  /** The reader chose a row. */
  readonly choose: (key: string) => void;
  /** The list, or what it reads, may have changed. */
  readonly settle: () => void;
  /** The history moved to another entry. */
  readonly landed: () => void;
  /**
   * The two stand side by side no more: the row the reader had chosen, null for a default, and the address the list
   * was given and had not answered for.
   */
  readonly leave: () => { readonly chosen: string | null; readonly waiting: string | undefined };
  /** The row shown. */
  readonly chosen: () => string | null;
};

/**
 * The row that takes the place of one that left: the first after it that is still there, else the last before it.
 *
 * @param known The rows as they were.
 * @param gone The one that left.
 * @param rows The rows now.
 * @returns Its key, or null when the list is empty.
 */
export function rowAfter(known: readonly string[], gone: string | null, rows: readonly string[]): string | null {
  const at = gone === null ? -1 : known.indexOf(gone);
  if (at === -1) return rows[0] ?? null;
  const still = (key: string) => rows.includes(key);
  return known.slice(at + 1).find(still) ?? known.slice(0, at).reverse().find(still) ?? rows[0] ?? null;
}

/**
 * What an address is about, whatever its kind: a medium's row (`media:show:tvdb:1`) opens a follow (`follow:tvdb:1`).
 *
 * IT ONLY SAYS WHICH ROWS TO ASK: one number may name a film and a series, and a producer asks the server for what it
 * draws, so none is asked about a row that cannot be the one.
 *
 * @param address The address.
 * @returns Its provider and identifier, its last two parts.
 */
function subjectOf(address: string): string {
  return address.split(":").slice(-2).join(":");
}

/**
 * Follows the row whose detail stands beside its list.
 *
 * @param list The list.
 * @returns The verbs.
 */
export function createDockedChoice(list: DockedList): DockedChoice {
  let standing = false;
  let chosen: string | null = null;
  /** Whether the reader chose it, the address then naming it. */
  let named = false;
  let wanted: string | undefined;
  let known: readonly string[] = [];

  const settle = (): void => {
    if (!standing) return;
    const { all, drawn } = list.rows();
    if (drawn.length === 0 && list.loading()) return;
    if (wanted !== undefined) {
      const asked = wanted;
      const near = all.filter((key) => subjectOf(key) === subjectOf(asked));
      const row = near.find((key) => key === asked) ?? near.find((key) => list.addressOf(key) === asked);
      if (row === undefined && list.loading()) return;
      const unread = row === undefined ? near.filter((key) => list.addressOf(key) === undefined) : [];
      if (unread.length > 0) return unread.forEach(list.read);
      wanted = undefined;
      if (row === undefined) list.unclaimed(asked);
      else {
        chosen = row;
        named = true;
      }
    }
    if (chosen === null || !all.includes(chosen)) chosen = rowAfter(known, chosen, drawn);
    known = all;
    // NOTHING LEFT TO NAME: the row that comes next comes by default.
    if (chosen === null && named) {
      named = false;
      if (list.addressed() !== undefined) list.write(undefined);
    }
    list.show(chosen);
    const address = chosen === null ? undefined : list.addressOf(chosen);
    if (named && address !== undefined && list.addressed() !== address) list.write(address);
  };

  const reset = (): void => {
    chosen = null;
    named = false;
    wanted = undefined;
    known = [];
  };

  return {
    arrive() {
      reset();
      standing = true;
      wanted = list.addressed();
      settle();
    },
    claim(address) {
      wanted = address;
      settle();
    },
    choose(key) {
      wanted = undefined;
      chosen = key;
      named = true;
      settle();
    },
    settle,
    landed() {
      wanted = list.addressed();
      named = false;
    },
    leave() {
      const left = { chosen: named ? chosen : null, waiting: wanted };
      standing = false;
      reset();
      return left;
    },
    chosen: () => chosen,
  };
}
