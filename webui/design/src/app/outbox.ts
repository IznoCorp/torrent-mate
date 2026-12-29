// The mutations that could not depart, and how they leave (L11).
//
// WHAT IT KNOWS: that something is waiting, and how to re-issue it. It does not
// know what a mutation MEANS, which feature made it, or what it will change —
// MODEL Part 13: « the queue holds `{ key, request }` opaque envelopes ».
//
// WHY THE ENQUEUE IS IN `send()` AND NOT IN EACH `queries.ts`. Part 13 says a
// feature's `queries.ts` enqueues, and the intent — the queue learns nothing
// about domains — is kept exactly. What changes is the number of places that
// have to remember: `lib/query-client.ts`'s `send()` is the ONE seam every
// mutation in the tree already passes through (six call sites, three files), so
// enqueuing there is the same behaviour with one writer instead of six. A rule
// that has to be re-applied at every call site is a rule that will be missing
// from the seventh.
//
// WHY AN ENQUEUED MUTATION RESOLVES RATHER THAN REJECTS. Rejecting is what
// triggers L09's rollback, and rolling back a mutation that has NOT failed is
// precisely the defect P8 exists to prevent — the operator's action would
// disappear from the interface while it sat safely on disk waiting to depart.
// So it resolves, and the interface says what is waiting: a resolved mutation
// the operator can see and a departed one are not the same thing, and §8
// forbids an interface that has stopped saying which it is.
import {
  type Envelope,
  forget,
  forgetEverything,
  keep,
  waiting,
} from "./outbox-store";
import { keptMarks, markKept } from "./kept-marks";

/**
 * What re-issues an envelope. Set once, by the boot, to `send()`'s own core. It answers true when whoever made the
 * write has said what it came to: the queue then leaves that end to it.
 */
type Departure = (envelope: Envelope) => Promise<boolean | void>;

/**
 * What refreshes the reads an envelope's ADDRESS belongs to, after it departs.
 *
 * WHY A REPLAY MUST INVALIDATE. The optimistic write that made the mutation
 * visible lived in the PREVIOUS document's cache and did not survive the
 * reload; the cache this document booted with holds pre-mutation server state,
 * with `staleTime: Infinity`, no refetch on focus and none on reconnect. So
 * without this the queue empties, the notice says everything has been sent, and
 * the screen goes on showing the opposite of what the server holds for the life
 * of the process.
 *
 * IT IS THE ADDRESS AND NOT A DOMAIN. The queue still knows nothing about what
 * a mutation MEANS: an envelope carries a path, query keys in this tree ARE
 * addresses (`queryKey: ["/api/v1/acquisition/followed"]`), and matching one
 * against the other is a string comparison, not a subject.
 */
type Refresh = (path: string) => void;

/**
 * Tells whether a failed departure is FINAL — an answer that will not change.
 *
 * THE FIRST VERSION ASKED « did the layer answer? », AND THAT IS TOO WIDE. A
 * 503 from a restarting backend is an answer; so is a 429, so is a 502 whose
 * HTML body this layer turns into a named failure. Dropping the envelope on any
 * of them destroys the operator's action in exactly the case
 * `departOnReconnection` exists for — a server coming back behind perfectly
 * good wifi. And a 401 after a session expires would destroy every queued
 * mutation the moment the page next thinks it is online.
 *
 * So the question is narrower: will sending this again ever produce a different
 * answer? A 409, a 404, a 422 — no. A 5xx, a 429, a 408, and anything whose
 * body could not even be read — yes, and those stay.
 *
 * The queue still knows no domain: it asks a predicate injected with the
 * departure, from the module that owns the failure shape.
 */
type IsFinal = (failure: unknown) => boolean;

/**
 * What says an envelope must not depart — a destroying write an earlier build kept, found at boot.
 *
 * It is injected like the rest, and for the same reason: the queue knows no domain, and whether a
 * write may be kept is the table's knowledge (`lib/write-holding.ts`).
 *
 * @returns Null when the envelope may depart, else what to say of the gesture it was.
 */
