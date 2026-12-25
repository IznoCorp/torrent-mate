// What the « + » search field holds, and which answers of the address are its own.
//
// THE FIELD WRITES THE ADDRESS, AND THE ADDRESS ANSWERS A ROUTER TASK LATER. Each keystroke sets the field's text
// and asks for the address `?q=<text>`; the address then reads that text back. On a device that types faster than
// the router answers, the answer to « st » arrives while the field already holds « sta »: taken for a change from
// elsewhere, it rewrote the field to « st » and the « a » was lost (reproduced under CPU throttling x14: « star »
// came out « sar »). An address that merely repeats what the field wrote is an ECHO and moves nothing; one that
// reads something the field never wrote (a suggestion, a recent search, a driven state) still reaches the field.
//
// The state is a plain value so that rendering stays pure: the screen holds it in one `useState` and adjusts it
// during render, which a ref consumed in render could not do under a double render.

/** The field's text, the address it last heard, and what the field wrote that the address has not yet repeated. */
export interface TypedQuery {
  /** The text the field shows. */
  readonly typed: string;
  /** The address's query as last read. */
  readonly heard: string;
  /** The texts the field wrote, oldest first, whose echo has not come back. */
  readonly wrote: readonly string[];
}

/**
 * The state of a field opened on an address.
 *
 * @param query The address's query.
 * @returns The field showing it, with nothing written.
 */
export function openTypedQuery(query: string): TypedQuery {
  return { typed: query, heard: query, wrote: [] };
}

/**
 * The field's text changed by a keystroke: the text is the field's own, and its echo is owed by the address.
 *
 * @param state The state before the keystroke.
 * @param value The text the field now holds.
 * @returns The state after it.
 */
export function typeInto(state: TypedQuery, value: string): TypedQuery {
  return { ...state, typed: value, wrote: [...state.wrote, value] };
}

/**
 * The address was read: tells an echo of what the field wrote from a change from elsewhere.
 *
 * An echo is dropped with every older one (a router that skips an answer never answers it later), and leaves the
 * text alone, which is ahead of it. Anything else is a change from elsewhere: the field follows it and the
 * writes still owed are forgotten, since the address no longer answers them.
 *
 * @param state The state before the address was read.
 * @param query The address's query now.
 * @returns The same state when the address says nothing new, else the state after it.
 */
export function hearQuery(state: TypedQuery, query: string): TypedQuery {
  if (query === state.heard) return state;
  const at = state.wrote.indexOf(query);
  if (at >= 0) {
    // Caught up with the field: nothing is owed any more, whatever stayed in the list.
    const wrote = query === state.typed ? [] : state.wrote.slice(at + 1);
    return { typed: state.typed, heard: query, wrote };
  }
  return { typed: query, heard: query, wrote: [] };
}

/** How long the field waits after a keystroke before it asks: a pause in typing, not every letter. */
export const SEARCH_PAUSE_MS = 400;

/** The search a typing field owes: asked once the typing pauses, or at once on validation. */
export interface PausedSearch {
  /** A keystroke: the search of this text is owed after the pause, replacing the one owed before. */
  type(value: string, ask: (value: string) => void): void;
  /** A validation (« Chercher », Enter): the search is asked now and nothing stays owed. */
  submit(value: string, ask: (value: string) => void): void;
  /** The screen closed: what is owed is dropped. */
  drop(): void;
}

/**
 * The search of a field being typed into, held until the typing pauses.
 *
 * EVERY KEYSTROKE ASKED THE PROVIDERS: « star wars » was nine searches, eight of them for a
 * word nobody meant, under a note saying the search leaves at validation. One search is
 * asked per pause, and a validation asks without waiting.
 *
 * @param pause The pause, in milliseconds.
 * @returns The held search.
 */
export function pausedSearch(pause: number = SEARCH_PAUSE_MS): PausedSearch {
  let owed: ReturnType<typeof setTimeout> | undefined;
  const drop = (): void => {
    if (owed !== undefined) clearTimeout(owed);
    owed = undefined;
  };
  return {
    type(value, ask) {
      drop();
      owed = setTimeout(() => {
        owed = undefined;
        ask(value);
      }, pause);
    },
    submit(value, ask) {
      drop();
      ask(value);
    },
    drop,
  };
}
