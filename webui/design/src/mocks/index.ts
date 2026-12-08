// The seam: one network call site, and no service worker.
//
// WHY NOT A SERVICE WORKER. The oracle measures at first paint, and a worker's
// registration is asynchronous — a page can render once before the worker
// controls it, which is a race an oracle cannot be asked to absorb. The real
// service worker belongs to the offline lot, and two contending for one scope
// is an arbitration nobody should have to hold. The harness also reads a MANUAL
// static copy served by one host while the design host is another; a worker
// script would have to be served correctly at the root by both.
//
// WHAT IT COSTS, and it is recorded rather than glossed: the browser's own
// network stack is not exercised, so what a real request does with caching and
// redirects is not proved here. The seam is ONE module, and the switchover
// replaces its implementation rather than its call sites.
//
// A REQUEST THIS LAYER CANNOT ANSWER FAILS AND NAMES ITSELF — an unclaimed
// route, a foreign origin, a body it cannot read. Never a pass-through to the
// network, never a silent empty object, and never a rejected promise: a mock
// that answers something to everything hides a missing handler, and one that
// throws hides the reason.
//
// PASS-THROUGHS ON THE DESIGN HOST ALONE (Q1 = A): there, an operation the real
// v1 serves goes to it (`passthrough.ts`), the event stream is v1's own
// (`stream.ts` leaves the browser's `WebSocket` in place), and a foreign origin's
// request goes to that origin. In every other build the sentence above holds whole.
import { resolve, settled, type MockRoute } from "./router";
import { outcomeFor, resetScenario, scenario, setDefaultLatency, setOperationOutcome } from "./scenario";
import { mockSeeds, type MockSeeds } from "./mock-seeds";
import { answeredCalls, clearAnswered, recordAnswered } from "./answered";
import { mockDials, mockState, resetMockState, type MockDials } from "./state";
import { trackerDials, type TrackerDials } from "./trackers-state";
import { crossSeedDials, type CrossSeedDials } from "./cross-seed-state";
import { publicationDials, type PublicationDials } from "./publication-state";
import { ownSessionDials, type OwnSessionDials } from "./handlers/own-sessions";
import { installMockStream, resetStream, type StreamDriver } from "./stream";
import { routes } from "./handlers";
import { SERVER_BASE } from "../lib/server-base";
import { forgetChosenLanguages, identityDials, requestersOf, sessionEnded, signedInRights, type IdentityDials } from "./identity";
import { OWN_SCOPED, allowed, subjectOf } from "./operation-rights";
import { declaredRights } from "./declared-rights";
import { passesThrough, throughNetwork } from "./passthrough";

/** The signature this module replaces. */
type NetworkCall = typeof globalThis.fetch;


// Whether the seam is already in place. NOT the previous implementation: there
// is no uninstall, so keeping one would be a claim nothing honours.
let installed = false;
// The browser's own `fetch`, kept when the seam replaces it: the design host's
// pass-through is the one caller.
let network: NetworkCall = (...call) => globalThis.fetch(...call);
let inFlight = 0;
// Deliveries dispatched whose fan-out has not been issued yet. A SECOND
// COUNTER and not a second signal: `quiet()` is the one thing the oracle's
// settle reads, and a rule that had to await two signals would be a rule that
// can await the wrong one.
let delivering = 0;
// WHICH RESET A SETTLEMENT BELONGS TO. Flooring the decrements was the first
// repair and it trades one defect for another: `reset()` zeroes the counters
// while N requests are genuinely in flight, each lands and floors at zero, and
// once a NEW request is issued a stale one landing drives the count to zero and
// releases the waiters — so `quiet()` resolves over a request that is really
// running. A generation token settles it: a decrement from before the reset
// belongs to a world that no longer exists, and is ignored rather than clamped.
let generation = 0;
let becameQuiet: (() => void)[] = [];

// The statuses that carry NO body. Building a response with one throws, so a
// scenario asking a DELETE to answer 204 — the obvious thing to ask of a
// DELETE — would make the request reject instead of answering.
// The status of a call the account's rights refuse.
const FORBIDDEN = 403;
const UNAUTHORIZED = 401;
// The operations a session that has ended may still ask: the doors in and out, and the public health read.
const DOORS: ReadonlySet<string> = new Set(["signIn", "startPlexSignIn", "signInWithPlex", "signOut", "readVersion", "readHealth"]);

