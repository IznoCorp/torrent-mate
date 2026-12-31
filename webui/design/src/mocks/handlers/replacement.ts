// `askReplacement`, as the layer answers it.
//
// A VERB IS PROVED BY THE STATE IT CHANGES: the ask writes the film's follow, `replacing` raised, and
// that is what « Suivis » reads back. A handler that acknowledged and moved nothing would let a
// screen pass over a build that threw the answer away.
//
// WHAT THE LIBRARY HOLDS is what the search results seed says it holds (`owned`), by identity: the
// dialog opens on such a result. Anything but a film is refused, as the server refuses it, and so are
// a film no seeded result holds and a replacement the account already asks.
import SEARCH_RESULTS from "../seeds/search-results.json";
import { field, text } from "./shared";
import { withAcquisitionFacts } from "./requesters";
import { newFollow } from "./new-follow";
import { claimRequest, requestersOf, signedInId, signedInRights } from "../identity";
import { mockState } from "../state";
import { refused, type MockRequest } from "../router";
import type { components } from "../../contract/types";

type Follow = components["schemas"]["Follow"];

const BAD_REQUEST = 400;
const FORBIDDEN = 403;
const CONFLICT = 409;
const FILM = "movie";
const WAITING = "pending";
const FILM_ONLY = "Only a film is replaced.";
const NOT_HELD = "The library holds no film under this identity.";
const NOT_BETTER = "The quality asked is not above the one of the copy in place.";
const MISSING = "The signed-in account holds none of the rights this operation asks for.";
const QUALITY_UNKNOWN = "The quality of the copy in place is not known.";
const ALREADY_ASKED = "A replacement of this film is already asked.";

/**
 * Whether a seeded search result names this film as held.
 *
 * @param provider The provider the id belongs to.
 * @param providerId The id at that provider.
 * @returns Its seeded result when the library holds it, else undefined.
 */
export function heldFilm(provider: unknown, providerId: unknown) {
  if (typeof provider !== "string" || providerId === undefined || providerId === null) return undefined;
  return SEARCH_RESULTS.results.find((result) => result.kind === FILM && result.owned
    && String((result.ids as Record<string, unknown>)[provider]) === String(providerId));
}

/**
 * Asks the replacement of a held film: its follow, created or joined, carries `replacing`.
 *
 * @param request The request.
 * @returns The film's follow, or the refusal the server answers.
 */
export function askReplacement(request: MockRequest): unknown {
  if (field(request.body, "kind") !== FILM) {
    return refused(BAD_REQUEST, FILM_ONLY, "replacement.film_only", { fields: ["kind"] });
  }
  const held = heldFilm(field(request.body, "provider"), field(request.body, "providerId"));
  if (held === undefined) return refused(CONFLICT, NOT_HELD, "replacement.not_held");
  // WHO MAY NOT DELETE FROM THE LIBRARY asks a quality, and only one above the copy in place.
  const asked = field(request.body, "resolution");
  if (typeof asked !== "string" && !signedInRights().holds("library.delete")) {
    return refused(FORBIDDEN, MISSING, "right.missing", { rights: ["library.delete"] });
  }
  if (typeof asked === "string") {
    const quality = (held as { ownedCopy?: { quality?: string | null } }).ownedCopy?.quality;
    if (quality == null) return refused(CONFLICT, QUALITY_UNKNOWN, "replacement.quality_unknown");
    if (parseInt(asked, 10) <= parseInt(quality, 10)) return refused(CONFLICT, NOT_BETTER, "replacement.not_better", { held: quality });
  }
  const state = mockState();
  const title = text(request.body, "title") || held.title;
  const found = state.follows.find((follow) => follow.title === title);
  // ONE REPLACEMENT AT A TIME: who asks it already is refused and nothing moves; another account joins it.
  if (found?.replacing === true && requestersOf(title).some((one) => one.id === signedInId())) return refused(CONFLICT, ALREADY_ASKED, "replacement.already_asked");
  // A FILM ALREADY FOLLOWED: the follow it stands on, joined, still one.
  if (found !== undefined) {
    const replaced: Follow = { ...found, status: WAITING as Follow["status"], replacing: true };
    state.follows = state.follows.map((follow) => (follow === found ? replaced : follow));
    claimRequest(title, true);
    return withAcquisitionFacts([replaced])[0];
  }
  const added: Follow = {
    ...newFollow(title, FILM, held.year, held.ids as Follow["ids"], held.poster),
    replacing: true,
  };
  state.follows = [added, ...state.follows];
  claimRequest(title, false);
  return withAcquisitionFacts([added])[0];
}
