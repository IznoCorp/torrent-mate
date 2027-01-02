// The staging queue, and what may be done to it.
//
// IT IS IN `lib/` BECAUSE TWO SURFACES CHANGE IT FOR THEIR OWN REASONS. Arrivées
// draws what is stuck, moving and settled; Acquisition draws what is takeable,
// blocked, in flight and done. The engine's own `leaveQueue` spanned all of
// them, and four modules read the lists — those two pages, the resolution
// screen, and the shell's own screen opener. L04's rule decides it: « one
// surface makes it change → `features/<that surface>/`; two surfaces for their
// own reasons → either it knows no domain, or it is two files. » It is neither:
// it is ONE resource that two surfaces read.
//
// INVARIANT 7 IS WHAT SETTLES WHERE IT GOES, and it is absolute: two features
// never import each other. Leaving it under `features/acquisition/` made
// Arrivées import it, which the boundaries guard refused — the same breach L07
// made three times, each because a surface needed a piece of another.
//
// AND INVARIANT 10 ALLOWS IT, in its own words: the count of domain words per
// directory is « refused upward, never an interdiction, so a shared component
// that genuinely needs a domain word is one reviewed line, not a wall ». This
// is that line. What it must not become is a place where anything shared ends
// up; it holds one resource, and it holds it because both its readers are pages.
//
// EVERY MUTATION ANSWERS THE FINGER BEFORE THE NETWORK DOES. That is the
// largest single lever on how native this feels, and it is not a library: a
// surface that waits for a round trip to acknowledge a tap feels like a web
// page, and no amount of animation later repairs it. Each one writes the cache
// first, remembers what it wrote over, and puts it back if the layer refuses.
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { createHeldActions } from "./held-actions";
import { followSegment } from "./follow-key";
import i18next from "i18next";
import { HELD, isRequestFailure, keepWrite, read, send, sharedQueryClient } from "./query-client";
import { failureWords, refusalWords } from "./refusal";
import { AlreadyDone, alreadyDoneWords } from "./already-done";
import { sayWriteHeld } from "./say-write-failure";
import { toast } from "./shell-doors";
import type { QueueCard } from "./engine-queue";
import type { Schemas } from "./contract-schemas";
import { store } from "./store-access";
import { IDENTITY_ADDRESS, partlyCorrected, waitsItsTurn } from "./library-identity";
import { aimOf, decisionHeldWaits, NotAssociable, subjectName, type Aim, type Delivered, type Identity, type Subject } from "./decision-resolution";
import { isSetAside, setAsideInQueue } from "./set-aside";
import { onEachList } from "./card-lists";
import { acquisitionKey } from "./arrival-slots";
import { ACCOUNT_KEY, DECISIONS_KEY } from "./query-keys";
import { mayRead, rightsOf, type Right } from "./rights";

/** The staging queue, as Arrivées and the deck both read it. */
export type Staging = {
  stuck: QueueCard[];
  moving: QueueCard[];
  settled: QueueCard[];
};

/** What is waiting to be acquired, and what already went — as the contract shapes it. */
export type AcquisitionQueue = Schemas["AcquisitionQueue"];

// The cache, kept once the boot has made it, so the two answers below can be
// given OUTSIDE React. Both are asked from places React does not reach: the
// engine's document-level delegation, and the shell's own screen opener.
let heldClient: QueryClient | null = null;

/**
 * The folder a resolution screen opens on when nobody named one.
 *
 * THE SHELL'S OWN DEFAULT, and it used to read the engine's fixture. Two call
 * sites open the resolution with no argument — the deck's own state and the
 * « Résoudre → » act — and the engine answered with the first stuck folder.
 * That is one derivation of one question (§13), so it is answered here, where
 * the queue is.
 *
 * @returns The folder, or null when nothing is stuck.
 */
export function firstStuckFolder(): string | null {
  const scenario =
    String(store?.read().state.scen ?? "") === "loaded" ? "loaded" : "";
  const staging = heldClient?.getQueryData<Staging>(stagingKey(scenario));
  const first = staging?.stuck[0]?.title;
  return typeof first === "string" ? first : null;
}

/**
 * The queue's lists, answered synchronously from the cache.
 *
 * WHAT STILL ASKS. The engine draws its own nav badges and two « next
 * folder » walks from click handlers that cannot await. They are
 * the same question the surfaces ask, so they read the same cache rather than a
 * copy — §13's « une seule dérivation par question », which a second world was
 * the standing way to break. It goes with the drawing at L13.
 *
 * @returns Every list, empty before the queries have answered.
 */
export function queueNow() {
  const scenario =
    String(store?.read().state.scen ?? "") === "loaded" ? "loaded" : "";
  const staging = heldClient?.getQueryData<Staging>(stagingKey(scenario));
  const queue = heldClient?.getQueryData<AcquisitionQueue>(queueKey(scenario));
  return {
    stuck: staging?.stuck ?? [],
    moving: staging?.moving ?? [],
    settled: staging?.settled ?? [],
    takeable: queue?.takeable ?? [],
    blocked: queue?.blocked ?? [],
    inFlight: queue?.inFlight ?? [],
    arrivals: queue?.arrivals ?? [],
  };
}

/** Which card of an acquisition, where two tunnels of it stand (a closed one, a fresh one). */
type Which = (card: QueueCard) => boolean;

