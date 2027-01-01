// The address model: which page sits at which path, and which dials a page
// carries in its query.
//
// D1 — the path carries the IDENTITY (which thing is being looked at), the
// query carries the STATE (how it is being looked at). This table is the whole
// of that decision, in one place, and it is the piece that LEFT the engine:
// composing and parsing an address is not navigation logic, it is a naming
// convention, and a naming convention nobody can find is one every reader
// re-invents.
//
// It knows no domain and renders nothing, so it lives here rather than in a
// feature or in the shell.
//
// THE VOCABULARY IS PRODUCTION'S. `/acquisition`, `/media`, `/system` are the
// addresses the shipped app already serves; this prototype replaces that app,
// so adopting a second vocabulary would mean renaming everything twice. A route
// path is a NAME, which is why it is written in English like any other.

/** The store field a page id maps to, and the path that names it. */
export const PAGE_PATHS: Readonly<Record<string, string>> = {
  acq: "/acquisition",
  lib: "/media",
  trackers: "/trackers",
  discover: "/discover",
  play: "/playback",
  sys: "/system",
  maint: "/maintenance",
  cfg: "/settings",
  profile: "/account",
  "no-access": "/no-access",
  accounts: "/accounts",
};

/** The page an address names, for every path the table above declares. */
export const PAGE_OF_PATH: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(PAGE_PATHS).map(([page, path]) => [path, page]),
);

/** The page the bare root stands for — `/` redirects onto its path. */
export const HOME_PAGE = "acq";

// THE ENTRY PAGE OF THE ACCOUNT SIGNED IN (round 10 Q7): the first page of its
// bar, set by the frame once the account's rights are read. The owner's is
// `HOME_PAGE`; a role without Acquisition enters elsewhere, and Back, the exit
// guard and the bare root all read it from here.
let entryPage = HOME_PAGE;

/**
 * Sets the entry page of the account signed in.
 *
 * Args:
 *     page: The page id — the first its role opens, in bar order.
 */
export function setEntryPage(page: string): void {
  entryPage = page;
}

/** The page an address nobody serves lands on. */
export const NOT_FOUND_PAGE = "404";

// The sign-in screen's address. It is not a PAGE — it is a layer that covers
// everything, so it names no entry in the page table — but D1 says every screen
// sits on a real path, and this is a screen: it is the whole of what one sees.
// Its address therefore resolves to the home page UNDERNEATH plus the flag that
// raises it, which is what lets a cold `/login` show the sign-in over a frame
// that is already built rather than over nothing.
export const SIGN_IN_PATH = "/login";

// The screen addresses, each with the page it BELONGS TO. A screen is not a
// PAGE — it is a layer drawn over a frame — but D1 gives it a real path, so
// its address has to resolve to the page UNDERNEATH exactly as `SIGN_IN_PATH`
// does. Resolving it to the not-found page instead puts « this address leads
// nowhere » beneath a screen the operator opened from a stable link, and the
// moment the screen closes that is all they are left with.
//
// AND THE PAGE UNDERNEATH IS THE REAL PARENT, never the home page by default.
// A link opened from outside has no stack to unwind, so what sits under the
// screen is the page it belongs to — the library under a media sheet,
// acquisition under a resolution. Each parent below is read off the surface the
// screen's opener is EMITTED FROM, not chosen: the sheet is the library's
// object, and a resolution, the release picker, the quality profile and the add
// screen are all opened from the acquisition page — a resolution from an
// arrival's card, which is an acquisition card.
//
// This table is the SINGLE declaration the routes, the addressing rule and the
// offline guard are all held against: a screen route with no entry here, or an
// entry no route claims, is a violation, and so is a parent that is not a page
// the page table carries. A `$segment` stands for any one non-empty segment,
// the way the route files write it.
export const SCREEN_PARENTS: Readonly<Record<string, string>> = {
  "/add": "acq",
  "/playback/$deviceId": "play",
  // THE PROFILE THAT HOLDS FOR EVERY FOLLOW is a setting; a follow's own is an acquisition's. The first match answers.
  "/quality/global": "cfg",
  "/quality/$name": "acq",
  "/media/$provider/$id": "lib",
  "/person/$personId": "lib",
  "/studio/$studioId": "lib",
  "/saga/$sagaId": "lib",
  "/releases/$title": "acq",
  "/resolution/$folder": "acq",
  "/acquisition/rules": "acq",
  "/acquisition/rules/new": "acq",
  "/acquisition/rules/$ruleId": "acq",
  "/run/$runUid": "sys",
  "/settings/ranking": "cfg",
  "/accounts/roles/new": "accounts",
  "/accounts/new": "accounts",
};

