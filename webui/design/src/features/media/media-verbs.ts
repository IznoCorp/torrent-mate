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
import { asMediaKind, heldIdentity, mediaReadPath, providerAddress } from "../../lib/held-identity";
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, read, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { panel, screens, toast } from "../../lib/shell-doors";
import { popover } from "../../app/popover-host";
import { episodeSaying } from "./popover-episode";

/** What the operation answers, as the contract declares it. */
type MediaRescrape = {
  provider: string;
  providerId: string;
  queued: boolean;
  runUid: string | null;
};

/* THE ASKS IN FLIGHT, by address. Module state and not a React ref, for
   `season-grab.ts`'s measured reason: the same medium is reachable from two
   surfaces, and a guard held by one component would not see a press on the
   other. A second press while the first is out is the same intention made
   again, and it is answered with silence rather than with a refusal. */
const inFlight = new Set<string>();

/** The state the pipeline is in when nothing runs: an ask is then taken at once. */
const IDLE = "idle";

/**
 * Whether a pipeline works at this moment, read BEFORE the ask.
 *
 * THE SERVER'S `queued` CANNOT SAY IT. A fresh ask is always « queued » for the
 * instant before the supervisor admits it, idle machine or not, so the sentence
 * « en file — pipeline en cours » was drawn over a re-scrape that started at
 * once and ended two seconds later. Read AFTER the ask, the state is the ask's
 * own (its request is queued, then running), so only the state before it is the
 * machine's.
 *
 * Returns:
 *     `true` when something runs, `false` when the pipeline is idle, `null` when
 *     the state cannot be read — which asserts nothing and keeps the answer's word.
 */
async function pipelineWorks(): Promise<boolean | null> {
  try {
    const status = await read<{ state?: string }>("/api/v1/pipeline/status");
    return typeof status.state === "string" ? status.state !== IDLE : null;
  } catch {
    return null;
  }
}

/**
 * Asks the providers for one medium's metadata again.
 *
 * WHAT IT SAYS COMES FROM WHAT CAME BACK, never from what was hoped for. An ask
 * that arrives while a pipeline works is QUEUED — DOIT-4's own words, « en
 * file — pipeline en cours », never « occupé » — and an ask that starts now says
 * so. Offline is neither: `send` answers `HELD` when the mutation waits for a
 * network that is not there, and the interface says it is held.
 *
 * THE SHEET IS RE-READ AFTERWARDS, because that is where the effect is visible:
 * `metadataRefreshedAt` is what the medium's own « Métadonnées rafraîchies » row
 * draws, and an answer nobody invalidates leaves that row saying what it said
 * before the act.
 *
 * Args:
 *     client: The cache both surfaces read.
 *     title: The medium, as the surfaces know it — by title.
 */
async function rescrapeMedia(client: QueryClient, title: string): Promise<void> {
  const say = (key: string, values?: Record<string, unknown>) =>
    i18next.t(`verbs.media.${key}`, values ?? {});
  // §11's explicit case, honoured rather than worked around: a medium with no
  // provider identity has no sheet and no address, so there is nothing to ask
  // about. It is SAID — a verb that answered silence would be the defect this
  // file exists to end, wearing a different cause.
  const held = heldIdentity(title.normalize("NFC"));
  const identity = providerAddress(held?.ids, held?.kind);
  if (identity === null) {
    toast?.show({ message: say("rescrapeUnidentified", { title }) });
    return;
  }
  const address = mediaReadPath(identity, "rescrape");
  if (inFlight.has(address)) return;
  inFlight.add(address);
  try {
    const working = await pipelineWorks();
    const answered = await send<MediaRescrape>("POST", address);
    if (answered === HELD) {
      toast?.show({ message: say("rescrapeHeld", { title }) });
      return;
    }
    const outcome = answered as MediaRescrape | undefined;
    // « EN FILE » ONLY BEHIND A PIPELINE THAT REALLY RUNS: DOIT-4's sentence is
    // about waiting on the machine. An idle machine takes the ask at once.
    const waiting = outcome?.queued === true && working !== false;
    toast?.show({
      message: say(waiting ? "rescrapeQueued" : "rescrapeAsked", { title }),
    });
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
  } catch {
    // SAID AS A REFUSAL. Swallowing it leaves the operator looking at a medium
    // whose metadata never moved, with no reason given (NE-DOIT-PAS-5).
    toast?.show({ message: say("rescrapeRefused", { title }) });
  } finally {
    inFlight.delete(address);
  }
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
    screens.mediaSheet(title, provider && identifier
      ? { title, poster: null, ids: { [provider]: identifier }, kind }
      : undefined);
  });
  // A season cell's episode: the feature says it, the frame places it.
  registerVerb("ep", (written, cell) => {
    if (!written) return;
    const saying = episodeSaying(cell);
    if (saying) popover?.open(cell, saying);
  });
  registerVerb("rescrape", (title) => {
    void rescrapeMedia(client, title);
  });
}