const BODILESS_STATUSES = new Set([204, 205, 304]);

/**
 * Reads what a request is asking for, whatever shape it was written in.
 *
 * A REQUEST OBJECT IS THE NORMAL SHAPE for anything that builds a request
 * before dispatching it — an interceptor, a retry wrapper, most typed clients —
 * and reading the method off the options alone turned every one of those into a
 * GET, and then into a 404.
 *
 * @param input What was passed as the first argument.
 * @param options What was passed as the second, if anything.
 * @returns The address, the method, and the raw body.
 */
function asked(
  input: RequestInfo | URL,
  options?: RequestInit,
): { href: string; method: string; body: BodyInit | null | undefined; key: string | null } {
  // READ THROUGH `Headers`, never off the object literal. A caller may pass an
  // array of pairs or a `Headers` instance, and a layer that only understood
  // one shape would silently see no key at all — which reads as « never sent
  // before » and would turn the deduplicator off for that caller alone.
  const key = new Headers(options?.headers ?? {}).get("idempotency-key");
  if (typeof input === "string") {
    return { href: input, method: options?.method ?? "GET", body: options?.body, key };
  }
  if (input instanceof URL) {
    return { href: input.href, method: options?.method ?? "GET", body: options?.body, key };
  }
  return { href: input.url, method: options?.method ?? input.method, body: options?.body, key };
}

// WHETHER THE NETWORK IS THERE AT ALL, which is a different question from
// whether the server refuses. A scenario can already ask for any status; a
// status is a DECISION the layer made and a surface must show it. This is the
// other case: nothing answers, the request rejects the way a real one does, and
// the mutation has neither succeeded nor failed. Nothing else in the layer can
// express that, and P8 is entirely about it.
let networkIsDown = false;

// THE KEYS THIS LAYER HAS APPLIED, and the answer each produced.
//
// « Exactly once » is a property of the DATA, not of the wire: a client can
// only promise at least once, because a request whose answer is lost is
// indistinguishable from one that never arrived. What makes it exactly once is
// this — a second arrival of a key already applied replays the first answer and
// changes nothing.
const applied = new Map<string, { status: number; payload: unknown; arrivals: number }>();

/**
 * Answers one request from the routing table.
 *
 * @param input What was asked for.
 * @param options The request options.
 * @returns The response the contract declares for it, or a named failure.
 */
