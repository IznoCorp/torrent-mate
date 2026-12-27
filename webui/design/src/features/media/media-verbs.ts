// The medium's own verb — « Re-scraper les métadonnées » (B-383).
//
// IT SAID A SENTENCE AND SENT NOTHING. Two surfaces offer it — the follow
// panel's action list (`follow-actions.ts`) and the media sheet's own action
// row (`media-details.tsx`) — and both answered a canned sentence over an
// unchanged world: the panel's through the dying engine's `data-rescrape`
// branch, the sheet's through a `data-toast` attribute. « Said, not done » is
// NE-DOIT-PAS-1, a sentence that can be right about nothing.
//
// THE OPERATION IS NEW, and D7 is why it may be. The contract declares what the
// interface REQUIRES; the verb exists on a validated surface, so the interface
// requires an operation for it, and `POST /api/v1/media/{provider}/{providerId}/rescrape`
// is that declaration. It is a demand on the backend, recorded as every other
// divergence is.
//
// THE SUBJECT IS ADDRESSED BY IDENTITY, never by title. A sheet is reachable at
// `/media/:provider/:id` (DOIT-11) and twenty identities in this fixture are
// carried by two title keys at once, so an operation keyed by title would ask
// about whichever key happened to be matched first (B-088). The callers hold a
// TITLE, so the crossing happens here, through the same reader
// `history-bridge.ts` already crosses with.
//
// THE ENGINE LOST A BRANCH BY IT (D5). The `data-rescrape` branch of
// `engine/legacy.js@c0a5062ac` was deleted, not duplicated.
import { asMediaKind, heldIdentity, mediaReadPath, providerAddress, type ProviderAddress } from "../../lib/held-identity";
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { refusalCode, refusalKey, refusalWords } from "../../lib/refusal";
import { panel, screens, toast } from "../../lib/shell-doors";
import { popover } from "../../app/popover-host";
import { episodeSaying } from "./popover-episode";
import { takeAct } from "../../lib/act-taken";
import { rescrapeOutcome } from "./rescrape-outcome";

/** What the operation answers, as the contract declares it. */
type MediaRescrape = {
  provider: string;
  providerId: string;
  queued: boolean;
  runUid: string | null;
};

/* THE ASKS IN FLIGHT are held by address in `lib/act-taken.ts`. Module state and not a React ref, for
   `season-grab.ts`'s measured reason: the same medium is reachable from two
   surfaces, and a guard held by one component would not see a press on the
   other. A second press while the first is out is the same intention made
   again, and it is answered with silence rather than with a refusal. */

/**
 * Asks the providers for one medium's metadata again.
 *
 * WHAT IT SAYS COMES FROM WHAT CAME BACK, never from what was hoped for. An ask
 * that something holds back — a run, a pause, a lock — is QUEUED, « en file » and
 * never « occupé » (DOIT-4), and the words name none of them: the answer does not
 * say which. An ask that starts now says so. Offline is neither: `send` answers `HELD` when the mutation waits for a
 * network that is not there, and the interface says it is held.
 *
 * THE SHEET IS RE-READ AFTERWARDS, because that is where the effect is visible:
 * `metadataRefreshedAt` is what the medium's own « Métadonnées rafraîchies » row
 * draws, and an answer nobody invalidates leaves that row saying what it said
 * before the act.
 *
 * Args:
 *     client: The cache both surfaces read.
 *     title: The medium, as the surfaces know it — by title: the words said of it.
 *     carried: The provider identity the tapped act carried beside its verb. The medium is addressed by it; an
 *         act that carried none (the sheet's own button) is addressed by what the cache holds under the title.
 */