type Unsent = (envelope: Envelope) => { gesture?: string } | null;

/** Tells whether a departure failed because the same write, sent by a page that is gone, still runs on the server. */
type IsRunning = (failure: unknown) => boolean;

/** How long a write still running on the server is given before it is asked again. */
const RUNNING_RETRY_MS = 1_500;

/**
 * How long what waits is left before it is tried again by itself, in milliseconds, longer at each try that fails.
 *
 * NO EVENT SAYS THAT REQUESTS PASS AGAIN. A cut that touches the requests alone fires neither `online` nor the live
 * connection's return: a kept act stayed on the device until the page was loaded again (dev, 2026-12-29).
 */
const RETRY_MS: readonly number[] = [2_000, 4_000, 8_000, 15_000, 30_000, 60_000];

/** The lock one tab holds while it sends: the acts kept are the device's, and every tab tries them. */
const SENDING_LOCK = "tm-outbox-sending";

let depart: Departure | null = null;
let isFinal: IsFinal = () => false;
let isUnsent: Unsent = () => null;
let isRunning: IsRunning = () => false;
let refreshFor: Refresh = () => undefined;
let whoIsSignedIn: (() => Promise<string>) | null = null;
let running: Promise<void> | null = null;
// A DEPARTURE ASKED FOR WHILE ONE IS RUNNING is not dropped, it is remembered.
// A mutation held DURING a run is not in that run's snapshot, and the event
// that would have sent it was swallowed by the guard — so it would wait for a
// page reload. Found by adversarial review.
let departureWanted = false;
let pendingCount = 0;
// WHAT THIS PAGE KEEPS FROM ITS TAP while its « Annuler » is offered, by key: the page sends each itself, so no run
// of the queue takes it here. Another page, or the next start, takes it once its time has passed.
const keptHere = new Set<string>();
let waking: ReturnType<typeof setTimeout> | undefined;
let wakesAt = Infinity;
// WHY THE LAST RUN STOPPED, while something still waits: a server that answered an error is not a network that is
// gone, and whoever says that a write waits has to say which of the two it is.
let stoppedBy: unknown;
// HOW MANY TRIES IN A ROW took nothing: the next one waits longer.
let failedTries = 0;
// WHAT IS TOLD WHEN ACTS LEFT BY THEMSELVES and nobody has said what they came to.
let sayLeft: () => void = () => undefined;
const listeners = new Set<() => void>();

// THE ENVELOPE BEING SENT: what it carries has left, so nothing may be changed in it any more.
let leaving: string | null = null;
// WHAT READS THE STORE AND THEN WRITES IT runs one at a time: an envelope picked to leave while a later write is
// being put in its place would depart and be replaced both.
let turn: Promise<unknown> = Promise.resolve();

/**
 * Runs one step over the store once the steps before it are done.
 *
 * @param step What reads the store and then writes it.
 * @returns What the step answered.
 */
function inTurn<Result>(step: () => Promise<Result>): Promise<Result> {
  const mine = turn.then(step);
  turn = mine.catch(() => undefined);
  return mine;
}

/**
 * The envelopes that may depart, oldest first: none whose « Annuler » is still offered.
 *
 * @returns Them.
 */
async function due(): Promise<Envelope[]> {
  const marks = keptMarks();
  return (await waiting()).filter(({ key, notBefore = 0 }) =>
    !keptHere.has(key) && marks[key] !== "undone" && (marks[key] === "leaves" || notBefore <= Date.now()));
}

/**
 * Keeps a write from its tap, while its « Annuler » is offered. It is not counted as waiting: its page sends it.
 *
 * @param envelope The write, with the instant it may be sent from by another page than this one.
 * @returns True when it is on disk; false leaves it to the life of this page.
 */
export function keepFromTap(envelope: Envelope): Promise<boolean> {
  keptHere.add(envelope.key);
  return keep(envelope);
}

/**
 * Whether another page keeps a write from its tap, its « Annuler » still offered there.
 *
 * @returns True while one does: not one undone, nor one whose time has passed.
 */