/** The screen paths alone, for the readers that need the list rather than the
 * hierarchy — matching a path is one of them. */
export const SCREEN_PATHS: readonly string[] = Object.keys(SCREEN_PARENTS);

/**
 * The page a screen address belongs to, for the paths that name a screen.
 *
 * Args:
 *     pathname: The address's path.
 *
 * Returns:
 *     The parent page's id when the path matches a `SCREEN_PARENTS` key, a
 *     `$segment` standing for any one non-empty segment; undefined when the
 *     path names no screen.
 */
export function screenParentOf(pathname: string): string | undefined {
  const asked = pathname.split("/").filter(Boolean);
  for (const declared of SCREEN_PATHS) {
    const segments = declared.split("/").filter(Boolean);
    if (
      segments.length === asked.length &&
      segments.every((segment, index) => segment.startsWith("$") || segment === asked[index])
    )
      return SCREEN_PARENTS[declared];
  }
  return undefined;
}

/**
 * Tells whether a path is one of the screen addresses.
 *
 * Args:
 *     pathname: The address's path.
 *
 * Returns:
 *     True when the path names a screen — one matcher, asked the other way
 *     round, because two matchers over one table are two answers waiting to
 *     differ.
 */
export function isScreenPath(pathname: string): boolean {
  return screenParentOf(pathname) !== undefined;
}

/** The Médiathèque's category pills, by id — what its `cat` dial may say, in the order the pill offers them. */
export const LIBRARY_CATEGORIES: readonly string[] = [
  "all", "movies", "tv", "anim", "standup", "doc", "tvprog", "theater",
];

/** The orders the Médiathèque's list may be read in — what its `sort` dial may say. */
export const LIBRARY_SORTS = ["recent", "az", "year", "kind", "missing"] as const;

/** The sections of Système, by id — what its `section` dial may say, in the order its index lists them. */
export const SYSTEM_SECTIONS = [
  "services", "schedulers", "pipeline", "acts", "runs", "disks", "index", "dependencies", "errors",
] as const;

/** One section of Système. */
export type SystemSection = (typeof SYSTEM_SECTIONS)[number];

// Every dial: the query parameter that carries it, the store field it writes,
// and the value at which it is ABSENT from the address.
//
// « Only what DIFFERS from the opening state is written » is R69's first hold
// and it is kept exactly: the common case has a clean address, and a link
// carries only what it means to carry.
//
// A DIAL THAT DECLARES ITS VALUES takes no other: a `cat` no pill carries drew a
// filter pill with no label over the whole library and stayed in the address
// (preprod reading, 2026-12-26). The value is ignored and the address says so,
// so the arrival settles on the one the page really shows.
//
// A parameter name is a NAME — `topic` rather than the `rub` it replaced.
// A dial belongs to ONE page. That is D1 read literally — the query says how
// THIS surface is being looked at — and it is what keeps `/media?tab=follows`
// from existing: a library address carrying an acquisition dial describes a
// state no screen is in.
const DIALS = [
  { parameter: "tab", field: "acqTab", default: "follows", of: "acq" },
  { parameter: "lens", field: "libLens", default: "cat", of: "lib", values: ["cat", "inc", "rec"] },
  { parameter: "mode", field: "libMode", default: "grid", of: "lib", values: ["grid", "list"] },
  // The « anime » pill became part of « anim »: an address still naming it lands there, and says so.
  { parameter: "cat", field: "libCat", default: "all", of: "lib", values: LIBRARY_CATEGORIES, former: { anime: "anim" } },
  { parameter: "sort", field: "sortKey", default: "recent", of: "lib", values: LIBRARY_SORTS },
  { parameter: "reversed", field: "sortReversed", default: "", of: "lib", values: ["true"] },
  { parameter: "topic", field: "maintTopic", default: "", of: "maint" },
  { parameter: "section", field: "sysSection", default: "", of: "sys", values: SYSTEM_SECTIONS },
  { parameter: "rubric", field: "cfgTopic", default: "", of: "cfg" },
  { parameter: "list", field: "trackersTab", default: "torrents", of: "trackers" },
  { parameter: "tracker", field: "trackersFilter", default: "", of: "trackers" },
  { parameter: "obligation", field: "trackersObligation", default: "", of: "trackers", values: ["done", "open"] },
  { parameter: "watch", field: "playTab", default: "now", of: "play", values: ["now", "history"] },
  { parameter: "viewer", field: "playPerson", default: "", of: "play" },
  { parameter: "since", field: "playPeriod", default: "", of: "play", values: ["7", "30", "365"] },
  { parameter: "medium", field: "playKind", default: "", of: "play", values: ["movie", "episode"] },
  { parameter: "on", field: "playDevice", default: "", of: "play" },
] as const;