/**
 * The card an act is about: a staged folder's by the id its act carries, a filed medium's by its journey —
 * never the title two cards share.
 *
 * @param subject The staged medium's id, a filed one's decision, null where the act names none.
 * @returns The predicate; it matches no card for a null subject.
 */
const ofSubject = (subject: Subject): Which => (card) =>
  subject === null ? false
    : typeof subject === "string" ? card.mediaId === subject
    : "journeyId" in subject && subject.journeyId !== null && card.mediaId == null && card.journeyId === subject.journeyId;

/**
 * The card of one wanted row: the id its act carries, never the title two cards share.
 *
 * @param acquisitionId The acquisition's id, null for a direct add.
 * @returns The predicate; it matches no card for a null id.
 */
const ofAcquisition = (acquisitionId: string | null): Which => (card) =>
  acquisitionId !== null && card.acquisitionId === acquisitionId;

/**
 * Every card the queue and the staging answers hold, in one world.
 *
 * @param queue The queue's answer, if held.
 * @param staging The staging's answer, if held.
 * @returns The cards, the queue's first.
 */
export function everyCard(
  queue: AcquisitionQueue | undefined,
  staging?: Staging,
): QueueCard[] {
  return [
    ...(queue
      ? [
          ...queue.arrivals,
          ...queue.inFlight,
          ...queue.blocked,
          ...queue.takeable,
        ]
      : []),
    ...(staging
      ? [...staging.stuck, ...staging.moving, ...staging.settled]
      : []),
  ];
}

/**
 * Every card a journey may be read from: those above, then the closed ones somebody marked seen.
 *
 * SEEN IS GONE FROM THE LISTS, NOT FROM THE RECORD: « Marquer comme vu » settles a closure for everybody, and its
 * journey is still read from its show, its film or its history.
 *
 * @param queue The queue's answer, if held.
 * @param staging The staging's answer, if held.
 * @returns The cards, the settled ones last.
 */
export function readableCards(queue: AcquisitionQueue | undefined, staging?: Staging): QueueCard[] {
  return [...everyCard(queue, staging), ...(queue?.closed ?? [])];
}

/** The world the store's `scen` names — the key the queue and the staging are cached under carry it. */
export function currentWorld(): string {
  return String(store?.read().state.scen ?? "") === "loaded" ? "loaded" : "";
}

/**
 * The acquisition queue of the world in force, as a query definition.
 *
 * @returns The query.
 */
export function currentQueueQuery(): { queryKey: unknown[]; queryFn: () => Promise<AcquisitionQueue> } {
  const scenario = currentWorld();
  return {
    queryKey: queueKey(scenario),
    queryFn: async () => read<AcquisitionQueue>("/api/v1/acquisition/to-handle",
      new URLSearchParams(scenario ? { scenario } : {})),
  };
}

/** What the staging read asks of the account, any one: the perimeter's own words for it. */
const STAGING_RIGHTS: readonly Right[] = ["acquisition.request", "acquisition.see.others"];

/**
 * The staging of the world in force, as a query definition.
 *
 * @returns The query.
 */
export function currentStagingQuery(): {
  queryKey: unknown[]; queryFn: () => Promise<Staging>; right: readonly Right[];
} {
  const scenario = currentWorld();
  return { queryKey: stagingKey(scenario), queryFn: stagingRead(scenario), right: STAGING_RIGHTS };
}

/**
 * The card an addressed id names, among what the cache holds of the queue and the staging.
 *
 * BY THE ID, NEVER BY THE TITLE (served-state P2): a panel is addressed by the id its card serves —
 * the tunnel's, the wanted row's, the staged folder's — and two cards share a title.
 *
 * @param held What the cache holds, by key.
 * @param which The id the address carries, as a predicate on a card.
 * @returns The card, or undefined when no held answer serves one.
 */
export function heldCardWhere(
  held: <Result>(key: readonly unknown[]) => Result | undefined,
  which: (card: QueueCard) => boolean,
): QueueCard | undefined {
  const queue = held<AcquisitionQueue>(currentQueueQuery().queryKey);
  const staging = held<Staging>(currentStagingQuery().queryKey);
  return liveFirst(readableCards(queue, staging), which);
}

/**
 * The card an id names among the cards given: the LIVE one first, a closed one only alone.
 *
 * ONE RULE FOR EVERY ID (the auditor's round 2 on torrent-mate#1416, answer a): the server serves a closed
 * tunnel's card, until it is seen, beside the fresh card its acquisition came back with — one acquisition id on
 * two cards (`read_model.py` `queue`, arrivals then buckets). Section order would name the closed one first.
 *
 * @param cards The cards served.
 * @param which The id, as a predicate on a card.
 * @returns The card, or undefined where none serves the id.
 */
export function liveFirst<Card extends QueueCard>(cards: readonly Card[], which: (card: Card) => boolean): Card | undefined {
  return cards.find((card) => which(card) && card.closure == null) ?? cards.find(which);
}

/**
 * One read as the server answers it now: the held answer, asked again first where an event made it stale. A server
 * that does not answer leaves the held one.
 *
 * @param client The cache.
 * @param query The read, as a query definition.
 * @returns Its answer.
 */