export async function keptByOtherTabs(): Promise<boolean> {
  const marks = keptMarks();
  return (await waiting()).some(({ key, notBefore = 0 }) =>
    !keptHere.has(key) && marks[key] !== "undone" && notBefore > Date.now());
}

/**
 * Lets any page send a write kept from its tap: this one may not live to read its answer.
 *
 * @param key The write's key.
 */
export function releaseKept(key: string): void {
  markKept(key, "leaves");
}

/**
 * Ends what `keepFromTap` kept.
 *
 * @param key The write's key.
 * @param end How: answered, undone, or waiting for the network now, under the same key.
 */
export async function endKept(key: string, end: "answered" | "undone" | "waits"): Promise<void> {
  if (end === "undone") markKept(key, "undone");
  if (end !== "waits") await forget(key);
  markKept(key);
  keptHere.delete(key);
}

/** Tells every subscriber that what is waiting has changed. */
function announce(): void {
  for (const listener of listeners) listener();
}

/**
 * Subscribes to the number waiting.
 *
 * @param listener Called whenever it changes.
 * @returns The unsubscribe.
 */
export function subscribeToOutbox(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/**
 * How many mutations are waiting to depart.
 *
 * READ SYNCHRONOUSLY, from a count this module maintains, and NOT from the
 * store. A component subscribes to this through `useSyncExternalStore`, which
 * requires a snapshot that is the same value for an unchanged state — an async
 * read cannot be that, and a promise re-created per render is a render loop.
 *
 * @returns The count.
 */
export function outboxDepth(): number {
  return pendingCount;
}

/**
 * Accepts a mutation the network refused to take.
 *
 * @param envelope The request, exactly as it will be re-issued.
 * @returns True when it is really on disk — false means it was lost, and the
 *     caller is the only one that can still tell the operator so.
 */
export async function holdBack(envelope: Envelope): Promise<boolean> {
  const kept = await keep(envelope);
  if (kept) {
    pendingCount += 1;
    announce();
    tryLater();
  }
  return kept;
}

/**
 * The waiting envelopes that match.
 *
 * @param matches What is looked for.
 * @returns Them, in the order they depart.
 */
export async function matching(matches: (envelope: Envelope) => boolean): Promise<Envelope[]> {
  return (await due()).filter(matches);
}

/**
 * What a later write does to one that waits: undefined leaves it as it is, null drops it, a body replaces its own.
 */
export type Rewritten = undefined | null | { body: unknown };

/**
 * A key for an envelope whose body changes: under its first one, a server that did take the first body would answer
 * that one's answer, or refuse the second as another request.
 *
 * @param key The envelope's key.
 * @returns A new one.
 */
function keyAfter(key: string): string {
  return `${key.split("~")[0]}~${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

/**
 * Puts one envelope in the place of another, or of none. THE NEW ONE IS KEPT BEFORE THE OLD ONE IS FORGOTTEN: a page
 * closed between the two sends both, in order, and loses neither.
 *
 * @param old The envelope replaced.
 * @param body The body that takes its place, or null for none.
 * @returns True once done; false when the new one could not be kept, and the old one stays.
 */
async function replace(old: Envelope, body: { body: unknown } | null): Promise<boolean> {
  if (body !== null && !await keep({ ...old, key: keyAfter(old.key), body: body.body })) return false;
  await forget(old.key);
  if (body === null) pendingCount = Math.max(0, pendingCount - 1);
  return true;
}

/**
 * Changes what waits because the reader changed it, or drops it because he took it back.
 *
 * @param change What becomes of each envelope still waiting; the one being sent is never asked about.
 * @returns How many were changed or dropped.
 */
export function rewriteWaiting(change: (envelope: Envelope) => Rewritten): Promise<number> {
  return inTurn(async () => {
    let changed = 0;
    for (const envelope of await due()) {
      const wanted = envelope.key === leaving ? undefined : change(envelope);
      if (wanted !== undefined && await replace(envelope, wanted)) changed += 1;
    }
    // A RUN UNDER WAY listed the envelopes it sends before these took their place.
    if (changed > 0 && running !== null) departureWanted = true;
    if (changed > 0) announce();
    return changed;
  });
}

/**
 * Queues a write behind those that wait about the same thing, and takes over what it replaces in them: sent before
 * them, it would be undone by them once they left.
 *
 * @param later The write.
 * @param concerns Whether a waiting envelope is about the same thing.
 * @param meet What becomes of a waiting envelope, and of the later write's body.
 * @returns False when nothing waits about the same thing, or the write could not be kept.
 */
export function queueBehind(
  later: Envelope, concerns: (envelope: Envelope) => boolean,
  meet: (earlier: Envelope, body: unknown) => { earlier: Rewritten; body: unknown },
): Promise<boolean> {
  return inTurn(async () => {
    const before = (await due()).filter(concerns);
    if (before.length === 0) return false;
    let { body } = later;
    const changes: [Envelope, { body: unknown } | null][] = [];
    for (const earlier of before) {
      if (earlier.key === leaving) continue;
      const met = meet(earlier, body);
      body = met.body;
      if (met.earlier !== undefined) changes.push([earlier, met.earlier]);
    }
    if (!await keep({ ...later, body })) return false;
    pendingCount += 1;
    for (const [earlier, wanted] of changes) await replace(earlier, wanted);
    if (running !== null) departureWanted = true;
    announce();
    return true;
  });
}

/**
 * Rewrites what envelopes still waiting carry — kept on disk, so a reload sends
 * the same.
 *
 * @param change The new body of an envelope, or undefined to leave it as it is.
 */
export function amend(change: (envelope: Envelope) => unknown): Promise<void> {
  return inTurn(async () => {
    for (const envelope of await due()) {
      const body = change(envelope);
      if (body !== undefined) await keep({ ...envelope, body });
    }
  });
}

/**
 * Sets what re-issues an envelope. Called once, by the boot.
 *
 * IT IS INJECTED RATHER THAN IMPORTED, and that is invariant 7 rather than
 * taste: `lib/query-client.ts` imports THIS to enqueue, so importing it back
 * would be a cycle — and a cycle between the queue and the thing it queues is
 * the kind that survives review because both halves read naturally.
 *
 * @param departure What re-issues an envelope.
 * @param final Whether a failed departure is final.
 * @param unsent Whether an envelope must be dropped instead of sent.
 * @param underWay Whether a failed departure met the same write still running on the server.
 */
export function setDeparture(
  departure: Departure, final: IsFinal, unsent: Unsent = () => null, underWay: IsRunning = () => false,
): void {
  depart = departure;
  isFinal = final;
  isUnsent = unsent;
  isRunning = underWay;
}

/**
 * Asks for a run later: nothing else would, for what no event of the network announces. The soonest asked for wins,
 * and looks for what is left after it.
 *
 * @param milliseconds How long from now.
 */
function wakeIn(milliseconds: number): void {
  const at = Date.now() + milliseconds;
  if (at >= wakesAt) return;
  clearTimeout(waking);
  wakesAt = at;
  waking = setTimeout(() => {
    wakesAt = Infinity;
    void due().then(async (ready) => {
      pendingCount = ready.length;
      announce();
      await departAll();
      await wakeForKept();
    });
  }, milliseconds);
}

/** Asks for the next try of what waits, each one longer after the last. */
function tryLater(): void {
  wakeIn(RETRY_MS[Math.min(failedTries, RETRY_MS.length - 1)]);
}

/** Asks for the run that sends what a page now gone kept from a tap, once its time has passed; forgets what it undid. */
async function wakeForKept(): Promise<void> {
  const kept = await waiting();
  for (const [key, mark] of Object.entries(keptMarks())) {
    if (mark === "undone") await forget(key);
    if (mark === "undone" || !kept.some((envelope) => envelope.key === key)) markKept(key);
  }
  const times = kept.filter((envelope) => !keptHere.has(envelope.key))
    .map((envelope) => (envelope.notBefore ?? 0) - Date.now()).filter((left) => left > 0);
  if (times.length > 0) wakeIn(Math.min(...times) + 1);
}

/**
 * Sets what refreshes the reads an address belongs to. Called once, by the boot.
 *
 * It is injected for the same reason the departure is: the module that owns the
 * query cache imports THIS one, so importing it back would be a cycle.
 *
 * @param refresh Refreshes every read whose key is the given address.
 */
export function setRefresh(refresh: Refresh): void {
  refreshFor = refresh;
}

/**
 * Sets what is told once acts that waited have left by themselves, none waits any more, and what they came to was
 * said by nobody. Called once, by the boot. A run asked with « Envoyer maintenant » is said where it was asked.
 *
 * @param say What says it.
 */
export function setSayLeft(say: () => void): void {
  sayLeft = say;
}

/**
 * Sets what names the account in session, asked before anything departs. Called once, by the boot.
 *
 * @param ask Answers the account's id, and throws when nobody can say.
 */
export function setHolder(ask: () => Promise<string>): void {
  whoIsSignedIn = ask;
}

/**
 * Drops what another account left waiting on this device.
 *
 * A HELD WRITE OUTLIVES ITS SESSION — a tab closed, a session expired — and whoever signs in next would send it
 * in their own name. It is dropped and not said: it is the other person's act, and none of the reader's business.
 *
 * @throws What the server or the network answered, when nobody can say who is signed in: nothing departs then.
 */
async function forgetOthersWrites(): Promise<void> {
  if (whoIsSignedIn === null) return;
  if (!(await due()).some((envelope) => envelope.owner !== undefined)) return;
  const holder = await whoIsSignedIn();
  for (const envelope of await due()) {
    if (envelope.owner === undefined || envelope.owner === holder) continue;
    await forget(envelope.key);
    pendingCount = Math.max(0, pendingCount - 1);
    announce();
  }
}

/**
 * What a mutation that will never depart leaves behind, oldest first.
 *
 * A replay the layer REFUSES can never succeed, however many times it is sent:
 * the session expired, the item is already gone, the server said 409. Keeping
 * it in the queue jams every envelope behind it forever and leaves the
 * operator's optimistic write standing over an action the server rejected —
 * which is NE-DOIT-PAS-1, the defect this queue exists to prevent, arriving
 * from the other side. So it leaves the queue and lands here, where the
 * interface can say it happened.
 */
const refusedOnReplay: Envelope[] = [];

/**
 * The mutations that were refused when they were finally sent.
 *
 * @returns Them, oldest first. The caller decides what to say about it.
 */
export function refusedDepartures(): readonly Envelope[] {
  return refusedOnReplay;
}

/** Forgets the refusals and the writes not sent, once the operator has been told. */
export function clearRefusedDepartures(): void {
  refusedOnReplay.length = 0;
  unsentOnReplay.length = 0;
  announce();
}

/** A write dropped instead of sent, and the gesture it was, when the table knows its name. */
export type UnsentDeparture = { key: string; address: string; gesture?: string };

const unsentOnReplay: UnsentDeparture[] = [];

/**
 * The held writes dropped, not sent, because their operation is never held.
 *
 * @returns Them, oldest first. The notice says which gesture each was, once.
 */
export function unsentDepartures(): readonly UnsentDeparture[] {
  return unsentOnReplay;
}

/**
 * Sends everything that is waiting, oldest first.
 *
 * EXACTLY ONCE, AND WHERE EACH HALF OF THAT LIVES. An envelope is forgotten
 * only AFTER its request has answered, so a replay interrupted mid-flight
 * leaves it on disk and the next boot sends it again — at LEAST once, which is
 * all a client can promise on its own. The other half is the key the envelope
 * carries: the layer records the keys it has applied and answers a second
 * arrival with the first answer, so « at least once » on the wire is « exactly
 * once » in the data. A client that deleted first would promise at most once
 * and lose the operator's action to a dropped connection.
 *
 * ONE AT A TIME. Two departures at once would race on the same store and could
 * send one envelope twice before either had forgotten it — which the key would
 * absorb, but a queue that relies on the deduplicator for ordinary operation is
 * a queue with no ordering at all.
 *
 * ONE TAB AT A TIME TOO: the acts kept are the device's, and each of its tabs tries them. Two of them sent one act at
 * once, and both said its end.
 *
 * @param byHand Whether the reader asked for it, and is told there what came of it.
 * @returns When the run is over — the one under way, for a caller that asks during it: « Envoyer maintenant » is
 *     busy until then, whichever of the two sends its write.
 */
export function departAll(byHand = false): Promise<void> {
  if (!depart) return Promise.resolve();
  if (running !== null) {
    // Remembered, not dropped: whatever asked for this run has a reason the
    // run in progress may already have walked past.
    departureWanted = true;
    return running;
  }
  const send = depart;
  const locks = (globalThis.navigator as Navigator | undefined)?.locks as LockManager | undefined;
  const run = () => sendWaiting(send, byHand);
  // NOTHING WAITS, NOTHING IS LOCKED: a run is asked at each return of the connection.
  running = (locks === undefined || pendingCount === 0 ? run() : locks.request(SENDING_LOCK, run)).finally(() => {
    running = null;
    leaving = null;
    announce();
  });
  announce();
  return running;
}

/**
 * Whether a run is sending what waits, now.
 *
 * @returns True from the ask to the last answer.
 */
export function departing(): boolean {
  return running !== null;
}

/**
 * What stopped the last run with something still waiting.
 *
 * @returns The failure the departure was answered with, or what the network threw; undefined once a run got through.
 */
export function departureStoppedBy(): unknown {
  return pendingCount === 0 ? undefined : stoppedBy;
}

/**
 * One run: sends everything that waits, oldest first, and again while a run was asked for meanwhile.
 *
 * @param send What re-issues an envelope.
 * @param byHand Whether the reader asked for it.
 */
async function sendWaiting(send: Departure, byHand: boolean): Promise<void> {
  stoppedBy = undefined;
  let unsaid = 0;
  do {
    departureWanted = false;
    try {
      await forgetOthersWrites();
    } catch (failure) {
      stoppedBy = failure;
      failedTries += 1;
      tryLater();
      return;
    }
    for (const { key, path } of await due()) {
      // READ AGAIN: a departure before this one may have amended what it carries.
      const envelope = await inTurn(async () => {
        const found = (await due()).find((one) => one.key === key);
        leaving = found?.key ?? null;
        return found;
      });
      if (envelope === undefined) {
        // ANOTHER TAB SENT IT, or its reader took it back: what it changed is read again here too.
        refreshFor(path);
        continue;
      }
      // A DESTROYING WRITE LEAVES NOW OR NOT AT ALL, and this one did not: it is dropped, never
      // sent, and REMEMBERED, because a delete that silently vanished is the same defect, seen
      // from the other side, as one that silently ran days later.
      const unsent = isUnsent(envelope);
      if (unsent !== null) {
        // FORGOTTEN BEFORE IT IS SAID: the notice shows once, and a reload — or a crash between the
        // two — finds nothing left to say it about again.
        await forget(envelope.key);
        unsentOnReplay.push({ key: envelope.key, address: `${envelope.method} ${envelope.path}`, ...unsent });
        pendingCount = Math.max(0, pendingCount - 1);
        announce();
        continue;
      }
      try {
        if (!await send(envelope)) unsaid += 1;
        failedTries = 0;
      } catch (failure) {
        if (!isFinal(failure)) {
          // UNREACHABLE, OR AN ANSWER THAT WILL CHANGE — a 503 from a
          // restarting backend, a 429, a body that could not be read. The run
          // stops and the envelope stays: going on would send later envelopes
          // before an earlier one, and the operator's actions have an order
          // they were made in.
          departureWanted = false;
          stoppedBy = failure;
          // THE NETWORK IS THERE and the answer is on its way: no reconnection will ask for it.
          if (isRunning(failure)) wakeIn(RUNNING_RETRY_MS);
          else {
            failedTries += 1;
            tryLater();
          }
          return;
        }
        // FINAL — a 409, a 404, a 422. Sending it again produces the same
        // answer forever, so left in the queue it would jam every envelope
        // behind it and the interface would go on showing the operator's
        // action as applied. It leaves the queue, and it is REMEMBERED,
        // because a mutation that silently disappeared is the same defect as
        // one that silently stayed.
        refusedOnReplay.push(envelope);
      }
      await forget(envelope.key);
      pendingCount = Math.max(0, pendingCount - 1);
      // WHAT THE ENVELOPE CHANGED IS NOW STALE IN THE CACHE, and nothing else
      // will notice: the optimistic write died with the previous document.
      refreshFor(envelope.path);
      announce();
    }
    // Anything held DURING the run above is not in the snapshot it read.
  } while (departureWanted);
  // THE STORE IS WHAT KNOWS what still waits: another tab sends from it too.
  pendingCount = (await due()).length;
  if (unsaid > 0 && pendingCount === 0 && refusedOnReplay.length === 0 && !byHand) sayLeft();
}

/**
 * Installs the outbox: counts what survived the last run, and sends it.
 *
 * ON `online` AND ON THE RELAY'S RETURN, and by itself (`RETRY_MS`). The browser's `online`
 * event is what the platform offers and it is the cheap signal; it is also
 * famously optimistic — it fires for a network interface coming up, not for a
 * server becoming reachable — so a departure that fails leaves the queue
 * where it was, and is tried again a little later whatever is signalled.
 */
export function installOutbox(): void {
  void wakeForKept();
  void due().then((held) => {
    // RE-READ RATHER THAN ADJUSTED. An assignment erases a `holdBack` that
    // landed while this read was in flight; an addition strands the count when
    // an `online` edge in the same window has already drained what was read.
    // The store is the only thing that knows, so it is asked again — and the
    // count is set from a value that is current by construction.
    void due().then((stillHeld) => {
      pendingCount = stillHeld.length;
      announce();
    });
    // What was on disk when the application started is, by definition, a
    // mutation from a previous run that never departed.
    if (held.length) void departAll();
  });
  // `online` IS NOT ENOUGH ON ITS OWN, and this is the correction an adversarial
  // review returned. The browser fires it when the network INTERFACE comes up,
  // not when the server becomes reachable — and the failure this queue exists
  // for is most often the second: a backend restarting behind perfectly good
  // wifi. `navigator.onLine` never moves, so nothing departs until the next
  // full reload, which on an installed application kept open can be never.
  globalThis.addEventListener("online", () => void departAll());
}

/**
 * Sends what is waiting whenever the live connection comes back.
 *
 * SEPARATE FROM `installOutbox` because it needs the relay, and the outbox may
 * not import it: a queue that knew about a socket would be a queue with a
 * second subject. The boot wires the two together, which is what the boot is
 * for.
 *
 * @param subscribe The relay's own subscription.
 * @param condition Reads what the connection is doing.
 * @returns The unsubscribe.
 */
export function departOnReconnection(
  subscribe: (listener: () => void) => () => void,
  condition: () => { condition: string },
): () => void {
  let wasConnected = condition().condition === "connected";
  return subscribe(() => {
    const connected = condition().condition === "connected";
    // ON THE EDGE, not on the state: a subscription that fired on every read of
    // « connected » would ask for a departure on every event the relay
    // delivers.
    if (connected && !wasConnected) void departAll();
    wasConnected = connected;
  });
}

/**
 * Empties the outbox: a sign-out leaves nothing of the account that queued it.
 */
export async function forgetOutbox(): Promise<void> {
  // Also what `signOut` calls: a MUTATION that outlives a cookie is the same
  // finding as a cache that does, one artefact along. Queued offline by one
  // operator, it would otherwise depart under the next one's session.
  await forgetEverything();
  pendingCount = 0;
  failedTries = 0;
  clearTimeout(waking);
  wakesAt = Infinity;
  refusedOnReplay.length = 0;
  unsentOnReplay.length = 0;
  announce();
}