/** The parameter the addressed panel travels under — D1's second tier. It
 * belongs to no page: a panel opens over whichever one is showing. */
export const PANEL_PARAMETER = "panel";

/**
 * The name a query pair carries, DECODED — `%70anel` is `panel`.
 *
 * A name is compared after decoding because that is how the reader on the
 * other side sees it: `URLSearchParams` decodes, so `%70anel=` names the panel
 * to everything that opens one, and a comparison against the raw text would
 * agree with none of them. A name that is not valid encoding is compared as it
 * was written — deciding what to do about it is nobody's business here, and
 * throwing would take a whole address down over one malformed pair.
 *
 * Args:
 *     pair: One `name=value` pair of a query string.
 *
 * Returns:
 *     The decoded name, or the raw one when it cannot be decoded.
 */
function decodedName(pair: string): string {
  const name = pair.split("=")[0];
  try {
    return decodeURIComponent(name);
  } catch {
    return name;
  }
}

/**
 * Drops the panel parameter from a query string, keeping the rest verbatim.
 *
 * The panel tier is the one part of an address a reader can ask for and the
 * interface can legitimately decline — the subject may be one nobody holds. The
 * address the arrival is RECORDED at therefore never carries it: either the
 * panel reopened, and it pushes its own entry carrying its own address on top,
 * or it did not, and an address naming a panel nothing opened would be a
 * parameter the interface never honoured.
 *
 * The parameter is recognised by its DECODED name, because the readers that
 * open a panel decode too: matching the raw text let `%70anel=` reopen a panel
 * AND survive this strip, so the entry a Back lands on still named it.
 *
 * The kept pairs are copied as they were WRITTEN rather than re-serialised: a
 * round trip through `URLSearchParams` rewrites `%20` as `+` and would change
 * an address that was only being passed through. « Verbatim » has one
 * exception, and it is the empty pair (`a=1&&b=2`, `?&`): it carries no name
 * and no value, so re-emitting it would be re-emitting punctuation.
 *
 * Args:
 *     search: The query string, leading `?` included or not.
 *
 * Returns:
 *     The query string without the panel parameter and without empty pairs,
 *     leading `?` included when anything is left, and the empty string when
 *     nothing is.
 */
export function withoutPanel(search: string): string {
  const raw = search.startsWith("?") ? search.slice(1) : search;
  const kept = raw
    .split("&")
    .filter((pair) => pair !== "" && decodedName(pair) !== PANEL_PARAMETER);
  return kept.length ? "?" + kept.join("&") : "";
}

/**
 * Sets the panel parameter in a query string, keeping the rest verbatim.
 *
 * The counterpart of `withoutPanel`, and it exists for the one address a page
 * cannot compose: a panel opened over a SCREEN hangs off the screen's own
 * path, which no page table carries. Composing that address from the page
 * UNDERNEATH would push the page's path instead, and the screen — a route, not
 * a layer, since it is the router that mounts it — would stop matching and
 * unmount behind the panel.
 *
 * Args:
 *     search: The query string it is set in, leading `?` included or not.
 *     value: The panel's address, as `<kind>:<subject>`.
 *
 * Returns:
 *     The query string with the panel parameter set, always leading with `?`.
 *     Any parameter already there is kept exactly as it was written, for the
 *     reason `withoutPanel` keeps them: re-serialising an address that is only
 *     being passed through changes it.
 */
export function withPanel(search: string, value: string): string {
  const kept = withoutPanel(search).slice(1);
  const pair = PANEL_PARAMETER + "=" + encodeURIComponent(value);
  return "?" + (kept ? kept + "&" + pair : pair);
}