async function rescrapeMedia(
  client: QueryClient, title: string, carried: ProviderAddress | null = null, control: Element | null = null,
): Promise<void> {
  const say = (key: string, values?: Record<string, unknown>) =>
    i18next.t(`verbs.media.${key}`, values ?? {});
  // §11's explicit case, honoured rather than worked around: a medium with no
  // provider identity has no sheet and no address, so there is nothing to ask
  // about. It is SAID — a verb that answered silence would be the defect this
  // file exists to end, wearing a different cause.
  const held = carried === null ? heldIdentity(title.normalize("NFC")) : null;
  const identity = carried ?? providerAddress(held?.ids, held?.kind);
  if (identity === null) {
    toast?.show({ message: say("rescrapeUnidentified", { title }) });
    return;
  }
  const address = mediaReadPath(identity, "rescrape");
  // TAKEN AT THE TAP: the button turns busy and the ask is said in progress until its answer is.
  const end = takeAct(address, say("rescrapeTaken", { title }), control);
  if (end === null) return;
  try {
    const answered = await send<MediaRescrape>("POST", address);
    if (answered === HELD) {
      toast?.show({ message: say("rescrapeHeld", { title }) });
      return;
    }
    const outcome = answered as MediaRescrape | undefined;
    toast?.show({
      message: say(outcome?.queued ? "rescrapeQueued" : "rescrapeAsked", { title }),
    });
    // WHAT IT CAME TO IS SAID WHEN ITS RUN ENDS (row 987), never waited for here: the button is given back now.
    if (outcome?.runUid) void sayWhatItCameTo(outcome.runUid, title);
    // THE SHEET, AND THE SHEET ALONE. The seasons read at the same address is a
    // different key and the act moves nothing in it; refetching it would be a
    // second request nobody's surface is waiting for.
    //
    // WHATEVER KIND THE OPEN SCREEN WAS ADDRESSED WITH: the key carries the kind
    // the address named, which may be none (a pasted link), so it is matched by
    // identity and by being the sheet's own — never the seasons' — rather than
    // by the one spelling this verb happens to know.
    await client.refetchQueries({
      predicate: ({ queryKey }) =>
        queryKey[0] === "/api/v1/media" && queryKey[1] === identity.provider
        && queryKey[2] === identity.id && queryKey.length === 4,
    });
    // AND THE OPEN PANEL IS PUT BACK FROM WHAT CAME. A panel producer is a
    // function from the cache to a descriptor, not a component: nothing
    // subscribes to this key while the panel is open, so a refetch that moves
    // the cache tells everyone except the person who acted.
    panel?.redraw();
  } catch (failure) {
    // SAID AS A REFUSAL. Swallowing it leaves the operator looking at a medium
    // whose metadata never moved, with no reason given (NE-DOIT-PAS-5).
    // A REFUSAL THE INTERFACE HAS WORDS FOR is said with them — a sandbox's medium outside its own folders
    // (row 718) — and any other with the verb's own.
    const refused = refusalCode(failure);
    toast?.show({
      message: refused !== undefined && i18next.exists(refusalKey(refused))
        ? refusalWords(failure, "verbs.media.rescrapeRefused")
        : say("rescrapeRefused", { title }),
    });
  } finally {
    end();
  }
}

/**
 * Says what an accepted rescrape came to, once its run has ended: metadata written, the medium left as it
 * was by the rescraper's guard, or a failure. Nothing is said of a run that could not be read.
 *
 * @param runUid The run the ask was answered with.
 * @param title The medium, as the surfaces know it.
 */
async function sayWhatItCameTo(runUid: string, title: string): Promise<void> {
  const came = await rescrapeOutcome(runUid);
  if (came === null) return;
  const key = { refreshed: "rescrapeRefreshed", unchanged: "rescrapeUnchanged", failed: "rescrapeFailed" }[came];
  toast?.show({ message: i18next.t(`verbs.media.${key}`, { title }) });
}

/**
 * Declares the medium's verbs to the tap registry.
 *
 * THE CLIENT IS HANDED IN, exactly as `installJourneyVerbs` takes it: these are
 * called from a tap and not from a component, so there is no hook to read the
 * cache from, and a module-level singleton would be a second way to reach a
 * cache the application already has one door to.
 *
 * Args:
 *     client: The cache the surfaces read.
 */
export function installMediaVerbs(client: QueryClient): void {
  // « Voir la fiche », from any list: the crossing resolves the identity the
  // list holds and closes an open panel inside its own commit.
  // A POSTER MAY CARRY ITS IDENTITY: a resolution candidate is in no read the
  // cache holds under its title, and two candidates may share one title — so
  // its poster names the provider and the identifier, and the sheet is
  // addressed by them (B-578).
  registerVerb("mediasheet", (title, cell) => {
    if (!title) return;
    const provider = cell?.getAttribute("data-provider");
    const identifier = cell?.getAttribute("data-provider-id");
    // THE KIND THE CARD WAS DRAWN WITH rides the poster as it rides the card (row 533).
    const kind = asMediaKind(cell?.getAttribute("data-kind"));
    if (!provider || !identifier) return screens.mediaSheet(title);
    // THE CACHE LENDS THE POSTER of the first frame where it holds that very medium, never another's.
    const held = heldIdentity(title);
    const same = held !== null && String(held.ids[provider] ?? "") === identifier && (kind === null || held.kind === kind);
    screens.mediaSheet(title, { title, poster: same ? held.poster : null, ids: { [provider]: identifier }, kind });
  });
  // A season cell's episode: the feature says it, the frame places it.
  registerVerb("ep", (written, cell) => {
    if (!written) return;
    const saying = episodeSaying(cell);
    if (saying) popover?.open(cell, saying);
  });
  // THE ACT'S OWN IDENTITY FIRST: the follow panel's button names its medium's provider and identifier beside the
  // verb, as a poster does, so two media of one title are never told apart by which the cache answers first.
  registerVerb("rescrape", (title, cell) => {
    const provider = cell?.getAttribute?.("data-provider");
    const identifier = cell?.getAttribute?.("data-provider-id");
    const kind = asMediaKind(cell?.getAttribute?.("data-kind"));
    // HANDED BACK: « Re-scraper » is held until the server answered (`runVerb`).
    return rescrapeMedia(client, title, provider && identifier
      ? { provider, id: identifier, ...(kind === null ? {} : { kind }) }
      : null, cell ?? null);
  });
}