async function answer(input: RequestInfo | URL, options?: RequestInit): Promise<Response> {
  const request = asked(input, options);
  if (networkIsDown) {
    // THE SHAPE A REAL OUTAGE HAS. `fetch` rejects with a TypeError when it
    // cannot reach a host; it does not resolve with a status. A layer that
    // answered 503 here would be testing a server that says no, which the
    // scenario dial already covers and which a surface must handle in the
    // opposite way.
    throw new TypeError("Failed to fetch");
  }
  const address = new URL(request.href, globalThis.location.origin);
  if (address.origin !== globalThis.location.origin) {
    // THE DESIGN HOST'S OWN FOREIGN CALLS ARE FIREBASE'S, made by the real push channel it runs
    // (`pushChannel`); what else may leave the page is the Content-Security-Policy's to refuse.
    if (__DESIGN_HOST__) return network(input, options);
    // Matching a foreign address on its PATH alone would have this layer answer
    // for a server it knows nothing about, and would hide a call that was never
    // meant to come here at all.
    return problem(
      502,
      "a foreign origin",
      `${address.origin} is not this application's own origin, and the mock layer answers ` +
        "only for it",
    );
  }
  const method = request.method.toUpperCase();
  // THE TABLE IS KEYED BY THE CONTRACT'S PATHS, which are relative to its
  // server URL: an address outside that base is no operation of the contract.
  const contractPath = address.pathname.startsWith(`${SERVER_BASE}/`)
    ? address.pathname.slice(SERVER_BASE.length)
    : null;
  const found = contractPath === null ? null : resolve(routes(), method, contractPath);
  if (found === null) {
    return problem(
      404,
      "no mock route",
      `${method} ${address.pathname} is not an operation the maquette's contract declares`,
    );
  }
  // THE REAL SERVER FIRST, for what it serves — before a replay, a cut session,
  // the rights guard or a scenario: the server judges its own operations.
  if (__DESIGN_HOST__ && passesThrough(found.route.operationId)) {
    return throughNetwork(network, { operationId: found.route.operationId, method, path: address.pathname }, input, options);
  }

  // ALREADY APPLIED — BEFORE the scenario's injected failure is consulted. A key
  // the layer has already acted on gets the answer it gave, whatever a scenario
  // has since armed: replaying an applied key is not a new attempt at the
  // operation, it is the same one arriving twice.
  const seenBefore = request.key === null ? undefined : applied.get(request.key);
  if (seenBefore) {
    seenBefore.arrivals += 1;
    return json(seenBefore.status, seenBefore.payload);
  }
  // A SESSION A CUT ENDED IS NO SESSION (the operator, 2026-10-04; Q4 = A):
  // every operation but the doors in answers 401 `auth.required`, and the
  // frame lands on the sign-in gate.
  if (sessionEnded() && !DOORS.has(found.route.operationId)) {
    recordAnswered({ operationId: found.route.operationId, method, path: address.pathname, status: UNAUTHORIZED });
    return json(UNAUTHORIZED, {
      status: UNAUTHORIZED,
      title: "no session",
      detail: "this account's sessions were ended when its access was cut",
      code: "auth.required",
    });
  }
  // THE ONE GUARD OF § 17's REFUSAL SIDE: the operation's right — the
  // contract's `x-rights` — against the signed-in account's, through the SAME
  // model the surfaces offer by. It answers before the scenario does, and is
  // recorded, so a forced call reads as the 403 it was.
  const asks = declaredRights(found.route.operationId);
  const rights = signedInRights();
  const foreign = OWN_SCOPED.has(found.route.operationId) && !rights.holds("acquisition.pilot.any")
    && !requestersOf(subjectOf(found.parameters, address.searchParams)).some((one) => one.id === rights.id);
  if (!allowed(asks, rights.holdsAny) || foreign) {
    recordAnswered({ operationId: found.route.operationId, method, path: address.pathname, status: FORBIDDEN });
    return problem(
      FORBIDDEN,
      "a right this account does not hold",
      `${found.route.operationId} asks for ${String(asks)}`,
    );
  }
  const outcome = outcomeFor(found.route.operationId);
  // WHAT WAS ASKED FOR, RECORDED — `mocks/answered.ts` says why a rule cannot
  // read this off the network. It REUSES the outcome above rather than asking
  // for it again, and that is not tidiness: `outcomeFor` COUNTS the call it
  // answers, so asking twice would make every scenario set to fail on the
  // second call fail on the first.
  recordAnswered({
    operationId: found.route.operationId,
    method: request.method.toUpperCase(),
    path: address.pathname,
    status: outcome.status,
  });
  if (outcome.latencyMilliseconds > 0) {
    await new Promise((settle) => {
      globalThis.setTimeout(settle, outcome.latencyMilliseconds);
    });
  }
  if (outcome.status >= 400) {
    return problem(
      outcome.status,
      "the scenario asked for this to fail",
      `${found.route.operationId} is set to answer ${outcome.status}`,
    );
  }

  let body: unknown;
  if (request.body !== undefined && request.body !== null) {
    if (typeof request.body !== "string") {
      return problem(
        415,
        "a body this layer cannot read",
        "the mock layer reads a JSON string body, so a form, a blob or a stream reaches no " +
          "handler — and answering 200 over one would report a mutation that never happened",
      );
    }
    try {
      body = JSON.parse(request.body);
    } catch {
      return problem(
        400,
        "a body that is not JSON",
        `${found.route.operationId} was sent a body that does not parse`,
      );
    }
  }
  const { status, payload } = settled(outcome.status, found.route.handle({
    path: address.pathname,
    parameters: found.parameters,
    query: address.searchParams,
    body,
  }));
  // Only a MUTATION is recorded. A read carries no key in this application, and
  // recording reads would make the map grow without bound and would answer a
  // refetch with a stale body — a cache nobody asked for, inside the layer that
  // exists to be predictable.
  if (request.key !== null && request.method.toUpperCase() !== "GET") {
    applied.set(request.key, { status, payload, arrivals: 1 });
  }
  return json(status, payload);
}