/** The query parameters any page may carry — read by the addressing guard. */
export const DIAL_PARAMETERS: readonly string[] = [
  ...DIALS.map((d) => d.parameter),
  PANEL_PARAMETER,
];

/** The dials one page carries, by the parameter name each appears under. */
export function dialsOfPage(page: string): readonly string[] {
  return DIALS.filter((dial) => dial.of === page).map((dial) => dial.parameter);
}

/** What an address resolves to: a page, the dials it sets, and, when the page
 * is nobody's, the address exactly as it was asked for. */
export type Destination = {
  page: string;
  dials: Record<string, string>;
  /** The whole address as asked — path AND query. Keeping only the path is
   * still a rewrite: the first write of this state gives back a link the
   * operator never typed, and everything after the `?` has silently gone. */
  notFound?: string;
  /** The sign-in screen is asked for, over whatever page the address names. */
  signIn?: boolean;
  /** The addressed panel asked for, as `<kind>:<subject>`. */
  panel?: string;
  /**
   * The address gave a dial a value its page does not offer: the value is
   * left out of `dials`, and the arrival rewrites the address without it.
   */
  ignored?: boolean;
  /** The address names a SCREEN, and `page` is therefore the page it belongs
   * to rather than the surface the address itself draws. A caller that has to
   * build the path from the hierarchy — the boot, synthesising a stack no
   * gesture left behind — cannot tell the two apart from `page` alone. */
  screen?: boolean;
};

/**
 * Composes the address a state should be seen at.
 *
 * Args:
 *     page: The page id the interface is showing.
 *     values: The current value of every dial, keyed by its STORE FIELD —
 *         the engine's own vocabulary, so a caller reads its state and hands
 *         it over without translating.
 *     panel: The addressed panel showing over the page, as `<kind>:<subject>`.
 *         Absent when none is, and ignored for the not-found page, which is
 *         not a state a panel opens over.
 *
 * Returns:
 *     The path, plus the query for whatever differs from the opening state.
 *     The not-found page composes the address EXACTLY as it was asked for —
 *     `values.notFound`, nothing appended — because a mistyped link that
 *     composes back to some other page's path is the interface rewriting the
 *     operator's address behind their back.
 *
 * Raises:
 *     Error: When the page is one the table does not carry. An id nobody
 *         serves has no address of its own, so composing one is a refusal
 *         rather than a default — a caller that reaches this has a state no
 *         address describes, and inventing one hides that. The not-found page
 *         raises the same way when it is handed no `notFound` to give back.
 */
export function addressOf(
  page: string,
  values: Record<string, unknown>,
  panel?: string,
): string {
  // A not-found address is reproduced verbatim: no dials, and no panel either
  // — a panel over an address that leads nowhere is not a state anyone links
  // to, so a `panel` passed with this page is ignored rather than appended.
  if (page === NOT_FOUND_PAGE) {
    const asked = values.notFound;
    if (typeof asked !== "string" || asked === "") {
      throw new Error(
        `addressOf: page "${NOT_FOUND_PAGE}" needs the address it was asked for, ` +
          "and no notFound was given",
      );
    }
    return asked;
  }
  const path = PAGE_PATHS[page];
  if (path === undefined) {
    throw new Error(`addressOf: no address is declared for page "${page}"`);
  }
  const query = new URLSearchParams();
  if (panel) query.set(PANEL_PARAMETER, panel);
  for (const dial of DIALS) {
    if (dial.of !== page) continue;
    const value = values[dial.field];
    if (value && String(value) !== dial.default) query.set(dial.parameter, String(value));
  }
  const written = query.toString();
  return path + (written ? "?" + written : "");
}

/**
 * Reads back what an address carries.
 *
 * An absent parameter is not « empty », it is « unchanged »: nothing is
 * written for it and the opening state stands.
 *
 * Args:
 *     pathname: The address's path.
 *     search: Its query string, leading `?` included or not.
 *
 * Returns:
 *     The page the path names and the dials the query sets. A screen address
 *     resolves to the page it BELONGS TO — the library under a media sheet,
 *     acquisition under a resolution — and says that it is a screen, so a
 *     caller can tell the page it drew from the page it stands on. The sign-in
 *     screen keeps the home page underneath: it covers everything, so it
 *     belongs to no page in particular. A path
 *     neither a page nor a screen claims resolves to the not-found page,
 *     carrying the address AS ASKED — path AND query, nothing dropped —
 *     because deriving a corrected address from it is the interface rewriting
 *     the operator's link behind their back, which a browser answering 404
 *     never does. Half of it kept is a rewrite too, and a quieter one: the
 *     path survives, the query is gone, and the first write puts the shortened
 *     address in the bar.
 */
