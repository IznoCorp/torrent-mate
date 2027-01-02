// The query cache, and the one place its policy is decided.
//
// INVARIANT 4 MADE STRUCTURAL. Server state lives here; the address lives in
// the router; only genuinely ephemeral interface state lives in the store. The
// three had one home before this file — `UiState`, an open bag — and eleven of
// its thirty-nine keys named server state.
//
// IT LIVES IN `lib/` AND NOT UNDER A FEATURE (invariant 10). A cache, a
// staleness policy and a typed request helper are the application's SHAPE, not
// its subject, and the surface that happened to need them first is not what
// they are about. This lot writes more generic code than any before it, which
// is exactly why the placement is stated rather than left to whichever page was
// open at the time.
//
// D9 RULE 2 IS WHY THERE IS A LIBRARY HERE AT ALL: « adopted for maths nobody
// has written, never for an arbitration already proved ». Deduplication,
// staleness, invalidation fan-out and a rollback that restores the exact
// snapshot a failed mutation departed from — across concurrent mutations on one
// key — is the first kind. None of it is an arbitration this repository has
// proved, and all of it is code somebody else has.
import { duringWrite } from "./writes-under-way";
import { CancelledError, QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import {
  amend, departAll, departureStoppedBy, endKept, holdBack, keepFromTap, matching, outboxDepth, queueBehind,
  releaseKept, rewriteWaiting, setDeparture, subscribeToOutbox, type Rewritten,
} from "../app/outbox";
import type { Envelope } from "../app/outbox-store";
import type { components, paths } from "../contract/types";
import { refusalCode } from "./refusal";
import { SERVER_BASE } from "./server-base";
import { endSessionClosing, sessionClosing } from "./session-closing";
import { gestureOf, holdingOf, operationOf, replacesEarlier, settledBy } from "./write-holding";

/**
 * Lets a read CANCELLED by the cache's own reset pass in silence.
 *
 * Clearing the cache (a sign-out) cancels every read in flight,
 * and an act still waiting on one would otherwise throw the cancellation at the
 * page: whatever cleared it has moved the interface on, so the act opens
 * nothing and says nothing. Any other failure is left to surface.
 *
 * @param failure What the read was refused with.
 * @throws The failure itself, when it is anything but a cancellation.
 */
export function quietWhenCancelled(failure: unknown): void {
  if (!(failure instanceof CancelledError)) throw failure;
}

/**
 * Builds the query client, with the policy every surface shares.
 *
 * @returns A client nothing else configures.
 */
export function createQueryClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        // INVALIDATED BY MUTATION, NEVER BY A CLOCK. The live relay (L10) is
        // what will drive invalidation for real; a staleness duration picked
        // now would be a number nobody could defend when it lands, and it
        // would make a measurement depend on how long the measurement took.
        staleTime: Infinity,
        // NO RETRY. A retry hides the failure the interface is required to
        // show (NE-DOIT-PAS-5, « une erreur remonte bruyamment avec sa raison
        // réelle »), and it would make a scenario's injected failure arrive
        // three attempts late — so a named error state would render its
        // skeleton for as long as the retries took.
        retry: false,
        // ASKED WHATEVER THE BROWSER SAYS OF ITS NETWORK. By default a read is put on hold while the browser says it
        // has none: a sheet never read kept its grey places and a search its grey count for as long as the network
        // was away, with no word. Asked, it fails at once, is said, and is asked again at the return.
        networkMode: "always",
        // NO REFRESH ON FOCUS: `lib/foreground-refresh.ts` decides when a return refreshes.
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
      },
      mutations: {
        // Same reason as the reads, read from the other end: a mutation that
        // silently retries reports success for an action the operator watched
        // fail, which is NE-DOIT-PAS-1 exactly.
        retry: false,
      },
    },
  });
  readAgainWhatMovedMeanwhile(client);
  return client;
}

/**
 * Reads again, once it lands, a read that something invalidated on its way.
 *
 * THE CACHE JOINS AN INVALIDATION TO A FIRST READ ALREADY OUT, and then holds what the server answered BEFORE the
 * change as though it were after it: a show followed as the page loaded stayed « not followed » on its sheet until
 * the page was loaded again (dev, 2026-12-29). A read that already holds data is started again by the cache itself where
 * a screen draws it; one nothing observes (a panel's) is joined too.
 *
 * @param client The client.
 */
function readAgainWhatMovedMeanwhile(client: QueryClient): void {
  const outdated = new Set<string>();
  // READ FROM THE ASK, not from the cache's event: a read already marked is not marked again, so an invalidation landing
  // while a stale read is asked for says nothing there.
  const invalidate = client.invalidateQueries.bind(client);
  client.invalidateQueries = ((...[filters, options]: Parameters<typeof invalidate>) => {
    for (const query of client.getQueryCache().findAll(filters)) {
      if (query.state.fetchStatus !== "idle" && (query.state.data === undefined || !query.isActive()))
        outdated.add(query.queryHash);
    }
    return invalidate(filters, options);
  }) as typeof client.invalidateQueries;
  client.getQueryCache().subscribe((event) => {
    const { query } = event;
    if (event.type === "removed") return void outdated.delete(query.queryHash);
    if (event.type !== "updated") return;
    if (event.action.type === "success" && !event.action.manual && outdated.delete(query.queryHash)) {
      void client.invalidateQueries({ queryKey: query.queryKey, exact: true });
    } else if (event.action.type === "error") outdated.delete(query.queryHash);
  });
}

/* THE CACHE THE BOOT CREATED, for code that is not a component and cannot ask
   `useQueryClient()` — a verb answering a tap. Filled once by the boot; read at
   call time through the live binding. */