async function answeredNow<Result>(
  client: QueryClient, query: { queryKey: readonly unknown[]; queryFn: () => Promise<Result> },
): Promise<Result> {
  try {
    return await client.fetchQuery({ ...query, staleTime: Infinity });
  } catch (failure) {
    const held = client.getQueryData<Result>(query.queryKey);
    if (held === undefined) throw failure;
    return held;
  }
}

/**
 * The card an addressed id names, the queue and the staging read when the cache holds none yet — a
 * panel opened cold — or holds one an event made stale: a journey read again off its card as it was before the event
 * said the step before.
 *
 * @param which The id the address carries, as a predicate on a card.
 * @returns The card, or undefined when no answer serves one.
 */
export async function servedCardWhere(which: (card: QueueCard) => boolean): Promise<QueueCard | undefined> {
  // THE BOOT'S CACHE, before the queue's actions are installed: a panel reopened cold by its address asks
  // this before the shell installs them, and an answer of « no card » then left its panel unopened.
  const client = heldClient ?? sharedQueryClient ?? null;
  if (client === null) return undefined;
  const queue = await answeredNow(client, currentQueueQuery());
  const queued = liveFirst(everyCard(queue), which);
  if (queued !== undefined && queued.closure == null) return queued;
  // A FOLDER IN STAGING IS SERVED BY THE STAGING READ: its journey is opened from a decision or a
  // folder as much as from the queue, so a cold open reads that answer too.
  // AN ACCOUNT KNOWN NOT TO READ THE STAGING asks nothing of it: its card is the queue's or none.
  const account = client.getQueryData<Schemas["Account"]>(ACCOUNT_KEY);
  const asked = currentStagingQuery();
  if (account !== undefined && !mayRead(asked, () => rightsOf(account))) return queued;
  const staging = await answeredNow(client, asked);
  return liveFirst(readableCards(queue, staging), which);
}

/**
 * One read, answered from the cache the boot made, outside React.
 *
 * @param query The read, as a query definition.
 * @returns Its answer, or undefined before the cache is installed.
 */
export async function heldRead<Result>(query: {
  queryKey: readonly unknown[];
  queryFn: () => Promise<Result>;
}): Promise<Result | undefined> {
  // THE BOOT'S CACHE TOO, before the queue's actions are installed (`servedCardWhere`).
  const client = heldClient ?? sharedQueryClient ?? null;
  return client === null ? undefined : client.ensureQueryData(query);
}

/**
 * The card a journey's key names, read when the cache holds none yet.
 *
 * READ OFF THE CARD, NEVER COMPOSED: the key is the tunnel's, opaque (K4b-G1). An act carries it from
 * the card it was drawn on, and this finds that card again for what the act says of it — its title, the
 * date it stopped.
 *
 * @param journeyId The journey's key.
 * @returns Its card, or undefined when no answer serves one.
 */
export async function servedCardOfJourney(journeyId: string): Promise<QueueCard | undefined> {
  // ONE READ OF THE SERVED CARDS, `servedCardWhere`'s: the queue, then the staging, under the world in force.
  return servedCardWhere((card) => card.journeyId === journeyId);
}

/**
 * The address of one journey's operation, by the key its card served (K4b-G1).
 *
 * @param journeyId The journey's key.
 * @param verb The operation's segment after the journey, if any (« requeue », « closure/seen »).
 * @returns The address.
 */
export function journeyAddress(journeyId: string, verb?: string): string {
  const base = `/api/v1/acquisition/journeys/${encodeURIComponent(journeyId)}`;
  return verb === undefined ? base : `${base}/${verb}`;
}

/**
 * The name of the attribute a card's act carries its card's staged medium in, beside the verb's own
 * (row 106) — `data-staged-medium` on a foot, `staged-medium` in a panel action's target.
 */
export const STAGED_MEDIUM = "staged-medium";

/**
 * What a card's act carries of its staged medium: the card's own `mediaId`, an empty value where it
 * serves none.
 *
 * THE TAPPED CARD'S, NEVER RE-FOUND: two cards share a title — two episodes of one show, a closed
 * tunnel beside a fresh one — and a title looked up again lands on the first, whose folder the verb
 * would then move or destroy.
 *
 * @param mediaId The card's `mediaId`.
 * @returns The attribute's value.
 */
export function carriedMedium(mediaId: string | null | undefined): string {
  return mediaId ?? "";
}

/**
 * The staged medium a tapped element carries, read off the card it was drawn from (row 106).
 *
 * @param element The element tapped.
 * @returns The card's `mediaId`; null where the card serves none; undefined where the element was
 *   not drawn from a card and carries no word of it.
 */
export function stagedMediumOf(element: HTMLElement | undefined): string | null | undefined {
  const carried = element?.dataset.stagedMedium;
  return carried === undefined ? undefined : carried === "" ? null : carried;
}

/**
 * The staged medium a subject names when no card carried it — a door opened from no card (a
 * decision's folder, row 126; a cold address).
 *
 * ONLY WHEN IT NAMES ONE: every held card answering to the subject must serve the same id. Two
 * cards of that title naming two folders, or one naming none, answer null — a refusal the verb says
 * — never the first card's folder.
 *
 * @param queryClient The cache.
 * @param scenario Which world.
 * @param subject The acquisition's key.
 * @returns The one `mediaId` its cards serve, or null.
 */