/**
 * Builds a JSON response.
 *
 * @param status The status.
 * @param payload What it carries.
 * @returns The response.
 */
function json(status: number, payload: unknown): Response {
  const carries = !BODILESS_STATUSES.has(status);
  return new Response(carries ? JSON.stringify(payload) : null, {
    status,
    headers: carries ? { "content-type": "application/json" } : {},
  });
}

/**
 * Builds a failure that says what really went wrong.
 *
 * An error carries its real reason, never a bare code — the constitution's rule
 * applies to a mock as much as to the engine.
 *
 * @param status The status.
 * @param title What went wrong, in one line.
 * @param detail The real reason.
 * @returns The response.
 */
function problem(status: number, title: string, detail: string): Response {
  return json(status, { status, title, detail });
}

/**
 * Releases whatever is waiting on the quiet signal, one task later.
 *
 * A MACROTASK, AND THAT IS THE WHOLE OF IT. Waiters released inside the
 * settlement run BEFORE the application's own continuation on the same request,
 * so a waterfall — read, render, read again — reports quiet in the gap between
 * the two, while the second request has not been issued. One task's delay puts
 * the application's continuation first, so a request it is about to make is
 * already counted.
 */
function releaseWaiters(): void {
  globalThis.setTimeout(() => {
    if (inFlight !== 0 || delivering !== 0) return;
    const waiting = becameQuiet;
    becameQuiet = [];
    for (const settle of waiting) settle();
  }, 0);
}

/** Installs the seam. The page makes its network calls exactly as it did. */
export function installMockNetwork(): void {
  if (installed) return;
  installed = true;
  network = globalThis.fetch.bind(globalThis);
  globalThis.fetch = ((input: RequestInfo | URL, options?: RequestInit) => {
    const issued = generation;
    inFlight += 1;
    return answer(input, options).finally(() => {
      // A SETTLEMENT FROM BEFORE THE RESET IS NOT THIS WORLD'S. Decrementing it
      // would take the count below zero — where `quiet()` never resolves again —
      // and flooring it would leave the count short, so a later stale landing
      // releases the waiters over a request that is really in flight. Ignored.
      if (issued !== generation) return;
      inFlight -= 1;
      if (inFlight === 0) releaseWaiters();
    });
  }) as NetworkCall;

  // THE DRIVING SURFACE. The harness and the oracle reach the layer through
  // this and through nothing else — the same arrangement the named-state driver
  // and the reference object already use, for the same reason: a measurement
  // that has to reach inside a module is a measurement coupled to how the
  // module is built.
  // THE STREAM IS INSTALLED WITH THE SEAM, not beside it. Both are the network
  // as far as the application is concerned, and a layer that lifted out in two
  // halves would leave a page with a socket and no requests.
  const stream = installMockStream({
    began: () => {
      delivering += 1;
    },
    ended: () => {
      delivering -= 1;
      if (inFlight === 0 && delivering === 0) releaseWaiters();
    },
  });

  window.__mocks = mockLayer = {
    ...mockSeeds,
    routes: () => routes().map((route) => `${route.method} ${route.template}`),
    answered: answeredCalls,
    stream,
    scenario,
    outcomeFor,
    setOperationOutcome,
    setDefaultLatency,
    reset: () => {
      resetScenario();
      forgetChosenLanguages();
      resetMockState();
      resetStream();
      clearAnswered();
      networkIsDown = false;
      applied.clear();
      // AND THE COUNTERS, under a new generation. `reset()` used to leave them
      // exactly as they were, so a desynchronised page had no way back and
      // `quiet()` never resolved again. Zeroing them alone was worse: a request
      // still in flight would decrement past zero. The generation makes every
      // settlement still owed belong to a world that has ended.
      generation += 1;
      inFlight = 0;
      delivering = 0;
      const stranded = becameQuiet;
      becameQuiet = [];
      for (const settle of stranded) settle();
    },
    setLibraryDatabaseAvailable: (available: boolean) => {
      mockState().libraryDatabaseAvailable = available;
    },
    // WHETHER A CONFIGURATION FILE HAS MOVED UNDER THE EDITOR. The contract's
    // `updateConfigurationFile` answers `{ restartRequired, conflict }`, and
    // the second field had no reader anywhere until the settings panel moved into
    // its feature — a dial rather than a scenario, because it is a property of the
    // FILE and not of the request.
    setConfigurationConflict: (moved: boolean) => {
      mockState().conflict = moved;
    },
    // WHETHER A RESTART IS OWED. It became a fact of the LAYER at B-343 — it
    // was a boolean on the engine's `SETTINGS_STATE`, which nothing
    // re-rendered — so the named state that stands for « a restart is waiting »
    // has to raise it here, where the banner reads it.
    setRestartRequired: (owed: boolean) => {
      mockState().restartRequired = owed;
    },
    // WHAT THE MACHINE IS, as opposed to how an operation answers.
    ...mockDials,
    ...trackerDials,
    ...identityDials,
    ...crossSeedDials,
    ...publicationDials,
    ...ownSessionDials,
    setOffline: (down: boolean) => {
      networkIsDown = down;
    },
    isOffline: () => networkIsDown,
    // What each key changed, and how many times it arrived. The pair is what
    // makes « exactly once » readable rather than asserted.
    arrivalsByKey: () =>
      Object.fromEntries([...applied].map(([key, seen]) => [key, seen.arrivals])),
    inFlight: () => inFlight + delivering,
    quiet: () =>
      inFlight === 0 && delivering === 0
        ? Promise.resolve()
        : new Promise<void>((settle) => {
            becameQuiet.push(settle);
          }),
  };
}