export let sharedQueryClient: QueryClient | undefined;

/**
 * Starts the reads a typed address resolves against, once: a door anyone can type waits for them.
 *
 * @param needs The reads, as query definitions.
 */
export function askFor(needs: readonly { queryKey: readonly unknown[]; queryFn: () => Promise<unknown> }[]): void {
  for (const need of needs) void sharedQueryClient?.prefetchQuery(need);
}

/**
 * Hands the boot's cache to every caller that is not a component.
 *
 * @param client The cache the boot created.
 */
export function installSharedQueryClient(client: QueryClient): void {
  sharedQueryClient = client;
}

// A REQUEST ANSWERED 401 MEANS THE SESSION IS GONE — expired, or ended by an
// Admin's cut (the operator, 2026-10-04; Q4 = A) — and the interface lands on
// the sign-in gate. The entry installs what landing is; the doors themselves
// ask through `postJson` or `fetch`, which never report here, so a refused
// sign-in is not this.
const NO_SESSION = 401;
let sessionLost: () => void = () => {};

/**
 * Says what follows a request answered with no session.
 *
 * @param land What the entry does then: the sign-in gate.
 */
export function onSessionLost(land: () => void): void {
  sessionLost = land;
}

let sessionLostBecause: (code: string | undefined) => void = () => {};

/**
 * Says what follows once the server's reason for a lost session is known.
 *
 * @param say What the entry does with the refusal code: words on the sign-in gate. Called with undefined
 *     when the answer carried no code.
 */
export function onSessionLostBecause(say: (code: string | undefined) => void): void {
  sessionLostBecause = say;
}

/**
 * Hands a 401 to the entry before the failure goes on to its caller.
 *
 * @param answer What the layer answered.
 */
function noticeSession(answer: Response): void {
  if (answer.status !== NO_SESSION) return;
  // THE SIGN-OUT THE PERSON ASKED FOR: the gate comes up by it, and says nothing of an expiry.
  if (sessionClosing()) return;
  // THE GATE COMES UP AT ONCE; the reason follows once the body is read. The body is read from a CLONE,
  // so the caller still reads its own — and a body that is no problem says no reason rather than failing.
  sessionLost();
  void answer.clone().json().then(refusalCode, () => undefined).then((code) => sessionLostBecause(code));
}

/**
 * Leaves a session that is over, from the notice's « Se reconnecter »: the gate at the tap, then why.
 *
 * THE TAP DOES NOT WAIT FOR THE SERVER. Whatever told the interface that the session is over — the live
 * connection refused, which carries no reason — the gate comes up at once, and the server is asked why
 * meanwhile. No answer, or a session that is still good, adds no line: the gate is there either way.
 */
export async function leaveEndedSession(): Promise<void> {
  sessionLost();
  const answer = await globalThis.fetch(`${SERVER_BASE}/auth/me`).catch(() => null);
  if (answer?.status !== NO_SESSION) return;
  sessionLostBecause(await answer.json().then(refusalCode, () => undefined));
}

// NOBODY IS SIGNED IN between a session's end and the next sign-in: nothing is read then. The frame stays
// mounted behind the gate, and a surface that asked again would fill the cache with what the next account must
// not find, or be told « session expired » over the reason the gate is saying.
let nobodyReads = false;

/** What a read asked while nobody is signed in is refused with, without the network. */
const NOBODY: RequestFailure = {
  status: NO_SESSION, title: "nobody is signed in", detail: "no read leaves behind the sign-in gate", code: "auth.required",
};

/** Empties the cache of what the ended session read, and refuses every read until the next sign-in. */
export function forgetServerState(): void {
  nobodyReads = true;
  void sharedQueryClient?.resetQueries();
}

/**
 * Lets the interface read again: somebody signed in, or the gate was lifted.
 *
 * @returns True when the reads were closed, so a caller that lifts the gate knows that what is drawn must be
 *     asked again.
 */
export function readAgain(): boolean {
  const closed = nobodyReads;
  nobodyReads = false;
  endSessionClosing();
  return closed;
}

/** The methods a mutation goes by. */
type Method = "POST" | "PUT" | "PATCH" | "DELETE";

/** Every address the maquette's own contract declares, under its base. */
type ContractPath = `${typeof SERVER_BASE}${keyof paths}`;

/**
 * What `send()` answers when a mutation was HELD rather than sent.
 *
 * WHY THE CALLER MUST BE ABLE TO TELL. Every mutation in this tree refreshes
 * its query when it settles, so the surface shows what the server holds. On the
 * held path there is nothing new to show and the refetch is actively harmful:
 * reads can work while a mutation's request does not — an aborted request, a
 * verb a proxy blocks — and the refetch then replaces the OPTIMISTIC write with
 * server state that does not contain the mutation. The operator's action snaps
 * back with no explanation, minutes before it actually applies. That is the
 * rollback-without-a-failure this lot exists to prevent, arriving through the
 * refresh instead of through the rejection.
 *
 * A SENTINEL AND NOT `undefined`, because `undefined` already means « a status
 * that carries no body » (204, 205, 304), and a caller cannot act on an answer
 * that means two things.
 */
export const HELD = Symbol("held");

/**
 * The title a failure carries when the layer answered something unreadable.
 *
 * It is a NAMED constant because two places must agree on it: the branch that
 * manufactures the failure, and the one that decides whether an answer is final
 * enough to drop a queued mutation over. A proxy's HTML 502 arrives here, and
 * discarding the operator's action over it would be the worst outcome of all.
 */
const UNREADABLE = "an answer this layer could not read";

