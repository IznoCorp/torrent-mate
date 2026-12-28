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
import { mayLower, profileWords } from "../../lib/profile-override";
import type { DialogBlock } from "../../ui/dialog/contract";
import { resultAt } from "./result-at";
import { identifying } from "./add-visit";
import { replacesHeld } from "./add-held";
import type { SearchResult, SearchResults } from "./types";

/** The provider a film's replacement is asked by: a film's identity is TMDB's. */
const FILM_PROVIDER = "tmdb";
/** The right the server asks for: the filing replaces the copy the library holds. */
const RIGHT = "library.delete";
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
 * Whether the account is offered the replacement of a result.
 *
 * ABSENT, NEVER GREYED, for an account that may not delete from the library (§ 17), for anything but a
 * film the library holds, in the identify mode (the result is attached to a folder, nothing is replaced),
 * and for a film with no identity to send.
 *
 * @param result A search result.
 * @returns True when « Remplacer » is offered.
 */
export function replacementOffered(result: SearchResult): boolean {
  return !identifying() && replacesHeld(result) && filmId(result) !== undefined && heldRights().holds(RIGHT);
}

/**
 * Whether a replacement of the film is asked and not ended: the server said so, or this session asked it.
 *
 * @param result A search result.
 * @returns True when a second ask would be refused.
 */
export function replacementAsked(result: SearchResult): boolean {
  const id = filmId(result);
  // THE PROFILE CHANGED SINCE THE CONFIRMATION: the server takes a second one, which says what may come now.
  if (result.ownedCopy?.confirmable === true) return false;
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
  // THE FILM'S PROFILE, as the server read it with the copy: CONFIRMED WHOLE, so shown whole. UNREAD IS NOT « NOTHING »:
  // it is said, and nothing is promised of what will be taken.
  const profile = copy?.profile ?? null;
  const changes = profile === null ? "" : profileWords(profile, i18next.t);
  const lowers = compared && profile !== null && mayLower(profile.override, { resolution: copy.quality ?? undefined });
  return [
    {
      type: "facts",
      label: say("inPlace"),
      entries: [
        { label: say("folder"), value: folders.length > 0 ? folders.join(", ") : say("folderUnread") },
        { label: say("quality"), value: copy?.quality ?? say("qualityUnread") },
        ...(changes === "" ? [] : [{ label: say("profile"), value: changes }]),
      ],
    },
    { type: "paragraph", runs: [{ text: say("searched") }, { text: say("staysUntilFiled"), strong: true }] },
    // WHAT MAY TAKE ITS PLACE. The server compares every release with the copy in place, by the ranking, and
    // takes none that is not scored above it. A copy whose quality it could not read is compared with nothing:
    // said here, so the person confirms knowing the new version may be lower (no silent replacement).
    // WHAT THIS FILM PUTS FIRST MAY TAKE A LOWER VERSION: said in its place, « seulement mieux » would be untrue.
    ...(compared ? [] : [{ type: "warning" as const, strong: say("uncompared.heading"), text: say("uncompared.text") }]),
    ...(profile === null ? [{ type: "warning" as const, strong: say("profileUnread.heading"), text: say("profileUnread.text") }]
      : lowers ? [{ type: "warning" as const, strong: say("mayLower.heading"), text: say("mayLower.text", { held: copy?.quality }) }]
        : compared ? [{ type: "paragraph" as const, runs: [{ text: say("onlyBetter") }] }] : []),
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
 * @param result The held film.
 */
async function askReplacement(result: SearchResult): Promise<void> {
  const id = filmId(result);
  if (id === undefined) return;
  try {
    const answer = await send("POST", `${ACQUISITION}/replacements`, {
      title: result.title,
      kind: "movie",
      ...(result.year == null ? {} : { year: result.year }),
      provider: FILM_PROVIDER,
      providerId: id,
      // WHAT THE CONFIRMATION SHOWED: the server takes nothing this profile would not, whatever it becomes.
      ...(result.ownedCopy?.profile == null ? {} : { confirmed: result.ownedCopy.profile }),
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
  dialog?.open({
    heading: say("heading", { title: result.title }),
    body: confirmationBody(result),
    actions: [
      {
        text: say("replace"),
        tone: "danger",
        run: () => {
          dialog?.close();
          return askReplacement(result);
        },
      },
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
      if (replacementAsked(result)) return void toast?.show({ message: i18next.t("refusals.replacement.already_asked") });
      askBeforeReplace(result);
    })
    .catch(() => void toast?.show({ message: say("unread") })));
