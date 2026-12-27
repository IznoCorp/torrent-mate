// Matching a request to the operation the contract declares for it.
//
// The table is keyed by the contract's own path templates —
// `/media/{provider}/{providerId}` — so a route this layer answers and a
// route the contract declares cannot drift apart without a guard seeing it.
import { setLastStatus } from "./answered.ts";
import type { components } from "../contract/types";

type RefusalCode = components["schemas"]["RefusalCode"];

/** One request, as a handler receives it. */
export type MockRequest = {
  /** The path, without its query. */
  path: string;
  /** The values the path template captured, by name. */
  parameters: Record<string, string>;
  /** The query, already parsed. */
  query: URLSearchParams;
  /** The parsed body, or undefined when there was none. */
  body: unknown;
};

/** What a handler answers with: a payload, or a refusal made by `refused`. */
export type MockAnswer = unknown;

// THE MARK A REFUSAL CARRIES, so no payload a handler returns can be mistaken
// for one — a seed with a `status` field is data, not a decision.
const REFUSAL = Symbol("refusal");

/** The closed reason a refusal carries (gap G-1), and the values its words name. */
type Coded = { code: RefusalCode; params?: Record<string, string | number | string[]> };

/** A handler's own refusal: the status it chose, the reason it gives, and its code when it has one. */
export type Refusal = { [REFUSAL]: true; status: number; detail: string; coded?: Coded };

/**
 * A handler's refusal to answer, with the status the contract declares for it.
 *
 * A HANDLER DECIDES SOME STATUSES ITSELF. A scenario arms a failure from
 * outside; « no run carries that identifier » is known only once the handler
 * has looked, and answering `null` with a 200 in its place would tell the
 * interface the passage exists and is empty.
 *
 * THE CODE IS WHAT THE INTERFACE READS (X4; gap G-1): `detail` is English, for
 * logs, and a surface says the code in `fr.json`'s words.
 *
 * @param status The status, one the operation declares.
 * @param detail Why, in the problem body's own words.
 * @param code The closed reason, when the operation's lot has landed its codes.
 * @param params The values the code's words name.
 * @returns The refusal, for the layer to answer with.
 */
export function refused(
  status: number,
  detail: string,
  code?: RefusalCode,
  params?: Record<string, string | number | string[]>,
): Refusal {
  return { [REFUSAL]: true, status, detail, ...(code ? { coded: { code, ...(params ? { params } : {}) } } : {}) };
}

// THE MARK OF A SUCCESS WHOSE STATUS THE HANDLER CHOSE — one the operation
// declares beside its first, as `signInWithPlex`'s 202 « not claimed yet ».
const CHOSEN = Symbol("chosen");

/** A handler's own success status, and its payload. */
export type Chosen = { [CHOSEN]: true; status: number; payload: unknown };

/**
 * A success answered with a status the handler chose, one the operation declares.
 *
 * @param status The status.
 * @param payload The body.
 * @returns The answer, for the layer to send.
 */
export function answeredWith(status: number, payload: unknown): Chosen {
  return { [CHOSEN]: true, status, payload };
}

/**
 * What one handler's answer comes to on the wire.
 *
 * AND THE RECORD SAYS THE SAME: a call recorded as 200 and answered 404 is the
 * one disagreement `answered()` exists to make impossible.
 *
 * @param status The status the scenario settled on before the handler ran.
 * @param answer What the handler returned.
 * @returns The status and the body to send.
 */
export function settled(status: number, answer: MockAnswer): { status: number; payload: unknown } {
  if (typeof answer === "object" && answer !== null && CHOSEN in answer) {
    const chosen = answer as Chosen;
    setLastStatus(chosen.status);
    return { status: chosen.status, payload: chosen.payload };
  }
  if (typeof answer !== "object" || answer === null || !(REFUSAL in answer)) {
    return { status, payload: answer };
  }
  const refusal = answer as Refusal;
  setLastStatus(refusal.status);
  return {
    status: refusal.status,
    payload: { status: refusal.status, title: "refused by the handler", detail: refusal.detail, ...refusal.coded },
  };
}

/** One operation this layer answers. */
export type MockRoute = {
  /** The contract's own operationId — the key the scenario names it by. */
  operationId: string;
  /** The method, upper case. */
  method: string;
  /** The contract's path template. */
  template: string;
  /** What it answers. */
  handle: (request: MockRequest) => MockAnswer;
};

/**
 * Matches one path against one template, capturing its parameters.
 *
 * @param template The contract's path template.
 * @param path The path a request asked for.
 * @returns The captured parameters, or null when they are different routes.
 */
export function match(
  template: string,
  path: string,
): Record<string, string> | null {
  const wanted = template.split("/");
  const asked = path.split("/");
  if (wanted.length !== asked.length) return null;
  const parameters: Record<string, string> = {};
  for (let index = 0; index < wanted.length; index += 1) {
    const segment = wanted[index];
    if (segment.startsWith("{") && segment.endsWith("}")) {
      parameters[segment.slice(1, -1)] = decoded(asked[index]);
      continue;
    }
    if (segment !== asked[index]) return null;
  }
  return parameters;
}

/**
 * Decodes one path segment, and never throws on one it cannot.
 *
 * `decodeURIComponent` raises on a malformed escape, and this runs for EVERY
 * route of matching length before it is known which one wins — so one bad
 * segment would reject the whole request rather than answering a named failure.
 * This layer keys follows, staging cards and decisions by TITLE, and the seeded
 * titles already contain a per-cent sign.
 *
 * @param segment The raw segment.
 * @returns The decoded segment, or the raw one when it cannot be decoded.
 */
function decoded(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/**
 * Finds the route that answers one request.
 *
 * A LITERAL SEGMENT WINS OVER A PARAMETER, which for two routes of equal length
 * is the same as « fewer captured parameters wins ». Where even that ties, the
 * table is AMBIGUOUS and this throws rather than picking: two routes matching
 * one address equally well is a defect in the table, and answering from
 * whichever happened to be declared first is a table nobody can reorder safely.
 *
 * @param routes Every route the layer answers.
 * @param method The method asked for.
 * @param path The path asked for.
 * @returns The route and its captured parameters, or null.
 */
export function resolve(
  routes: MockRoute[],
  method: string,
  path: string,
): { route: MockRoute; parameters: Record<string, string> } | null {
  const candidates: { route: MockRoute; parameters: Record<string, string> }[] = [];
  for (const route of routes) {
    if (route.method !== method) continue;
    const parameters = match(route.template, path);
    if (parameters !== null) candidates.push({ route, parameters });
  }
  if (candidates.length === 0) return null;
  candidates.sort(
    (left, right) =>
      Object.keys(left.parameters).length - Object.keys(right.parameters).length,
  );
  if (
    candidates.length > 1 &&
    Object.keys(candidates[0].parameters).length ===
      Object.keys(candidates[1].parameters).length
  ) {
    throw new Error(
      `the route table is ambiguous for ${method} ${path}: ` +
        `${candidates[0].route.template} and ${candidates[1].route.template} match it ` +
        "equally well",
    );
  }
  return candidates[0];
}