/**
 * The answers that will not change however often the request is repeated.
 *
 * IT IS A LIST OF WHAT IS FINAL, NOT OF WHAT IS NOT, and that inversion is the
 * repair. The first version excluded 408, 429 and the 5xx and treated
 * everything else at or above 400 as settled — which made **401 final**, so an
 * expired session destroyed every queued mutation on the next `online` edge,
 * one after another, when a re-login would have made all of them succeed. That
 * is the exact harm the change was written to remove, surviving in the half of
 * the range nobody enumerated.
 *
 * A deny-list is wrong here by construction: the safe direction is to KEEP the
 * operator's action, so anything unlisted must be kept. Only a status that says
 * something about the REQUEST — its shape, its target, its conflict with the
 * world — belongs here. Nothing about the caller's identity does: 401 and 403
 * change when a session or a right changes, and 423 unlocks.
 */
const FINAL_STATUSES = new Set([
  400, // malformed — sending it again sends the same malformed thing
  404, // the target does not exist
  405, // the method is not one this address takes
  409, // a conflict with the world as it now is
  410, // gone, and stated as permanent
  415, // a body shape the layer will never read
  422, // understood, and refused on its content
]);

/**
 * The refusals under a final status that say nothing about the request yet.
 *
 * `request.in_progress` is a 409 the server answers when the SAME write, under
 * the same idempotency key, is still running there: the first send's answer was
 * lost, not refused. Its outcome is decided by that first send, and a re-send
 * once it has finished reads it back — so the envelope stays.
 */
const NOT_YET_DECIDED: ReadonlySet<string> = new Set(["request.in_progress"]);

// A NUMBER THAT ONLY RISES, so two envelopes accepted inside one millisecond
// still replay in the order the operator made them.
let accepted = 0;

/**
 * A fresh identity for one mutation.
 *
 * @returns A key nothing else will produce. `randomUUID` needs a secure
 *     context, which `localhost` and the design host both are; the fallback
 *     exists so that a plain-HTTP preview degrades to a weaker key rather than
 *     throwing where a mutation would otherwise have worked.
 */
