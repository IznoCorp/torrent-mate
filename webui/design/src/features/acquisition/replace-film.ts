// « REMPLACER » A FILM THE LIBRARY ALREADY HOLDS: the confirmation, then the request (`askReplacement`).
//
// A film the library holds is one file: acquiring it again replaces what is there, so the act asks first
// (DOIT-8). The confirmation says WHAT goes — the folder and its quality, as the server read them
// (`SearchResult.ownedCopy`) — and WHEN: the copy in place stays until the new one is filed over it, by
// the filing's own rule for films. Where the filing will wait (the copy in place still seeds from these
// very files, or what it owes cannot be read) the confirmation says so, in the server's own answer. It says
// too WHAT may take its place: only a release the ranking scores above the copy in place, or, when the
// copy's quality was never read, any release the profile keeps — which the person then confirms knowing.
//
// TWO EMITTERS, ONE CONFIRMATION. The « + » screen's result carries its position in the search; the sheet
// of an owned film carries the film's identity and asks the provider search for it, which answers the
// same result with the same `ownedCopy`.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, panel, toast } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { heldRights } from "../../lib/account";
import { HELD, read, send, sharedQueryClient } from "../../lib/query-client";
import { neverHeldWords } from "../../lib/unsent-words";
import { dayOf } from "../../lib/clock";
import type { DialogBlock } from "../../ui/dialog/contract";
import { resultAt } from "./result-at";
import { identifying } from "./add-visit";
import { replacesHeld } from "./add-held";
import type { SearchResult, SearchResults } from "./types";

/** The provider a film's replacement is asked by: a film's identity is TMDB's. */
const FILM_PROVIDER = "tmdb";
/** The right that replaces the copy by whatever the ranking scores above it: the filing deletes what the library holds. */
const ANY_COPY = "library.delete";
/** The right that asks the film again above the copy in place, and only so (operator, 2026-12-31). */
const OWN_QUALITY = "acquisition.quality.own";
/** The qualities a film is asked in, lowest first. */
const QUALITIES = ["720p", "1080p", "2160p"] as const;
type Quality = (typeof QUALITIES)[number];
/** The addresses whose answers a replacement asked changes: the follows, the queue, the search. */
const ACQUISITION = "/api/v1/acquisition";

/** The films whose replacement this session asked, by TMDB id: said « demandé » before any read comes back. */
const asked = new Set<number>();

/** Says one of the replacement's sentences. */
function say(key: string, options?: Record<string, unknown>): string {
  return i18next.t(`verbs.replacement.${key}`, options);
}

/**
 * The TMDB id a film result carries.
 *
 * @param result A search result.
 * @returns The id, or undefined when the result carries none the request can send.
 */
function filmId(result: SearchResult): number | undefined {
  const id = Number((result.ids as Record<string, unknown> | null | undefined)?.[FILM_PROVIDER]);
  return Number.isInteger(id) && id > 0 ? id : undefined;
}

/**
 * The qualities strictly above the copy in place.
 *
 * @param result The held film.
 * @returns Them, lowest first; none for a copy whose quality nothing says.
 */
function above(result: SearchResult): Quality[] {
  const held = result.ownedCopy?.quality;
  return held == null ? [] : QUALITIES.filter((one) => parseInt(one, 10) > parseInt(held, 10));
}

/**
 * Whether the account may ask for some other copy of a held film.
 *
 * @param result The held film.
 * @returns True for who may delete from the library, and for who chooses its own quality where one is above the copy.
 */
function mayReplace(result: SearchResult): boolean {
  const rights = heldRights();
  return rights.holds(ANY_COPY) || (rights.holds(OWN_QUALITY) && rights.holds("acquisition.request") && above(result).length > 0);
}

/**
 * Whether the account is offered the replacement of a result.
 *
 * ABSENT, NEVER GREYED, for an account that may neither delete from the library nor ask for a better copy than
 * the one in place (§ 17), for anything but a film the library holds, in the identify mode (the result is attached to a folder, nothing is replaced),
 * and for a film with no identity to send.
 *
 * @param result A search result.
 * @returns True when « Remplacer » is offered.
 */
export function replacementOffered(result: SearchResult): boolean {
  return !identifying() && replacesHeld(result) && filmId(result) !== undefined && mayReplace(result);
}

/**
 * Whether the account asks a replacement of the film that is not ended: the server said so, or this session asked it.
 * Another account's is joined, and the server says nothing of it.
 *
 * @param result A search result.
 * @returns True when a second ask would be refused.
 */
export function replacementAsked(result: SearchResult): boolean {
  const id = filmId(result);
  return result.ownedCopy?.replacing === true || (id !== undefined && asked.has(id));
}

/**
 * What the filing will meet of the held copy's seeding, when it will wait.
 *
 * @param result The held film.
 * @returns The sentence; undefined when the filing replaces at once (nothing owed, or a copy seeded elsewhere),
 *     or when the server served no reading of the copy.
 */
function seedingWords(result: SearchResult): string | undefined {
  const copy = result.ownedCopy;
  if (copy === undefined) return undefined;
  if (copy.seedDuty === null) return say("seed.unreadable");
  if (copy.seedDuty === "unknown") return say("seed.unknown");
  if (copy.seedDuty !== "waits") return undefined;
  return copy.seedOwedUntil == null ? say("seed.waits") : `${say("seed.waits")} ${say("seed.until", { date: dayOf(copy.seedOwedUntil) })}`;
}

/**
 * What the confirmation says: the copy in place, when it goes, and what the filing waits for.
 *
 * @param result The held film.
 * @returns The confirmation's body.
 */
