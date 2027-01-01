// WHICH RECORDS ARE OF ONE MEDIUM — the one place of the interface that says it, and the only one that compares
// titles (`scripts/check-title-match.py` refuses a comparison anywhere else).
//
// THE RULE (the operator, 2027-01-01: identifiers, and failing that title + year + the other criteria of uniqueness):
//  1. A medium is its identifiers and its kind. A film and a show are never one. Two records naming one common
//     provider are the same, or not, by that alone.
//  2. Sharing no provider, they are the same only where title, year AND kind are all said by both and agree, and
//     where nothing else among the candidates of either side agrees too.
//  3. Otherwise it is NOT KNOWN: never a yes. Nothing is withdrawn or done on it, and an act that needed an identity
//     does not leave.
//
// A ONE-YEAR GAP IS NOT KNOWN, never a yes: two catalogues may date one premiere on either side of a new year, and
// two media of one title may be a year apart — nothing here can tell which, so neither is claimed. The server, which
// holds both providers' identifiers, is the one that joins such a pair.
//
// A TITLE ALONE NAMES NO MEDIUM: no function here takes one and answers a record.

/** Provider identifiers, as a record serves them. */
export type Identifiers = Readonly<Record<string, number | string | null | undefined>> | null | undefined;

/** What a record says of its medium. */
export type Medium = { ids?: Identifiers; kind?: unknown; year?: number | string | null; title?: string | null };

/** Whether two records are of one medium, of two, or of nobody knows. */
export type Verdict = "same" | "different" | "unknown";

/** What a medium is. TMDB and TVDB number films and shows apart: `tmdb/53565` names a film AND a TV show. */
export type MediaKind = "movie" | "show";

// The year a library folder appends to its title, sometimes twice.
const YEAR_SUFFIX = /\s*\(((?:19|20)\d{2})\)\s*/g;

/**
 * The kind a read, a card or a follow says, in the contract's two words.
 *
 * A download's `episode` and `season` are a show's; anything else says nothing.
 *
 * @param raw A `kind` as a record carries it.
 * @returns `movie`, `show`, or null when the value names no kind.
 */
export function asMediaKind(raw: unknown): MediaKind | null {
  if (raw === "movie") return "movie";
  return raw === "show" || raw === "episode" || raw === "season" ? "show" : null;
}

/**
 * The title without the year suffix some library titles carry (« Silo (2023) (2023) »): it is not a word of it.
 *
 * @param title The title.
 * @returns The title, its year suffixes removed.
 */
export function baseTitle(title: string): string {
  return String(title).replace(YEAR_SUFFIX, " ").trim();
}

/**
 * The year a record says, or the one its title carries.
 *
 * @param medium The record.
 * @returns The year, or null where nothing says it.
 */
function yearOf(medium: Medium): number | null {
  const said = Number(medium.year);
  if (said > 0) return said;
  const carried = new RegExp(YEAR_SUFFIX.source).exec(medium.title ?? "");
  return carried === null ? null : Number(carried[1]);
}

/**
 * What the identifiers and the kinds alone say of two records (rule 1).
 *
 * @param left One record.
 * @param right The other.
 * @returns `same`, `different`, or `unknown` where they share no provider.
 */
export function compareMedia(left: Medium, right: Medium): Verdict {
  const [one, other] = [asMediaKind(left.kind), asMediaKind(right.kind)];
  if (one !== null && other !== null && one !== other) return "different";
  const shared = Object.keys(left.ids ?? {}).filter((provider) => hasId(left, provider) && hasId(right, provider));
  if (shared.length === 0) return "unknown";
  return shared.every((provider) => String(left.ids?.[provider]) === String(right.ids?.[provider])) ? "same" : "different";
}

/** Whether a record names its medium at one provider. */
function hasId(medium: Medium, provider: string): boolean {
  const id = medium.ids?.[provider];
  return id !== undefined && id !== null && String(id) !== "";
}

/** Whether title, year and kind are said by both records and agree (rule 2, before uniqueness). */
function factsAgree(left: Medium, right: Medium): boolean {
  const kind = asMediaKind(left.kind);
  const year = yearOf(left);
  if (kind === null || kind !== asMediaKind(right.kind) || year === null || year !== yearOf(right)) return false;
  if (!left.title || !right.title) return false;
  return baseTitle(left.title).normalize("NFC") === baseTitle(right.title).normalize("NFC");
}

/**
 * The records among some that are of one medium.
 *
 * BY THE IDENTIFIERS FIRST. Only where none of them names a common provider with it are title, year and kind asked,
 * and then they must pick ONE medium: two candidates that agree, or another record beside the medium that agrees too,
 * and nothing is known.
 *
 * @param medium The medium asked about.
 * @param candidates The records it may be.
 * @param peers The other records on the medium's own side: a list it was drawn in, a selection it was taken in.
 * @returns The candidates that are it; empty where none is, or where nobody knows which.
 */
export function ofTheSameMedium<Candidate extends Medium>(
  medium: Medium, candidates: readonly Candidate[], peers: readonly Medium[] = [],
): Candidate[] {
  const byIdentity = candidates.filter((one) => compareMedia(medium, one) === "same");
  if (byIdentity.length > 0) return byIdentity;
  const agreeing = candidates.filter((one) => compareMedia(medium, one) === "unknown" && factsAgree(medium, one));
  const oneMedium = agreeing.every((one) => one === agreeing[0] || compareMedia(agreeing[0], one) === "same");
  const alone = peers.every((one) => one === medium || compareMedia(medium, one) === "same" || !factsAgree(medium, one));
  return oneMedium && alone ? agreeing : [];
}

/**
 * Whether two records are known to be of one medium.
 *
 * @param left One record.
 * @param right The other.
 * @returns True only where it is known.
 */
export function isOneMedium(left: Medium, right: Medium): boolean {
  return ofTheSameMedium(left, [right]).length > 0;
}

/**
 * Whether two media READ alike — for the words of a sentence that puts them side by side, never to join them.
 *
 * @param one A title.
 * @param other Another.
 * @returns True when they read the same, their year and the case of their letters aside.
 */
export function readsAlike(one: string, other: string): boolean {
  return baseTitle(one).localeCompare(baseTitle(other), undefined, { sensitivity: "base" }) === 0;
}