export function destinationOf(pathname: string, search: string): Destination {
  if (pathname === SIGN_IN_PATH) return { page: entryPage, dials: {}, signIn: true };
  const query = new URLSearchParams(search);
  // The panel tier is independent of which page shows — a panel opens over
  // whichever surface is underneath, a screen included.
  const panel = query.get(PANEL_PARAMETER) || undefined;
  const parent = screenParentOf(pathname);
  if (parent !== undefined) return { page: parent, dials: {}, panel, screen: true };
  const page =
    PAGE_OF_PATH[pathname] ?? (pathname === "/" ? entryPage : NOT_FOUND_PAGE);
  const dials: Record<string, string> = {};
  let ignored = false;
  for (const dial of DIALS) {
    if (dial.of !== page) continue;
    let value = query.get(dial.parameter);
    if (!value) continue;
    if ("former" in dial && value in dial.former) {
      value = dial.former[value as keyof typeof dial.former];
      ignored = true;
    }
    if ("values" in dial && !(dial.values as readonly string[]).includes(value)) ignored = true;
    else dials[dial.field] = value;
  }
  if (page === NOT_FOUND_PAGE) {
    // Normalised, not re-serialised: the caller may hand the query with its
    // leading `?` or without, and the pairs are kept as they were WRITTEN for
    // the same reason `withoutPanel` keeps them — a round trip through
    // `URLSearchParams` rewrites `%20` as `+`, which is a different address.
    const raw = search.startsWith("?") ? search.slice(1) : search;
    return { page, dials, notFound: pathname + (raw ? "?" + raw : ""), panel };
  }
  return ignored ? { page, dials, panel, ignored } : { page, dials, panel };
}

/**
 * Every dial of the page an address names, each at the value it says — its
 * default when it says none.
 *
 * `destinationOf` leaves a default out, because only what differs is written;
 * a caller putting the page BACK as an entry left it needs the defaults said.
 *
 * Args:
 *     pathname: The address's path.
 *     search: Its query string.
 *
 * Returns:
 *     The page's dial fields and their values; nothing for a screen or an
 *     address nobody serves.
 */
export function pageDialsAt(pathname: string, search: string): Record<string, string> {
  const destination = destinationOf(pathname, search);
  if (destination.screen || destination.notFound !== undefined) return {};
  return Object.fromEntries(
    DIALS.filter((dial) => dial.of === destination.page)
      .map((dial) => [dial.field, destination.dials[dial.field] ?? dial.default]),
  );
}

/** The address model, as the engine asks for it. */
export type AddressSeam = {
  /** The sign-in screen's own path, so the engine writes it by name. */
  signInPath: string;
  /** The page every other page sits on — the root of the hierarchy. The engine
   * synthesises a stack from it on a cold link and steps back onto it when a tab
   * is tapped, and neither is the engine's to name. */
  homePage: string;
  /** The name the addressed panel travels under, so the engine can ask whether
   * an address carried one at all without spelling it itself. */
  panelParameter: string;
  /** A query string with the panel parameter taken off, rest verbatim. */
  withoutPanel: (search: string) => string;
  compose: (state: Record<string, unknown>) => string;
  parse: (
    pathname: string,
    search: string,
  ) => {
    page: string;
    dials: Record<string, string>;
    notFound?: string;
    signIn?: boolean;
    panel?: string;
    screen?: boolean;
    ignored?: boolean;
  };
};

/**
 * The address model, handed to the engine: `compose` turns the state it holds
 * into the address that state should be seen at, `parse` turns an address back
 * into the state it names. It reads `state.page` and the dial fields straight
 * off the object the engine hands over — the engine's own vocabulary, so
 * nothing translates on the way across.
 */
export const addressSeam: AddressSeam = {
  signInPath: SIGN_IN_PATH,
  get homePage() {
    return entryPage;
  },
  panelParameter: PANEL_PARAMETER,
  withoutPanel: withoutPanel,
  compose: (state) => addressOf(String(state.page ?? ""), state),
  parse: destinationOf,
};