declare global {
  interface Window {
    /**
     * The mock layer's driving surface, present only when the layer is built
     * in. Optional, so a document served without it fails visibly at the call
     * site rather than here.
     */
    __mocks?: MockSeeds & MockDials & TrackerDials & IdentityDials & CrossSeedDials & PublicationDials & OwnSessionDials & {
      routes: () => string[];
      /**
       * Every call this layer answered, in order.
       *
       * The layer replaces `globalThis.fetch`, so a mocked call reaches no
       * network and the browser's own request events never fire for one. A
       * rule asking « was this operation CALLED » reads it here.
       */
      answered: () => { operationId: string; method: string; path: string;
                        status: number }[];
      /** The event stream's driving surface — emit, drop, refuse, replay. */
      stream: StreamDriver;
      scenario: typeof scenario;
      outcomeFor: typeof outcomeFor;
      setOperationOutcome: typeof setOperationOutcome;
      setDefaultLatency: typeof setDefaultLatency;
      /** Whether the network answers at all — P8's dial, not a status. */
      setOffline: (down: boolean) => void;
      isOffline: () => boolean;
      /** Whether the library database answers — false makes ownership null. */
      setLibraryDatabaseAvailable: (available: boolean) => void;
      /** Whether a configuration file has moved under the editor (B-299). */
      setConfigurationConflict: (moved: boolean) => void;
      /** Whether a restart is owed — the layer's fact since B-343. */
      setRestartRequired: (owed: boolean) => void;
      /** How many times each idempotency key arrived at the layer. */
      arrivalsByKey: () => Record<string, number>;
      reset: () => void;
      /** Requests in flight PLUS deliveries whose fan-out is not yet issued. */
      inFlight: () => number;
      quiet: () => Promise<void>;
    };
  }

  /**
   * Whether the mock layer is built in. Replaced at build time, so a false
   * value makes its call site dead code and the bundler drops this module — and
   * its seeds — from the output.
   */
  const __MOCKS_BUILT_IN__: boolean;
}

/** The mock layer's driving surface, once installed — what `app/` imports rather than reading `window.__mocks`. */
export let mockLayer: Window["__mocks"];

export type { MockRoute };
