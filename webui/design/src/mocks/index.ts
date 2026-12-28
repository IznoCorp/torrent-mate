// The mock layer's seam: one network call site, and no service worker.
//
// WHO RUNS IT. tm-design, for an operation the server does not serve yet; `npm run dev`; and the
// unit tests, which ask its handlers. The product is built without it.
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
import { resolve, settled } from "./router";
import { declaredSuccessStatus } from "./declared-status";
import { installMockStream } from "./stream";
import { routes } from "./handlers";
import { SERVER_BASE } from "../lib/server-base";
import { requestersOf, sessionEnded, signedInRights } from "./identity";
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

// The status of a call the account's rights refuse.
const FORBIDDEN = 403;
const UNAUTHORIZED = 401;
// The operations a session that has ended may still ask: the doors in and out, and the public health read.
const DOORS: ReadonlySet<string> = new Set(["signIn", "startPlexSignIn", "signInWithPlex", "signOut", "readVersion", "readHealth"]);

// The statuses that carry NO body. Building a response with one throws, so a
// DELETE answering 204 would reject instead of answering.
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

// THE KEYS THIS LAYER HAS APPLIED, and the answer each produced.
//
// « Exactly once » is a property of the DATA, not of the wire: a client can
// only promise at least once, because a request whose answer is lost is
// indistinguishable from one that never arrived. What makes it exactly once is
// this — a second arrival of a key already applied replays the first answer and
// changes nothing.
const applied = new Map<string, { status: number; payload: unknown }>();

/**
 * Answers one request from the routing table.
 *
 * @param input What was asked for.
 * @param options The request options.
 * @returns The response the contract declares for it, or a named failure.
 */
async function answer(input: RequestInfo | URL, options?: RequestInit): Promise<Response> {
  const request = asked(input, options);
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
  // THE REAL SERVER FIRST, for what it serves — before a replay, a cut session
  // or the rights guard: the server judges its own operations.
  if (__DESIGN_HOST__ && passesThrough(found.route.operationId)) {
    return throughNetwork(network, found.route.operationId, input, options);
  }

  // ALREADY APPLIED: a key the layer has acted on gets the answer it gave — the same attempt arriving twice.
  const seenBefore = request.key === null ? undefined : applied.get(request.key);
  if (seenBefore) return json(seenBefore.status, seenBefore.payload);
  // A SESSION A CUT ENDED IS NO SESSION (the operator, 2026-10-04; Q4 = A):
  // every operation but the doors in answers 401 `auth.required`, and the
  // frame lands on the sign-in gate.
  if (sessionEnded() && !DOORS.has(found.route.operationId)) {
    return json(UNAUTHORIZED, {
      status: UNAUTHORIZED,
      title: "no session",
      detail: "this account's sessions were ended when its access was cut",
      code: "auth.required",
    });
  }
  // THE ONE GUARD OF § 17's REFUSAL SIDE: the operation's right — the
  // contract's `x-rights` — against the signed-in account's, through the SAME
  // model the surfaces offer by.
  const asks = declaredRights(found.route.operationId);
  const rights = signedInRights();
  const foreign = OWN_SCOPED.has(found.route.operationId) && !rights.holds("acquisition.pilot.any")
    && !requestersOf(subjectOf(found.parameters, address.searchParams)).some((one) => one.id === rights.id);
  if (!allowed(asks, rights.holdsAny) || foreign) {
    return problem(
      FORBIDDEN,
      "a right this account does not hold",
      `${found.route.operationId} asks for ${String(asks)}`,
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
  const { status, payload } = settled(declaredSuccessStatus(found.route.operationId), found.route.handle({
    path: address.pathname,
    parameters: found.parameters,
    query: address.searchParams,
    body,
  }));
  // Only a MUTATION is recorded. A read carries no key in this application, and
  // recording reads would make the map grow without bound and would answer a
  // refetch with a stale body — a cache nobody asked for, inside the layer that
  // exists to be predictable.
  if (request.key !== null && method !== "GET") {
    applied.set(request.key, { status, payload });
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

/** Installs the seam. The page makes its network calls exactly as it did. */
export function installMockNetwork(): void {
  if (installed) return;
  installed = true;
  network = globalThis.fetch.bind(globalThis);
  globalThis.fetch = ((input: RequestInfo | URL, options?: RequestInit) => answer(input, options)) as NetworkCall;
  // THE STREAM IS INSTALLED WITH THE SEAM: both are the network as far as the application is
  // concerned, and one without the other would leave a page with a socket and no requests.
  installMockStream();
}

declare global {
  /**
   * Whether the mock layer is built in. Replaced at build time, so a false
   * value makes its call site dead code and the bundler drops this module — and
   * its seeds — from the output.
   */
  const __MOCKS_BUILT_IN__: boolean;
}