export function heldMediaIdOf(
  queryClient: QueryClient,
  scenario: string,
  subject: string,
): string | null {
  const served = new Set(heldCardsOf(queryClient, scenario, subject).map((card) => card.mediaId ?? null));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * Every held card an acquisition's key answers to. A TITLE NAMES NONE: two media may share it.
 *
 * @param queryClient The cache.
 * @param scenario Which world.
 * @param subject The acquisition's key.
 * @returns The cards, none when no held card answers to it.
 */
function heldCardsOf(queryClient: QueryClient, scenario: string, subject: string): QueueCard[] {
  const queue = queryClient.getQueryData<AcquisitionQueue>(queueKey(scenario));
  const staging = queryClient.getQueryData<Staging>(stagingKey(scenario));
  return everyCard(queue, staging).filter((card) => acquisitionKey(card) === subject);
}

/**
 * The address of one staged medium's operation, by the id its card served (row 106).
 *
 * @param mediaId The staged medium's id.
 * @param verb The operation's segment after the medium, if any (« continue », « discard », « copies »).
 * @returns The address.
 */
export function stagedMediaAddress(mediaId: string, verb?: string): string {
  const base = `/api/v1/staging/media/${encodeURIComponent(mediaId)}`;
  return verb === undefined ? base : `${base}/${verb}`;
}

/** The key the staging read is cached under, scenario included. */
export const stagingKey = (scenario: string) => [
  "/api/v1/staging/media",
  scenario,
];

/** The key the acquisition queue is cached under, scenario included. */
export const queueKey = (scenario: string) => [
  "/api/v1/acquisition/to-handle",
  scenario,
];

/**
 * What is sitting in staging: stuck, moving, settled.
 *
 * @param scenario Which world, as the store's `scen` names it.
 * @returns The query, its cards already in the engine's names.
 */
export function useStaging(scenario: string) {
  return useQuery({ queryKey: stagingKey(scenario), queryFn: stagingRead(scenario) });
}

/**
 * The staging read, as `useStaging` and a cold journey both ask it.
 *
 * @param scenario Which world, as the store's `scen` names it.
 * @returns The query function, its answer in the three lists.
 */
function stagingRead(scenario: string): () => Promise<Staging> {
  return async () => {
    const parameters = new URLSearchParams(scenario ? { scenario } : {});
    const answer = await read<Record<string, QueueCard[]>>("/api/v1/staging/media", parameters);
    return { stuck: answer.stuck, moving: answer.moving, settled: answer.settled } satisfies Staging;
  };
}

/**
 * What is waiting to be acquired, and what already went.
 *
 * @param scenario Which world, as the store's `scen` names it.
 * @returns The query, its cards already in the engine's names.
 */
export function useAcquisitionQueue(scenario: string) {
  return useQuery({
    queryKey: queueKey(scenario),
    queryFn: async () => {
      const parameters = new URLSearchParams(scenario ? { scenario } : {});
      return read<AcquisitionQueue>(
        "/api/v1/acquisition/to-handle",
        parameters,
      );
    },
  });
}

/**
 * Removes one card from wherever it is queued, in the cache, at once.
 *
 * THE OPTIMISTIC HALF, written once because all three actions do the same thing
 * to the same two caches: a folder answered leaves the queue it was waiting in.
 * What each of them does NEXT differs, and that is their own callers' part.
 *
 * @param queryClient The cache.
 * @param scenario Which world the action happened in.
 * @param card Which card: `ofSubject` for a staged folder's, `ofAcquisition` for a wanted row's — never its
 *   title, which two cards share.
 * @returns What was in both caches before, so a refusal can put it back.
 */
function takeOutOfQueue(
  queryClient: QueryClient,
  scenario: string,
  card: Which,
): { staging?: Staging; queue?: AcquisitionQueue } {
  const staging = queryClient.getQueryData<Staging>(stagingKey(scenario));
  const queue = queryClient.getQueryData<AcquisitionQueue>(queueKey(scenario));
  const without = (cards: QueueCard[]) => cards.filter((one) => !card(one));
  if (staging) {
    queryClient.setQueryData<Staging>(stagingKey(scenario), onEachList(staging, without));
  }
  if (queue) {
    queryClient.setQueryData<AcquisitionQueue>(queueKey(scenario), onEachList(queue, without));
  }
  return { staging, queue };
}

/**
 * Puts back what an optimistic write moved, when the layer refuses.
 *
 * @param queryClient The cache.
 * @param scenario Which world.
 * @param held What was there before.
 */
function putBack(
  queryClient: QueryClient,
  scenario: string,
  held: { staging?: Staging; queue?: AcquisitionQueue },
): void {
  if (held.staging)
    queryClient.setQueryData(stagingKey(scenario), held.staging);
  if (held.queue) queryClient.setQueryData(queueKey(scenario), held.queue);
}

/**
 * Puts ONE card back where an optimistic write took it from.
 *
 * NOT THE SNAPSHOT, unlike `putBack`: an undo comes seconds after the act, and
 * restoring both lists as they were then would also restore a second card taken
 * out in between, whose own send is still waiting.
 *
 * @param queryClient The cache.
 * @param scenario Which world the act happened in.
 * @param held What both caches held before the act.
 * @param which Which card, as `takeOutOfQueue` was asked.
 */
function putOneBack(
  queryClient: QueryClient,
  scenario: string,
  held: ReturnType<typeof takeOutOfQueue>,
  which: Which,
): void {
  const restored = (now: QueueCard[], before: QueueCard[] | undefined) => {
    const index = before?.findIndex(which) ?? -1;
    const card = before?.[index];
    if (card === undefined || now.some(which))
      return now;
    return [...now.slice(0, index), card, ...now.slice(index)];
  };
  const staging = queryClient.getQueryData<Staging>(stagingKey(scenario));
  const queue = queryClient.getQueryData<NonNullable<typeof held.queue>>(
    queueKey(scenario),
  );
  if (staging) {
    queryClient.setQueryData<Staging>(stagingKey(scenario),
      onEachList<QueueCard, Staging>(staging, (cards, name) => restored(cards, held.staging?.[name])));
  }
  if (queue) {
    queryClient.setQueryData<NonNullable<typeof held.queue>>(
      queueKey(scenario),
      onEachList<QueueCard, typeof queue>(queue, (cards, name) => restored(cards, held.queue?.[name] as QueueCard[] | undefined)),
    );
  }
}

// THE UNDO WINDOW OF A PICK. The message offering « Annuler » lives six seconds
// (`app/toast-host.ts`); the send waits one more, which covers the message moving
// between edges, so an undo on its last frame still finds the act unsent.
const UNDO_WINDOW_MILLISECONDS = 7000;

/**
 * What a take names: the follow it grabs for and the card it takes out of the queue, each by the id its
 * act carried. The follow's key is empty where the act carried none, which refuses it; an acquisition id
 * is null for a direct add, which takes no card out.
 */
export type TakeTarget = { followKey: string; acquisitionId: string | null };

export type { Identity, Subject };

/** What a resolve act came to: identified, identified with its scrape waiting its turn, only continued (no decision waited), kept, or refused — with its reason when one was given. */
export type ResolveOutcome = "identified" | "queued" | "unread" | "continued" | "held" | "refused" | { refused: string };

/** What « Laisser tel quel » came to: the server set the folder aside, the outbox keeps the act, or it was refused. */
export type LeaveOutcome = "left" | "held" | "refused";

/** What a take came to: the server took it, the outbox keeps it, or it was refused. */
export type TakeOutcome = "taken" | "held" | "refused";

// THE TWO ADDRESSES THIS MODULE'S OPTIMISTIC WRITE SPANS.
//
// `takeOutOfQueue` removes the card from EVERY list that holds it
// and `putBack` restores both, so every path here — online or replayed —
// invalidates the pair. The list is declared HERE, where the two keys are built
// and where the two-key write is made, and not in the frame: these are domain
// addresses, and invariant 10 refuses those in `app/`. The frame reads the list
// without knowing what is in it.
//
// A PAIR IS SYMMETRIC. Its reader matches on EITHER end — reading only the
// first left a replayed take never reaching staging, which is this constant's
// own defect in the other direction. A take is a FOLLOW's grab, so a replayed
// `/api/v1/acquisition/followed/…/grab` moves the two lists the take wrote to.
export const ADDRESSES_THAT_MOVE_TOGETHER: readonly (readonly string[])[] = [
  [
    "/api/v1/staging/media",
    "/api/v1/acquisition/to-handle",
    "/api/v1/acquisition/followed",
  ],
];

// THE WRITES WHOSE ONLINE VERB REFRESHES LISTS THAT ARE NOT UNDER THEIR OWN
// ADDRESS, and that a replay from the outbox must refresh the same way.
//
// WHY NOT A PAIR. `ADDRESSES_THAT_MOVE_TOGETHER` is symmetric — a write to
// either end moves the other. These are ONE-WAY: a reassign moves the queue and
// the follows, and a write to the queue moves no reassign. A pair would also
// make a write to `to-handle` refresh the decisions, which nothing asks for.
// The address is matched whole (a pattern), because the writes that matter end in
// a verb after a variable segment — `…/journeys/<title>/plex-match` — which a
// prefix cannot tell from the journey's other writes.
//
// DECLARED HERE, beside the lists and the verbs that name them, for the reason
// the pairing is: these are domain addresses, and invariant 10 refuses them in
// `app/`. The frame reads the table without knowing what is in it.
export const REPLAY_REFRESHES: readonly {
  readonly write: RegExp;
  readonly lists: readonly string[];
}[] = [
  {
    write: /^\/api\/v1\/acquisition\/requesters\/reassign$/,
    lists: ["/api/v1/acquisition/to-handle", "/api/v1/acquisition/followed"],
  },
  {
    write:
      /^\/api\/v1\/acquisition\/journeys\/[^/]+\/(plex-match|closure\/seen)$/,
    lists: ["/api/v1/acquisition/to-handle"],
  },
  // An abandoned journey leaves the queue and the staging area.
  {
    write: /^\/api\/v1\/acquisition\/journeys\/[^/]+\/abandon$/,
    lists: ["/api/v1/acquisition/to-handle", "/api/v1/staging/media"],
  },
  // A held season grab: its path says `follows`, not `followed`, so neither the
  // prefix compare nor the pair reaches the lists its online verb refreshes.
  {
    write: /^\/api\/v1\/acquisition\/follows\/[^/]+\/seasons\/\d+\/grab$/,
    lists: ["/api/v1/acquisition/followed", "/api/v1/acquisition/to-handle"],
  },
  // A decision resolved or dismissed: the folder leaves the queue and its tunnel moves.
  {
    write: /^\/api\/v1\/decisions\/[^/]+\/(resolve|dismiss)$/,
    lists: [
      "/api/v1/decisions/",
      "/api/v1/staging/media",
      "/api/v1/acquisition/to-handle",
    ],
  },
  // A decision correction: reopened, or a settled folder put back in the queue.
  {
    write:
      /^\/api\/v1\/(decisions\/[^/]+\/reopen|staging\/media\/[^/]+\/enqueue)$/,
    lists: ["/api/v1/decisions/"],
  },
];

/**
 * What a resolve act came to, off its send.
 *
 * @param sending The send.
 * @returns The outcome; a refusal carries its reason's words where the server gave one.
 */
function resolveOutcome(sending: Promise<Delivered>): Promise<ResolveOutcome> {
  return sending.then(
    (applied): ResolveOutcome =>
      typeof applied === "object" ? { refused: applied.partly } : applied === "resolved" ? "identified" : applied,
    (refusal): ResolveOutcome => {
      const reason = refusal instanceof NotAssociable || refusal instanceof AlreadyDone ? refusal.message : isRequestFailure(refusal) ? failureWords(refusal) : undefined;
      return reason === undefined ? "refused" : { refused: reason };
    },
  );
}

/**
 * Says why an act was refused, in the refusal's own words: a card coming back with no reason says nothing.
 *
 * @param refusal What the send threw.
 */
function sayRefused(refusal: unknown): void {
  toast?.show({
    message: refusal instanceof AlreadyDone
      ? refusal.message
      : isRequestFailure(refusal)
        ? refusalWords(refusal, "verbs.acquisition.refused")
        : i18next.t("verbs.acquisition.failed"),
  });
}

/**
 * Installs the queue's four actions, for the dying engine to call.
 *
 * WHY A SEAM RATHER THAN A HOOK. The engine's document-level delegation is what
 * a tap on a card reaches — that delegation is cross-cutting and belongs to L13
 * — so the verbs have to be reachable from outside React. It is the same
 * arrangement `window.__panel` and `window.__screens` already use, and it goes
 * the same way.
 *
 * THE ENGINE KEEPS ITS TOAST AND LOSES ITS WORLD. What each action DID — move a
 * card from one list to another — is the layer's now, and the cache is what the
 * surfaces read. Leaving the engine's own mutation in place beside this one
 * would be two truths about one queue.
 *
 * @param queryClient The cache the surfaces read.
 */
export function installQueueActions(queryClient: QueryClient): void {
  heldClient = queryClient;

  const scenarioNow = () =>
    String((store?.read().state.scen ?? "") === "loaded" ? "loaded" : "");

  // THE SEND, apart from the optimistic write: a resolve sends at once, a pick
  // when its window closes, and a refusal puts back what each took, its own way.
  const deliver = async (
    scenario: string,
    restore: () => void,
    leave: () => Promise<{ aim: Aim; answer: unknown }>,
  ): Promise<Delivered> => {
    let sent: { aim: Aim; answer: unknown };
    try {
      sent = await leave();
    } catch (refusal) {
      restore();
      void queryClient.invalidateQueries({ queryKey: stagingKey(scenario) });
      void queryClient.invalidateQueries({ queryKey: queueKey(scenario) });
      // DONE BY SOMEONE ELSE: its question went with the folder.
      if (refusal instanceof AlreadyDone) void queryClient.invalidateQueries({ queryKey: DECISIONS_KEY });
      throw refusal;
    }
    const { aim, answer } = sent;
    // NOT ON THE HELD PATH. `send` answers `HELD` when the network would not
    // take the mutation: the optimistic write is the truth the operator is
    // looking at, and refreshing over it replaces it with server state that
    // does not contain the mutation — the action snapping back with no
    // explanation, minutes before it actually applies.
    // AND IT IS SAID KEPT ([850]): the card left at the tap, and « identifié » or « laissé » over a
    // write that had not left said what was not.
    if (answer === HELD) {
      sayWriteHeld();
      return "held";
    }
    void queryClient.invalidateQueries({ queryKey: stagingKey(scenario) });
    void queryClient.invalidateQueries({ queryKey: queueKey(scenario) });
    if (aim.applied !== "continued") void queryClient.invalidateQueries({ queryKey: DECISIONS_KEY });
    // WHAT WAS SHOWN OF A LIBRARY MEDIUM IS NO LONGER WHAT IS THERE: opened again, it is read again.
    if (aim.path === IDENTITY_ADDRESS) {
      queryClient.removeQueries({ queryKey: [IDENTITY_ADDRESS] });
      const partly = partlyCorrected(answer);
      if (partly !== null) return { partly };
    }
    if (aim.applied === "resolved" && waitsItsTurn(answer)) return "queued";
    return aim.applied;
  };

  const continueAt = (mediaId: string) => stagedMediaAddress(mediaId, "continue");
  // A STAGED FOLDER THAT IS GONE was dealt with by someone else; elsewhere « not found » is a library's medium.
  const onStaged = <T>(aim: Aim, sending: Promise<T>): Promise<T> =>
    sending.catch((refusal: unknown) => {
      const done = aim.path.startsWith(stagedMediaAddress("")) ? alreadyDoneWords(refusal, "sorted") : undefined;
      throw done === undefined ? refusal : new AlreadyDone(done);
    });
  // SENT AT THE TAP: what an act with no undo window does.
  const atOnce = async (subject: Subject, act: Parameters<typeof aimOf>[2]) => {
    const aim = await aimOf(queryClient, subject, act, continueAt);
    return { aim, answer: await onStaged(aim, send("POST", aim.path, aim.body)) };
  };

  // THE CARD'S OWN MEDIUM, or the waiting decision's, when the act carried it; else the one the
  // subject alone names, read synchronously, BEFORE an optimistic write takes the card out of the
  // cache. A SUBJECT NO CARD ANSWERS TO, from an act no decision names either, names no medium and
  // is refused: a title or a decision's folder is never an address (row 126).
  const subjectOf = (scenario: string, title: string, carried: Subject | undefined): Subject =>
    carried !== undefined ? carried : heldMediaIdOf(queryClient, scenario, title);

  const settle = async (
    title: string,
    outcome: string,
    choice?: string,
    carried?: Subject,
    identity?: Identity,
  ) => {
    const scenario = scenarioNow();
    const subject = subjectOf(scenario, title, carried);
    const held = takeOutOfQueue(queryClient, scenario, ofSubject(subject));
    return deliver(
      scenario,
      () => putBack(queryClient, scenario, held),
      () => atOnce(subject, { outcome, choice, identity }),
    );
  };

  // THE WINDOW STAYS HONEST AGAINST THE CACHE. A FRESH ANSWER of either list is
  // the server's, which still holds a folder whose send waits: each pick is drawn
  // again over it. A LIST THE CACHE LETS GO cancels no send: a pick was said taken. A MANUAL write is this
  // module's own, and redrawing over it would only answer itself.
  const heldActions = createHeldActions(UNDO_WINDOW_MILLISECONDS);
  const addresses = new Set<unknown>([stagingKey("")[0], queueKey("")[0]]);
  queryClient.getQueryCache().subscribe((event) => {
    const [address, scenario] = event.query.queryKey;
    if (!addresses.has(address)) return;
    if (
      event.type === "updated" &&
      event.action.type === "success" &&
      !event.action.manual
    ) {
      heldActions.drawAgain(String(scenario));
    }
  });

  queueActions = {
    // IT ANSWERS WHAT THE ACT CAME TO, so the caller says « identifié » only where a decision was
    // resolved: a refusal has put the folder back, and a folder no decision waited on was only continued.
    resolve: (title, choice, carried, identity) =>
      resolveOutcome(settle(title, "resolved", choice, carried, identity)),
    // A PICK ON THE CANDIDATE CARD, whose send WAITS: a gesture can be wrong and
    // the contract cannot put a resolve back, so the folder leaves both lists at
    // once and its send leaves when the undo window closes. Its undo puts back
    // THIS card, never the snapshot, which would bring back a later pick too.
    // WHAT THE SEND CAME TO IS HANDED BACK, seconds after the tap: a refusal put the card back in silence.
    // KEPT ON THIS DEVICE FROM THE TAP (`keepWrite`), so the choice said taken outlives its page.
    pick: (title, choice, carried, identity, landed) => {
      const scenario = scenarioNow();
      const subject = subjectOf(scenario, title, carried);
      const card = ofSubject(subject);
      const held = takeOutOfQueue(queryClient, scenario, card);
      const restore = () => putOneBack(queryClient, scenario, held, card);
      const kept = aimOf(queryClient, subject, { outcome: "resolved", choice, identity }, continueAt)
        .then(async (aim) => ({ aim, write: await keepWrite("POST", aim.path, aim.body, UNDO_WINDOW_MILLISECONDS) }));
      kept.catch(() => undefined); // said when the pick is sent, not before its undo has passed
      const leave = async (leaving: boolean) => {
        const { aim, write } = await kept;
        return { aim, answer: await onStaged(aim, write.send(leaving)) };
      };
      return heldActions.hold({
        // THE FOLDER'S OWN ID, which two cards of one title do not share; a card naming none is refused at the send.
        key: subjectName(subject),
        scope: scenario,
        send: async (leaving) => {
          const outcome = await resolveOutcome(deliver(scenario, restore, () => leave(leaving)));
          landed?.(outcome);
        },
        drop: () => void kept.then(({ write }) => write.drop(), () => undefined),
        putBack: () => {
          restore();
          store.touch();
        },
        drawAgain: () => void takeOutOfQueue(queryClient, scenario, card),
      });
    },
    // IT ANSWERS WHETHER THE FOLDER WAS THERE, synchronously, because the
    // engine's own `actionLeave` did and its caller reads the answer. The
    // optimistic write is what makes that answerable without waiting: the
    // folder is either in a queue the cache holds, or it is not. LEAVING IT
    // MEANS LATER (ruling 6): the card is set aside, never taken out. Where it
    // was, the answer is what the act came to: « mis de côté » is the caller's
    // to say once the server took it, the two other ends are said here.
    leave: (title, carried) => {
      const scenario = scenarioNow();
      const staging = queryClient.getQueryData<Staging>(stagingKey(scenario));
      const queue = queryClient.getQueryData<AcquisitionQueue>(
        queueKey(scenario),
      );
      const subject = subjectOf(scenario, title, carried);
      const queued = [
        ...(staging?.stuck ?? []),
        ...(queue?.blocked ?? []),
        ...(queue?.arrivals ?? []),
      ].some((card) => ofSubject(subject)(card) && !isSetAside(card));
      // NOR IS A LIST NOT READ YET a proof that nothing waits: the decision the arbitration draws is one.
      if (!queued && !decisionHeldWaits(queryClient, subject)) return null;
      const held: Parameters<typeof putBack>[2] = {
        queue: setAsideInQueue(queryClient, queueKey(scenario), ofSubject(subject)),
      };
      return deliver(
        scenario,
        () => putBack(queryClient, scenario, held),
        () => atOnce(subject, { outcome: "left" }),
      ).then(
        (applied): LeaveOutcome => {
          // THE DECISION IT ANSWERED IS SETTLED: the arbitration reads its list again.
          void queryClient.invalidateQueries({ queryKey: DECISIONS_KEY });
          return applied === "held" ? "held" : "left";
        },
        // SAID: the card came back, and a card coming back with no reason says nothing.
        (refusal): LeaveOutcome => {
          sayRefused(refusal);
          return "refused";
        },
      );
    },
    // THE FOLLOW'S OWN GRAB, the backend's « claim now » for one follow: what
    // waits to be taken is a follow's found release. The picker names the
    // release it chose, by its id; the sheet's act names none and the grab takes
    // what the last search marked takeable.
    //
    // BY THE IDS THE ACT CARRIED, never a title: the follow's key addresses the grab and the card's
    // acquisition id takes that one card out of the queue — a title would take every card of its name.
    take: (target, releaseId, accepted) => {
      const scenario = scenarioNow();
      const held = takeOutOfQueue(queryClient, scenario, ofAcquisition(target.acquisitionId));
      return (target.followKey === ""
        ? Promise.reject(new Error("no follow key names that card"))
        : send<{ runUid: string | null }>(
            "POST",
            `/api/v1/acquisition/followed/${followSegment(target.followKey)}/grab`,
            releaseId === undefined ? undefined : { releaseId },
          ))
        .catch((refusal) => {
          putBack(queryClient, scenario, held);
          sayRefused(refusal);
          throw refusal;
        })
        .then(
          (outcome): TakeOutcome => {
            // NOT ON THE HELD PATH. `send` answers `HELD` when the network would not
            // take the mutation: the optimistic write is the truth the operator is
            // looking at, and refreshing over it replaces it with server state that
            // does not contain the mutation — the action snapping back with no
            // explanation, minutes before it actually applies.
            // AND IT IS SAID KEPT ([850]): the grab has not left.
            if (outcome === HELD) {
              sayWriteHeld();
              return "held";
            }
            if (outcome?.runUid != null) accepted?.(outcome.runUid);
            // BOTH KEYS, because `takeOutOfQueue` writes to both. Invalidating
            // only the queue left staging holding the optimistic removal — the
            // asymmetry `ADDRESSES_THAT_MOVE_TOGETHER` names, present in the
            // ONLINE path that constant was written to mirror.
            void queryClient.invalidateQueries({
              queryKey: stagingKey(scenario),
            });
            void queryClient.invalidateQueries({
              queryKey: queueKey(scenario),
            });
            return "taken";
          },
          (): TakeOutcome => {
            // AND ON A REFUSAL, which the `.finally` this replaced also covered.
            void queryClient.invalidateQueries({
              queryKey: stagingKey(scenario),
            });
            void queryClient.invalidateQueries({
              queryKey: queueKey(scenario),
            });
            return "refused";
          },
        );
    },
  };
}

declare global {
  interface Window {
    /** The queue's lists, read synchronously by the dying engine. */
    __queue?: () => Record<string, QueueCard[]>;
    /** The queue's four verbs, called by the dying engine's delegation. */
    /*
     * `carried` is what the tapped card named: its staged medium (row 106), a filed medium's waiting
     * decision, null where it names none, undefined where the door was opened from no card.
     */
    __queueActions?: {
      resolve: (
        title: string,
        choice?: string,
        carried?: Subject,
        identity?: Identity,
      ) => Promise<ResolveOutcome>;
      /** Picks a candidate at once and sends it when the undo window closes; its undo answers false once it has left. */
      pick: (
        title: string, choice?: string, carried?: Subject, identity?: Identity, landed?: (outcome: ResolveOutcome) => void,
      ) => () => boolean;
      /** Sets a folder aside, and answers what came of it; null at once where no list holds the folder. */
      leave: (title: string, carried?: Subject) => Promise<LeaveOutcome> | null;
      /** Takes, and answers what came of it: « taken » is the caller's to say, the two others are said here. `accepted` is given the run that takes it. */
      take: (target: TakeTarget, releaseId?: string, accepted?: (runUid: string) => void) => Promise<TakeOutcome>;
    };
  }
}

/** The queue's four verbs — filled at install. */
export let queueActions: Window["__queueActions"];