function confirmationBody(result: SearchResult): DialogBlock[] {
  const copy = result.ownedCopy;
  const folders = copy?.folders ?? [];
  const seeding = seedingWords(result);
  const compared = copy?.quality != null;
  const anyCopy = heldRights().holds(ANY_COPY);
  return [
    {
      type: "facts",
      label: say("inPlace"),
      entries: [
        { label: say("folder"), value: folders.length > 0 ? folders.join(", ") : say("folderUnread") },
        { label: say("quality"), value: copy?.quality ?? say("qualityUnread") },
      ],
    },
    { type: "paragraph", runs: [{ text: say("searched") }, { text: say("staysUntilFiled"), strong: true }] },
    // WHAT MAY TAKE ITS PLACE. The server compares every release with the copy in place, by the ranking, and
    // takes none that is not scored above it. A copy whose quality it could not read is compared with nothing:
    // said here, so the person confirms knowing the new version may be lower (no silent replacement).
    compared
      ? { type: "paragraph" as const, runs: [{ text: say(anyCopy ? "onlyBetter" : "onlyAbove") }] }
      : { type: "warning" as const, strong: say("uncompared.heading"), text: say("uncompared.text") },
    ...(seeding === undefined ? [] : [{ type: "warning" as const, strong: say("seed.heading"), text: seeding }]),
    ...(copy !== undefined && !copy.diskReadable
      ? [{ type: "warning" as const, strong: say("disk.heading"), text: say("disk.unreadable") }]
      : []),
  ];
}

/**
 * Sends the replacement, then says what the server answered.
 *
 * NEVER HELD (`write-holding.ts`): a replay days later would replace a film the reader kept since. A
 * refusal is said in its code's words, and nothing is marked asked.
 *
 * NO YEAR IS SENT: the result says the library's, and the releases are told apart by the provider's, which the server
 * reads itself.
 *
 * @param result The held film.
 * @param resolution The quality asked, above the copy's; left out by who may take any better copy.
 */
async function askReplacement(result: SearchResult, resolution?: Quality): Promise<void> {
  const id = filmId(result);
  if (id === undefined) return;
  try {
    const answer = await send("POST", `${ACQUISITION}/replacements`, {
      title: result.title,
      kind: "movie",
      provider: FILM_PROVIDER,
      providerId: id,
      ...(resolution === undefined ? {} : { resolution }),
    });
    if (answer === HELD) return;
  } catch (failure) {
    toast?.show({ message: neverHeldWords(failure, "verbs.replacement.refused") });
    return;
  }
  asked.add(id);
  // THE FOLLOWS, THE QUEUE AND THE SEARCH ALL CHANGED: the film is asked, its card exists, its result
  // reads « remplacement demandé ».
  void sharedQueryClient?.invalidateQueries({
    predicate: (query) => typeof query.queryKey[0] === "string" && query.queryKey[0].startsWith(ACQUISITION),
  });
  store.touch();
  toast?.show({ message: say("asked", { title: result.title }) });
}

/**
 * Asks before a held film is replaced, saying what goes and when.
 *
 * @param result The held film, as the provider search answered it.
 */
export function askBeforeReplace(result: SearchResult): void {
  // WHO MAY NOT DELETE FROM THE LIBRARY says which quality: one act for each above the copy in place.
  const qualities: (Quality | undefined)[] = heldRights().holds(ANY_COPY) ? [undefined] : above(result);
  dialog?.open({
    heading: say("heading", { title: result.title }),
    body: confirmationBody(result),
    actions: [
      ...qualities.map((quality) => ({
        text: quality === undefined ? say("replace") : say("askIn", { quality }),
        tone: "danger" as const,
        run: () => {
          dialog?.close();
          return askReplacement(result, quality);
        },
      })),
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

// THE « + » SCREEN'S ACT: the result by its position in the search on screen, as « add » carries it.
registerVerb("replace", (value) => {
  const result = resultAt(value);
  if (result === undefined || !replacementOffered(result) || replacementAsked(result)) return;
  // The act lives in the result's panel, which must not stay open behind the confirmation.
  panel?.close();
  askBeforeReplace(result);
});

// THE SHEET'S ACT: the film by its TMDB id, written on the button. The provider search answers the same
// result the « + » screen draws, with the copy in place as the server reads it NOW.
// THE READ IS HANDED BACK: « Remplacer » is held until the confirmation opens or the refusal is said
// (`runVerb`) — the tap showed nothing while the film was read, and a second one opened a second dialog.
registerVerb("replacefilm", (value) =>
  read<SearchResults>(`${ACQUISITION}/search/by-id`, new URLSearchParams({ provider: FILM_PROVIDER, id: value }))
    .then((answer) => {
      const result = answer.results.find((one) => one.kind === "movie");
      // SAID, NEVER SILENT: a film the library no longer holds has nothing to replace.
      if (result === undefined || !replacesHeld(result)) return void toast?.show({ message: i18next.t("refusals.replacement.not_held") });
      // THE SERVER'S WORD ALONE, read now: what this session asked may have been given up since.
      if (result.ownedCopy?.replacing === true) return void toast?.show({ message: i18next.t("refusals.replacement.already_asked") });
      // THE SHEET KNOWS NO QUALITY before this read: a copy nothing is above is said here, and nothing is asked.
      if (!mayReplace(result)) {
        const quality = result.ownedCopy?.quality;
        return void toast?.show({ message: quality == null
          ? i18next.t("refusals.replacement.quality_unknown") : say("nothingAbove", { title: result.title, quality }) });
      }
      askBeforeReplace(result);
    })
    .catch(() => void toast?.show({ message: say("unread") })));
