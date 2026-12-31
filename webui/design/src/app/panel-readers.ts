// What the panel host READS before it draws or says anything: the address the
// surface is at, the history entry stood on, and the cache's own answer.
//
// None of them writes. They were the host's readers and moved out whole, so the
// host keeps the verbs (open, close, produce, redraw) and the state those verbs
// share, and nothing here can change what it reads.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { needsFor } from "../ui/panel/contract";
import { addressOf, isScreenPath, withPanel } from "../lib/addresses";
import { failureWords } from "../lib/refusal";
import { isRequestFailure } from "../lib/query-client";
import { liveCards } from "../lib/arrival-slots";
import { membershipByRefQuery, refOfKey, type MediaRef, type Membership } from "../lib/membership";
import { currentQueueQuery, type AcquisitionQueue } from "../lib/queue";
import { layerRecordOf } from "../lib/navigation-entry";
import { store } from "../lib/store-access";

/** The status of a read the account has no right to. */
const FORBIDDEN = 403;

/* The address an addressed panel travels at — D1 read literally. The query
   says how THIS surface is being looked at, and under a screen the surface IS
   the screen: the panel hangs off the path one is already on, with whatever
   else that address carries kept verbatim.

   Composing it from `state.page` instead is not a cosmetic difference. A
   screen is a ROUTE, mounted by the router, so pushing the page's own path
   stops the route matching and the screen the operator linked to unmounts
   behind the panel — measured on `/media/$provider/$id`. Off a screen, the
   page composes its address as it always did: the page IS the surface
   there. */
export function panelAddress(address: string): string {
  if (isScreenPath(window.location.pathname))
    return (
      window.location.pathname + withPanel(window.location.search, address)
    );
  const { state } = store.read();
  return addressOf(String(state.page ?? ""), state, address);
}

/**
 * Whether the entry stood on already records this very panel.
 *
 * A REDRAW IS AN ADJUSTMENT, NOT AN ARRIVAL: re-producing the panel the entry
 * already records — after an edit, on a Forward, on a Back that reopens it —
 * replaces what is drawn and writes no entry. Decided by READING the entry
 * rather than by a flag raised around the call, so it holds on the deferred
 * open as surely as on the synchronous one, and for every caller that produces
 * again without knowing it is standing on its own entry.
 *
 * Args:
 *     produced: The kind and subject being opened, if it was produced.
 *
 * Returns:
 *     True when the current entry is this panel's own.
 */
export function isOnItsOwnEntry(produced?: { kind: string; subject: string }): boolean {
  if (!produced) return false;
  const record = layerRecordOf(window.history.state, "sheet");
  return record?.kind === produced.kind && record.subject === produced.subject;
}

/**
 * Says what stands of a medium whose follow ended.
 *
 * A FOLLOW ENDS BY ITSELF TOO: a film that arrives closes its own. « Add it again » is said only of a medium the
 * reads answered for, that the library does not hold and nothing asks for.
 *
 * @param queryClient The cache the reads landed in.
 * @param ref The identity the follow's key names.
 * @returns The sentence.
 */
function followEndedWords(queryClient: QueryClient | undefined, ref: MediaRef): string {
  const queue = queryClient?.getQueryData<AcquisitionQueue>(currentQueueQuery().queryKey);
  const asked = queue !== undefined
    && liveCards(queue).some((card) => String((card.ids as Record<string, unknown> | null)?.[ref.provider] ?? "") === ref.providerId);
  if (asked) return i18next.t("navigation.followEndedAsked");
  const membership = queryClient?.getQueryData<Membership>(membershipByRefQuery(ref).queryKey);
  // ONE TMDB NUMBER NAMES A FILM AND A SERIES: a series held under it says nothing of the film followed.
  if (membership === undefined || (membership.inLibrary && ref.provider === "tmdb" && membership.kind === "show"))
    return i18next.t("navigation.followEnded");
  // A SHOW HELD IN PART IS NOT « contained »: the sentence would have it whole while episodes are missing.
  if (membership.inLibrary && membership.incomplete) return i18next.t("navigation.followEndedIncomplete");
  return i18next.t(membership.inLibrary ? "navigation.followEndedHeld" : "navigation.followRemoved");
}

/** The kinds whose subject lives as long as it is under way: a notification tapped late names one that ended. */
const UNDER_WAY: ReadonlySet<string> = new Set(["journey", "acquisition"]);

/**
 * Says why an address whose subject no read serves opens nothing.
 *
 * A FOLLOW'S ADDRESS IS WRITTEN ONLY BY A FOLLOW THAT STOOD (`follow:<provider>:<id>`): the reads answered and none
 * carries it, so it ended since. « Open it from its card » sent the reader to a card that no longer exists. A journey's
 * and an acquisition's likewise: a notification of « À traiter » tapped once its journey ended names one no card shows.
 *
 * @param queryClient The cache a producer reads.
 * @param kind The panel's kind.
 * @param subject What it was asked about.
 * @returns The sentence the toast shows.
 */
export function notReopenedWords(queryClient: QueryClient | undefined, kind: string, subject: string): string {
  if (UNDER_WAY.has(kind)) return i18next.t("navigation.journeyOver");
  const ref = kind === "follow" ? refOfKey(subject) : null;
  return ref === null ? i18next.t("navigation.panelNotReopened") : followEndedWords(queryClient, ref);
}

/**
 * Says why an open panel closes by itself: what it was about is gone from what the server serves.
 *
 * @param queryClient The cache a producer reads.
 * @param kind The panel's kind.
 * @param subject What it was about.
 * @returns The sentence the toast shows.
 */
export function subjectGoneWords(queryClient: QueryClient | undefined, kind: string, subject: string): string {
  const ref = kind === "follow" ? refOfKey(subject) : null;
  return ref === null ? i18next.t("navigation.panelSubjectGone") : followEndedWords(queryClient, ref);
}

/**
 * Says why a panel whose reads answered opens nothing.
 *
 * A READ THAT FAILED is not a subject gone: it is said in the layer's own outage words — the refusal's, where a
 * server answered, else the surfaces' « the server did not answer » — never « open it from its card ».
 *
 * The cache arrives as an ARGUMENT, as it does to the host's install: the thing
 * read here is the thing the boot handed the host.
 *
 * @param queryClient The cache a producer reads.
 * @param kind The panel's kind.
 * @param subject What it was asked about.
 * @returns The sentence the toast shows.
 */
export function notOpenedWords(queryClient: QueryClient, kind: string, subject: string): string {
  const failed = needsFor(kind, subject)
    .map((required) => queryClient.getQueryState(required.queryKey))
    .find((state) => state?.status === "error");
  // A RIGHT THE ACCOUNT LACKS names nothing of what stands there: it is answered as an address of no subject.
  const refused = isRequestFailure(failed?.error) && failed.error.status === FORBIDDEN;
  if (failed === undefined || refused) return notReopenedWords(queryClient, kind, subject);
  return failureWords(failed.error) ?? i18next.t("surfaces.error.body").replace(/\s+/g, " ").trim();
}