function newIdempotencyKey(): string {
  const source = globalThis.crypto;
  if (source && typeof source.randomUUID === "function") return source.randomUUID();
  return `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

// THE ACCOUNT'S OWN ENTRY (`lib/account.ts`, which reads through this module and cannot be imported back).
const ACCOUNT_KEY = [`${SERVER_BASE}/auth/me`];

/**
 * Who the cache says is signed in.
 *
 * @returns The account's id, or undefined while it has not been read.
 */
export function signedInId(): string | undefined {
  return sharedQueryClient?.getQueryData<{ id?: string }>(ACCOUNT_KEY)?.id;
}

/**
 * Asks the server who is signed in NOW, for the held writes about to depart.
 *
 * NOT FROM THE CACHE: the session may have been opened by another account since it was filled.
 *
 * @returns The account's id.
 * @throws RequestFailure When the server names nobody, or what the network threw.
 */
export async function askWhoIsSignedIn(): Promise<string> {
  const path = `${SERVER_BASE}/auth/me`;
  // WITH A READ'S DEADLINE: the queue waits on this, and a question a network swallows held it for ever.
  const answer = await globalThis.fetch(path, { signal: AbortSignal.timeout(ANSWER_DEADLINE_MS) });
  if (!answer.ok) throw await failureOf(answer, `GET ${path}`);
  return (await answer.json() as { id: string }).id;
}

/** What a held write's departure came back with: its answer, or the refusal that is final. */
export type Replayed = { key: string; path: string; body: unknown; answer?: unknown; failure?: RequestFailure };

/** What hears a held write decided: it answers true when it has told the reader what the write came to. */
type ReplayListener = (replayed: Replayed) => void | boolean | Promise<void | boolean>;

const replayHeard: ReplayListener[] = [];

/**
 * Asks to hear every held write once it has departed and been decided: what was
 * held was said to nobody, and whoever made it still waits for the answer.
 *
 * @param listener Called with the write and what it came back with. The next write
 *     departs once it is done; one that throws leaves its write in the queue, and one that has said the end
 *     answers true: an end nobody said is said in general words.
 */
export function onReplayed(listener: ReplayListener): void {
  replayHeard.push(listener);
}

/**
 * How many writes the outbox still holds.
 *
 * @returns The count.
 */
export function heldWrites(): number {
  return outboxDepth();
}

/**
 * Runs something once, when the outbox holds nothing any more: what it kept was answered, or was given up.
 *
 * @param listener What to run.
 */
export function onceHeldSent(listener: () => void): void {
  const unsubscribe = subscribeToOutbox(() => {
    if (outboxDepth() > 0) return;
    unsubscribe();
    listener();
  });
}

/**
 * Sends the writes the outbox holds, for an act that asks the server again.
 *
 * @returns When they have been answered, or the server did not take them.
 */
export function sendHeld(): Promise<void> {
  return departAll(true);
}

/**
 * Why the outbox still holds a write: what its last departure met.
 *
 * @returns The server's failure, or what the network threw; undefined when nothing waits or none was tried.
 */
export function heldBecause(): unknown {
  return departureStoppedBy();
}

// The address one configuration file is written at.
const FILE_ADDRESS = `${SERVER_BASE}/config/files/`;

/**
 * The configuration file an address writes.
 *
 * @param path The address, its query string included.
 * @returns The file's name without extension, or undefined for any other address.
 */
function fileWritten(path: string): string | undefined {
  if (!path.startsWith(FILE_ADDRESS)) return undefined;
  return decodeURIComponent(path.slice(FILE_ADDRESS.length).split("?")[0]).replace(/\.json5$/, "");
}

/**
 * Moves the held writes of one file made over a version to the version a write
 * that has just departed left: sent over the old one, each would be refused as
 * though someone else had written.
 *
 * @param path The address that was written.
 * @param over The version it was written over.
 * @param now The version it left.
 * @param departing The key of the write that departed, left as it was sent: re-sent
 *     with another body under that key, it would be refused as another request.
 */
export async function rebaseHeld(path: string, over: string, now: string, departing: string): Promise<void> {
  const file = fileWritten(path);
  await amend((envelope) => {
    const body = envelope.body as { digest?: string } | undefined;
    return envelope.key !== departing && fileWritten(envelope.path) === file && body?.digest === over
      ? { ...body, digest: now }
      : undefined;
  });
}

/**
 * Whether a held write may be read or taken over by whoever is signed in: another account's, left on this device,
 * is dropped at the next departure, and nothing it carries may leave in somebody else's write.
 *
 * @param envelope The held write.
 * @returns True for the signed-in account's own, and for one whose account was not read when it was made.
 */
function ours(envelope: Envelope): boolean {
  return envelope.owner === undefined || envelope.owner === signedInId();
}

/** What a write of a configuration file carries. */
type FileBody = { edits: Record<string, unknown>; digest: string };

/**
 * What a held write settles: the file it writes, whatever its address spells it, or what the table says of it.
 *
 * @param method The method.
 * @param path The address.
 * @returns The address of what it settles, or undefined.
 */
function settledAt(method: string, path: string): string | undefined {
  const file = fileWritten(path);
  return file === undefined ? settledBy(method, path) : `${FILE_ADDRESS}${file}`;
}

/**
 * What a later write makes of one that waits about the same thing: THE LAST VALUE WINS, in one entry. Two writes of
 * one file asked the same way are one, over the version the first was made over; a key the later one carries leaves
 * the earlier one even where the two stay apart (a switch asked with its running pairs stopped, then turned back).
 *
 * @param later The later write.
 * @param earlier The one that waits.
 * @param body The later write's body, with what it already took over.
 * @returns What becomes of the earlier one, and of the later body.
 */
function met(later: Envelope, earlier: Envelope, body: unknown): { earlier: Rewritten; body: unknown } {
  if (fileWritten(later.path) !== undefined) {
    const mine = body as FileBody;
    const theirs = earlier.body as FileBody;
    const rest = Object.fromEntries(Object.entries(theirs.edits).filter(([key]) => !(key in mine.edits)));
    if (earlier.path === later.path) {
      return { earlier: null, body: { ...mine, edits: { ...rest, ...mine.edits }, digest: theirs.digest } };
    }
    const kept = Object.keys(rest).length;
    if (kept === 0) return { earlier: null, body: { ...mine, digest: theirs.digest } };
    return { earlier: kept === Object.keys(theirs.edits).length ? undefined : { body: { ...theirs, edits: rest } }, body };
  }
  return earlier.method === later.method && earlier.path === later.path && replacesEarlier(later.method, later.path)
    ? { earlier: null, body: { ...(earlier.body as object), ...(body as object) } }
    : { earlier: undefined, body };
}

/**
 * Changes one key of what the held writes of a file carry, because the reader changed it while they wait.
 *
 * @param file The file, without its extension.
 * @param key The dotted key.
 * @param wanted The value it takes; undefined takes the key back, and a write left with none is dropped.
 * @returns False when no held write carries the key any more, or the one that does is being sent.
 */
export async function changeHeldEdit(file: string, key: string, wanted?: { value: unknown }): Promise<boolean> {
  return await rewriteWaiting((envelope) => {
    const body = envelope.body as FileBody | undefined;
    if (!ours(envelope) || fileWritten(envelope.path) !== file || body?.edits === undefined || !(key in body.edits)) return undefined;
    const edits = { ...body.edits };
    if (wanted === undefined) delete edits[key];
    else edits[key] = wanted.value;
    return Object.keys(edits).length === 0 ? null : { body: { ...body, edits } };
  }) > 0;
}

/**
 * What the last held write of an address carries: what a write of a WHOLE value there is composed over, or it would
 * take back the change that waits.
 *
 * @param method The method.
 * @param path The address.
 * @returns The body, or undefined while none waits.
 */
export async function heldBody<Body>(method: string, path: string): Promise<Body | undefined> {
  const mine = await matching((envelope) => ours(envelope) && envelope.method === method && envelope.path === path);
  return mine.at(-1)?.body as Body | undefined;
}

/** A write kept on this device: what it is sent under, and what it carries. */
export type KeptBody<Body> = { key: string; body: Body };

/**
 * The writes of one address the device keeps for whoever is signed in.
 *
 * @param method The method.
 * @param path The address.
 * @returns Them, in the order they depart.
 */
export async function keptWrites<Body>(method: Method, path: string): Promise<KeptBody<Body>[]> {
  const mine = await matching((envelope) => ours(envelope) && envelope.method === method && envelope.path === path);
  return mine.map(({ key, body }) => ({ key, body: body as Body }));
}

/**
 * Follows what the outbox keeps, from outside a component.
 *
 * @param listener Called each time a write is kept, sent or given up.
 */
export function onKeptChange(listener: () => void): void {
  subscribeToOutbox(listener);
}

/** A write of a configuration file that waits on this device. */
export type HeldFileWrite = {
  /** The file, without its extension. */
  file: string;
  /** The version it was made over. */
  digest: string;
  /** Each dotted key it carries, and its value. */
  edits: Record<string, unknown>;
};

/**
 * The writes of configuration files the outbox keeps for whoever is signed in.
 *
 * @returns Them, in the order they depart.
 */
export async function heldFileWrites(): Promise<HeldFileWrite[]> {
  return (await matching((envelope) => ours(envelope) && fileWritten(envelope.path) !== undefined)).flatMap((envelope) => {
    const { digest, edits } = envelope.body as FileBody;
    return edits === undefined ? [] : [{ file: fileWritten(envelope.path)!, digest, edits }];
  });
}

/**
 * The number of writes that wait, as a component follows it.
 *
 * @returns The count.
 */
export function useHeldWrites(): number {
  return useSyncExternalStore(subscribeToOutbox, outboxDepth, outboxDepth);
}

/**
 * What the last held write of a file, made over one version, puts under a key:
 * what a write of that whole value is composed over, or it undoes the held one.
 *
 * @param name The file; undefined while it is not read.
 * @param key The dotted key.
 * @param over The version.
 * @returns The value, or undefined while no held write carries it.
 */
export function useHeldEdit(name: string | undefined, key: string, over: string): unknown {
  const waiting = useHeldWrites();
  const [held, setHeld] = useState<unknown>();
  useEffect(() => {
    let current = true;
    const file = name?.replace(/\.json5$/, "");
    const carried = (body: unknown) => body as { digest?: string; edits?: Record<string, unknown> } | undefined;
    void matching((envelope) => file !== undefined && ours(envelope) && fileWritten(envelope.path) === file
      && carried(envelope.body)?.digest === over && carried(envelope.body)?.edits?.[key] !== undefined)
      .then((writes) => {
        if (current) setHeld(carried(writes.at(-1)?.body)?.edits?.[key]);
      });
    return () => {
      current = false;
    };
  }, [name, key, over, waiting]);
  return held;
}

// THE REPLAY CALLS THE SAME FUNCTION THE FIRST ATTEMPT DID, with the same key
// and the same body — MODEL Part 13's « replay calls the same mutation
// function ». It is injected rather than imported by the outbox, because the
// outbox is imported HERE and a cycle between a queue and what it queues is the
// kind that survives review: both halves read naturally on their own.
setDeparture(
  async (envelope) => {
    const { method, path, body, key } = envelope;
    let answer: unknown;
    try {
      answer = await duringWrite(() => dispatch(method, path, body, key));
    } catch (failure) {
      if (isFinalAnswer(failure)) {
        for (const listener of replayHeard) await listener({ key, path, body, failure: failure as RequestFailure });
      }
      throw failure;
    }
    let said = false;
    try {
      for (const listener of replayHeard) said = await listener({ key, path, body, answer }) === true || said;
    } catch (cause) {
      // What follows the write could not be done. That is not the write's refusal, whatever
      // status it carries: the envelope stays, and its next departure settles it.
      throw new Error(`${method} ${path} departed and was not settled`, { cause });
    }
    // AN ANSWER SAYING « conflict » WROTE NOTHING: the queue keeps it among the
    // refused departures, which the interface says.
    if ((answer as { conflict?: unknown } | undefined)?.conflict === true) {
      const unwritten: RequestFailure = { status: 409, title: "conflict", detail: `${method} ${path} wrote nothing` };
      throw unwritten;
    }
    return said;
  },
  // WHETHER THE ANSWER IS FINAL — the only thing the queue needs to know, and
  // the only thing it may know.
  //
  // « DID THE LAYER ANSWER? » WAS TOO WIDE, and it destroyed the operator's
  // action in the very case the queue exists for: a 503 from a restarting
  // backend is an answer, and so is the named failure this module manufactures
  // for a body it could not read — which is what a proxy's HTML 502 looks like.
  // A 401 after a session expires would have taken every queued mutation with
  // it on the next `online` edge.
  isFinalAnswer,
  // A HELD ENVELOPE WHOSE OPERATION THE TABLE NOW SAYS IS NEVER HELD is not sent: a build before the
  // table kept destroying writes, and sending one at a boot, days later, is the defect itself. The
  // queue drops it and says which gesture it was.
  (envelope) => holdingOf(envelope.method, envelope.path, envelope.body) === "never"
    ? { gesture: gestureOf(envelope.method, envelope.path, envelope.body) }
    : null,
  (failure) => isRequestFailure(failure) && failure.code !== undefined && NOT_YET_DECIDED.has(failure.code),
);

/**
 * Tells whether re-sending would ever produce a different answer.
 *
 * @param failure What the departure threw.
 * @returns True only for a decision that is settled — a 4xx the client cannot
 *     retry its way out of. Anything unread, unreachable, overloaded or
 *     temporary is NOT final, and its envelope stays in the queue.
 */
function isFinalAnswer(failure: unknown): boolean {
  if (!isRequestFailure(failure)) return false;
  // A body this layer could not read is not a decision it can act on: the
  // status may be a proxy's, not the application's.
  if (failure.title === UNREADABLE) return false; // title-ok: a refusal's heading, no medium's title
  if (failure.code !== undefined && NOT_YET_DECIDED.has(failure.code)) return false;
  return FINAL_STATUSES.has(failure.status);
}

/**
 * What a failed request carries: the layer's own problem shape.
 *
 * A FAILURE CARRIES ITS REAL REASON, never a bare code — the mock layer already
 * answers `{status, title, detail}` for every refusal it makes, and this is the
 * type that keeps a surface from throwing that away and printing the number.
 */
export type RequestFailure = {
  status: number;
  title: string;
  detail: string;
  /** The closed reason a surface says in its own words (`lib/refusal.ts`; gap G-1). */
  code?: components["schemas"]["RefusalCode"];
  /** The values the code's words name. */
  params?: Record<string, string | number | string[]>;
};

/**
 * Tells whether a thrown value is one of this layer's named failures.
 *
 * @param error What was thrown.
 * @returns True when it carries the layer's problem shape.
 */
export function isRequestFailure(error: unknown): error is RequestFailure {
  if (typeof error !== "object" || error === null) return false;
  const candidate = error as Record<string, unknown>;
  return typeof candidate.status === "number"
    && typeof candidate.title === "string"
    && typeof candidate.detail === "string";
}

/**
 * The failure of an answer this layer cannot read: its status is all there is to say of it.
 *
 * @param answer What came back.
 * @param request The request, for the log.
 * @returns The failure, under the answer's own status.
 */
function unreadable(answer: Response, request: string): RequestFailure {
  return {
    status: answer.status, title: UNREADABLE,
    detail: `${request} answered ${answer.status} with a body that is no problem of the contract`,
  };
}

/**
 * The failure a refused request is thrown as: the layer's own problem, else the status alone.
 *
 * AN ANSWER IS NEVER AN OUTAGE, WHATEVER ITS BODY. A proxy's 502 may be HTML, empty, or JSON of a shape of its
 * own (`{"error": …}`): thrown as it came, that last one carried no `status`, so a save read it as « no network »,
 * said « Hors connexion » beside a green dot and kept the write in the outbox (played on dev, 2026-12-26).
 *
 * @param answer What came back, not ok.
 * @param request The request, for the log.
 * @returns What to throw.
 */
async function failureOf(answer: Response, request: string): Promise<RequestFailure> {
  const body: unknown = await answer.json().catch(() => undefined);
  return isRequestFailure(body) ? body : unreadable(answer, request);
}

/**
 * How long a request may stay unanswered: longer than the server waits for any service it asks.
 *
 * A NETWORK THAT SWALLOWS REQUESTS answers nothing and refuses nothing: the browser alone gives up, minutes later.
 */
export const ANSWER_DEADLINE_MS = 60_000;

/**
 * Reads one address the contract declares, and throws its named failure.
 *
 * THE PATH IS TYPED AGAINST THE CONTRACT, so an address the contract does not
 * declare is a compile error rather than a 404 nobody sees until the surface is
 * open. The query STRING is separate because a template's parameters are
 * already substituted by the time a request is made — the contract types the
 * shape, and the caller composes the identity.
 *
 * @param path The contract address, parameters already substituted.
 * @param query What to append, if anything.
 * @param init How the browser asks, where it matters: a read nobody waits for goes last.
 * @returns The parsed body.
 * @throws RequestFailure When the layer refuses, carrying its real reason.
 */
export async function read<Result>(
  path: ContractPath | (string & {}),
  query?: URLSearchParams,
  init?: RequestInit,
): Promise<Result> {
  if (nobodyReads) throw NOBODY;
  const address = query && [...query.keys()].length ? `${path}?${query}` : path;
  const answer = await globalThis.fetch(address, { signal: AbortSignal.timeout(ANSWER_DEADLINE_MS), ...init });
  noticeSession(answer);
  // NOR DOES THE PAGE BEING LEFT DRAW IT: what it read stays until the gate covers it.
  if (answer.status === NO_SESSION && sessionClosing()) throw new CancelledError({ silent: true });
  if (!answer.ok) throw await failureOf(answer, `GET ${path}`);
  return await answer.json() as Result;
}

/**
 * Reads an answer the contract carries by POST, because its question is a body.
 *
 * A READ, NOT A MUTATION: it changes nothing, so it never enters the outbox and
 * carries no idempotency key — held offline, it would answer a question nobody
 * is asking any more. It fails as `read` does, with the layer's real reason.
 *
 * @param path The contract address.
 * @param question What the answer is computed from.
 * @returns The parsed body.
 * @throws RequestFailure When the layer refuses, carrying its real reason.
 */
export async function readByPost<Result>(path: ContractPath | (string & {}), question: unknown): Promise<Result> {
  if (nobodyReads) throw NOBODY;
  const answer = await globalThis.fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(question) });
  noticeSession(answer);
  if (!answer.ok) throw await failureOf(answer, `POST ${path}`);
  return await answer.json() as Result;
}

/**
 * Posts a body as declared JSON and hands back the answer as it came.
 *
 * FOR THE DOORS IN, and for nothing that must survive an outage. A sign-in
 * carries a password, and `send()` would hold a failed one in the outbox —
 * persisted, then replayed on the next `online` edge: the password stored, and
 * a sign-in nobody is waiting for any more. So this carries no idempotency key,
 * holds nothing back, and lets a network that does not answer reject as it
 * does. It does not read a 401 as a lost session either: at a door, a 401 is
 * the refusal the door shows, not the end of a session.
 *
 * @param path The contract address.
 * @param body What to send, written as JSON.
 * @returns The raw answer, for the caller to read its status and its body.
 */
export async function postJson(path: ContractPath | (string & {}), body: unknown): Promise<Response> {
  return globalThis.fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

/**
 * Sends one mutation to an address the contract declares.
 *
 * @param method The method, upper case.
 * @param path The contract address, parameters already substituted.
 * @param body What to send, if anything.
 * @returns The parsed answer, or undefined for a status that carries no body.
 * @throws RequestFailure When the layer refuses, carrying its real reason; or what the network threw
 *     when it did not answer a write the table says is never held (`write-holding.ts`).
 */
export function send<Result>(
  method: Method,
  path: ContractPath | (string & {}),
  body?: unknown,
): Promise<Result | undefined | typeof HELD> {
  return sendUnder<Result>(newIdempotencyKey(), method, path, body);
}

/**
 * Sends one mutation under a key its caller made.
 *
 * @param key The key.
 * @param method The method.
 * @param path The contract address.
 * @param body What to send, if anything.
 * @param leaving Whether the page is being hidden or left: the request outlives it, and nothing is read before it.
 * @returns What `send` answers.
 */
async function sendUnder<Result>(
  key: string, method: Method, path: string, body: unknown, leaving = false,
): Promise<Result | undefined | typeof HELD> {
  // WHETHER THIS WRITE MAY BE KEPT IS THE TABLE'S DECISION, not the caller's: a destroying write
  // leaves now or not at all, and no call site has to remember to say so.
  const neverHeld = holdingOf(method, path, body) === "never";
  // ONE THING SETTLED, ONE WRITE AHEAD. While a write is held, a later one about the
  // same thing waits with it, whoever makes it: sent now, a file's would be refused as
  // though someone else had written, and any other would be undone by the held one once
  // it left. What the later one replaces is taken over (`met`); a write already
  // leaving stays ahead, and moves a file's others to the version it left (`rebaseHeld`).
  const settled = neverHeld ? undefined : settledAt(method, path);
  const joined = async (): Promise<boolean> => {
    accepted += 1;
    const later = { key, method, path, body, accepted: Date.now(), order: accepted, owner: signedInId() };
    return queueBehind(later, (envelope) => ours(envelope) && settledAt(envelope.method, envelope.path) === settled,
      (earlier, carried) => met(later, earlier, carried));
  };
  // A write that settles nothing leaves at the tap: the queue is not even read for it.
  if (settled !== undefined && (!leaving || outboxDepth() > 0) && await joined()) {
    void departAll();
    return HELD;
  }
  try {
    return await (operationOf(method, path)?.operation.saidAfterReload === true && !neverHeld ? dispatchKept<Result> : dispatch<Result>)(
      method, path, body, key, leaving);
  } catch (refused) {
    // A REFUSAL AND AN OUTAGE ARE NOT THE SAME EVENT, and telling them apart is
    // the whole of this branch. A layer that ANSWERS — 404, 409, 500 — has made
    // a decision the operator must see, and it is re-thrown untouched so the
    // surface ROLLS BACK. Saying why is the surface's half and it is not built:
    // every call site rethrows into a `void`ed promise nobody handles, so a
    // refusal today is a row that snaps back with no reason given. Recorded
    // rather than claimed — this comment said « and says why », and that half
    // of the sentence had no implementation anywhere in the tree.
    // A network that does not answer at all
    // has decided nothing: the mutation has not failed, it has not departed,
    // and rolling it back would erase an action the operator made and that is
    // still going to happen.
    if (isRequestFailure(refused) || neverHeld) throw refused;
    // ANOTHER ONE MAY HAVE BEEN HELD while this one was asked of a network that is gone.
    if (settled !== undefined && await joined()) return HELD;
    accepted += 1;
    const held = await holdBack({
      key, method, path, body, accepted: Date.now(), order: accepted, owner: signedInId(),
    });
    // COULD NOT EVEN BE KEPT — no storage at all, a private window. Then the
    // mutation really is lost, and the ONE thing that must not happen is
    // reporting it as accepted. It is re-thrown as what it is.
    if (!held) throw refused;
    // HELD, and said so. The optimistic write stands, the pending count the
    // outbox publishes tells the operator it has not left yet, and the caller
    // knows not to refetch over the top of its own optimistic write.
    return HELD;
  }
}

/** How long a write is left to the page that sent it, when that page was killed with no event at all. */
const ANSWER_LEFT_TO_ITS_PAGE_MS = 10_000;

/**
 * Issues a write whose end is owed to its reader whatever becomes of the page: it is on the device until answered.
 *
 * A PAGE LOADED AGAIN BEFORE THE ANSWER took the sentence with it: the save was done and nothing ever said so (dev,
 * 2026-12-29). The next page asks again UNDER THE SAME KEY: the server answers what it answered first and applies
 * nothing twice, or applies a write that never reached it; whoever settles such a write then says its end.
 *
 * @param method The method.
 * @param path The contract address.
 * @param body What it carries.
 * @param key The key.
 * @param leaving Whether the request must outlive the page.
 * @returns What `dispatch` answers.
 */
async function dispatchKept<Result>(
  method: Method, path: string, body: unknown, key: string, leaving: boolean,
): Promise<Result | undefined> {
  accepted += 1;
  const kept = keepFromTap({
    key, method, path, body, accepted: Date.now(), order: accepted, owner: signedInId(),
    notBefore: Date.now() + ANSWER_LEFT_TO_ITS_PAGE_MS,
  });
  const left = () => releaseKept(key);
  globalThis.addEventListener?.("pagehide", left);
  try {
    const answer = await duringWrite(() => dispatch<Result>(method, path, body, key, leaving));
    await kept;
    await endKept(key, "answered");
    return answer;
  } catch (failure) {
    await kept;
    // NO ANSWER AT ALL: `sendUnder` keeps it under the same key, or a page being left leaves it to the next one.
    await endKept(key, isRequestFailure(failure) ? "answered" : "waits");
    throw failure;
  } finally {
    globalThis.removeEventListener?.("pagehide", left);
  }
}

/** A write kept on this device from its tap, while its « Annuler » is offered. */
export type KeptWrite = {
  /** Sends it, under the key it is kept by; `leaving` when the page is being hidden or left. */
  send: (leaving: boolean) => Promise<unknown>;
  /** Forgets it: it was undone, or another act took its place. */
  drop: () => Promise<void>;
};

/** How long past its undo window a kept write is left to its own page, before another page or a start sends it. */
const LEFT_TO_ITS_PAGE_MS = 2_000;

/**
 * Keeps a write on this device from its tap, before it is sent.
 *
 * WHY FROM THE TAP AND NOT WHEN THE PAGE LEAVES. A phone kills an application with no event at all: only what is
 * already on disk survives it. SENT ONCE: whoever sends it, this page or the next start, does so under one key, which
 * the server applies once.
 *
 * NEVER A WRITE THAT DESTROYS (`write-holding.ts`): a delay nobody saw end must not delete.
 *
 * @param method The method.
 * @param path The contract address.
 * @param body What it carries.
 * @param window How long its « Annuler » is offered, in milliseconds.
 * @returns The write, to send or to drop.
 * @throws Error When the table says the write is never held.
 */
export async function keepWrite(
  method: Method, path: string, body: unknown, window: number,
): Promise<KeptWrite> {
  if (holdingOf(method, path, body) === "never") throw new Error(`${method} ${path} destroys: it never waits`);
  accepted += 1;
  const envelope: Envelope = {
    key: newIdempotencyKey(), method, path, body, accepted: Date.now(), order: accepted, owner: signedInId(),
    notBefore: Date.now() + window + LEFT_TO_ITS_PAGE_MS,
  };
  await keepFromTap(envelope);
  return {
    send: async (leaving) => {
      let waits = false;
      if (leaving) releaseKept(envelope.key);
      try {
        const answer = await sendUnder(envelope.key, method, path, body, leaving);
        waits = answer === HELD;
        return answer;
      } finally {
        await endKept(envelope.key, waits ? "waits" : "answered");
      }
    },
    drop: () => endKept(envelope.key, "undone"),
  };
}

/**
 * Issues one mutation, with the identity a replay will re-use.
 *
 * SPLIT OUT OF `send()` BECAUSE THE REPLAY NEEDS EXACTLY THIS AND NOT THE REST.
 * Re-issuing an envelope through `send()` would generate a NEW key and enqueue
 * again on a second failure — a queue that grows a copy of itself every time
 * the network flickers.
 *
 * @param method The method, upper case.
 * @param path The contract address, parameters already substituted.
 * @param body What to send, if anything.
 * @param key The idempotency key the layer deduplicates on.
 * @param leaving Whether the request must outlive the page.
 * @returns The parsed answer, or undefined for a status that carries no body.
 * @throws RequestFailure When the layer refuses, carrying its real reason.
 */
async function dispatch<Result>(
  method: string,
  path: string,
  body: unknown,
  key: string,
  leaving = false,
): Promise<Result | undefined> {
  const answer = await globalThis.fetch(path, {
    method,
    // PAST THE DEADLINE IT IS KEPT, and leaves again under the same key: applied or not, it is applied once. ONE THAT
    // IS NEVER KEPT waits for its answer: a deletion may last, and giving up on it would say nothing true.
    ...(holdingOf(method, path, body) === "never" ? {} : { signal: AbortSignal.timeout(ANSWER_DEADLINE_MS) }),
    ...(leaving ? { keepalive: true } : {}),
    // A body is sent as a JSON STRING and nothing else: the mock layer refuses
    // a form, a blob or a stream by name rather than answering 200 over a
    // mutation that never happened, and the real server will read the same.
    //
    // THE KEY TRAVELS ON EVERY MUTATION, not only on a replay. A key added only
    // when something is re-sent would be a key the layer had never seen the
    // first time, and « exactly once » would hold for everything except the one
    // case where a request departed and its answer was lost.
    headers: {
      "idempotency-key": key,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  noticeSession(answer);
  // 204, 205 and 304 carry no body at all, and asking one for JSON throws —
  // which would turn a mutation that SUCCEEDED into a rollback.
  if (answer.status === 204 || answer.status === 205 || answer.status === 304) {
    return undefined;
  }
  if (!answer.ok) throw await failureOf(answer, `${method} ${path}`);
  // A BODY THAT IS NOT JSON IS STILL AN ANSWER. `answer.json()` throws on an
  // HTML 502 from a proxy, on an auth redirect page, on an empty 200 — and a
  // `SyntaxError` carries no `status`, so the caller would read it as an
  // OUTAGE and queue a request the layer has already decided about, which jams
  // the queue behind it. The layer answered; what it answered is unreadable,
  // and that is what gets said.
  try {
    return await answer.json() as Result;
  } catch {
    throw unreadable(answer, `${method} ${path}`);
  }
}

/**
 * A number that changes whenever any server state does.
 *
 * WHY THE FRAME NEEDS ONE. A badge in the chrome is DERIVED from server state —
 * what is waiting to be taken, what is stuck — and a component that reads that
 * derivation synchronously is not subscribed to it. The tab bar re-rendered on
 * every store write and on nothing else, so a badge went on showing the
 * previous scenario's count until an unrelated interface change happened to
 * redraw it. The engine did not have this problem for the wrong reason: its bar
 * was rebuilt by `render()`, which the cache's own redraw hook calls — the same
 * mechanism that made the chrome's nodes disposable (B-231).
 *
 * IT NAMES NOTHING. The frame does not know WHICH query moved, and must not:
 * it re-derives its badges and lets React reconcile. What a badge counts is the
 * feature's, through the function the navigation table points at.
 *
 * The snapshot is a SUM OF INSTANTS rather than a counter, so it needs no
 * installer and no module state: two renders of an unchanged cache read the
 * same number, which is what `useSyncExternalStore` requires.
 *
 * @returns A value that differs after any query's data has been updated.
 */
export function useServerStateVersion(): number {
  const client = useQueryClient();
  return useSyncExternalStore(
    (onChange) => client.getQueryCache().subscribe(() => onChange()),
    () =>
      client
        .getQueryCache()
        .getAll()
        .reduce((total, query) => total + query.state.dataUpdatedAt, 0),
  );
}
