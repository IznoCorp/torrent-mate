// A REFUSAL, SAID IN THE INTERFACE'S OWN WORDS — read from `fr.json` by the
// code the server refused with (X4; gap G-1). The wire carries no sentence the
// interface shows: `title` and `detail` are English, for logs; `code` is the
// closed reason and `params` the values its words name.
//
// A REFUSAL WITHOUT A CODE — an operation whose lot has not landed its codes
// yet, a proxy's 502 — falls back to the words the surface gives for its own
// act, never to the wire's text.
import i18next from "i18next";

import type { Schemas } from "./contract-schemas";

/** One closed refusal reason, in the contract's own names. */
export type RefusalCode = Schemas["RefusalCode"];

/** The refusal whose params carry a reason code of their own. */
const STILL_FAILING = "tracker.still_failing";

/** The refusal that names each setting it will not take, and why. */
const INVALID = "configuration.invalid";

/** The refusal of a file's correction, whose reason is the one its preview words. */
const CORRECTION = "library.correction_refused";

/**
 * The words' name for each rule of the server's validator that says the same thing to a reader. A rule absent here
 * is worded under its own code (`settings.invalidReasons`), and one worded nowhere by the refusal's own sentence.
 */
const SAME_WORDS: Readonly<Record<string, string>> = {
  int_type: "whole_number", int_parsing: "whole_number", int_from_float: "whole_number",
  float_type: "finite_number", float_parsing: "finite_number",
  bool_type: "yes_or_no", bool_parsing: "yes_or_no",
  literal_error: "not_offered", enum: "not_offered",
  string_too_short: "required", too_short: "required",
  extra_forbidden: "unknown_key",
};

/**
 * The reason of its own a refused configuration is said with, if it has one.
 *
 * @param params The refusal's `keys`, `codes` and `limits`.
 * @returns The sentence's key and the bound it names; `whole` when no setting is named; undefined otherwise.
 */
function invalidReason(params: Record<string, unknown>): { reason: string; limit: string } | undefined {
  const codes = Array.isArray(params.codes) ? params.codes.map(String) : [];
  const keys = Array.isArray(params.keys) ? params.keys : [];
  const limits = Array.isArray(params.limits) ? params.limits.map(String) : [];
  const words = codes.map((code) => SAME_WORDS[code] ?? code);
  const at = words.findIndex((word) => i18next.exists(`settings.invalidReasons.${word}`));
  if (at >= 0) return { reason: words[at], limit: limits[at] ?? "" };
  return keys.length > 0 && keys.every((key) => key === "") ? { reason: "whole", limit: "" } : undefined;
}

/** Where every code's words live in `fr.json`. */
const NAMESPACE = "refusals";

/**
 * The code a failed answer carries, if it carries one.
 *
 * @param body What the server answered — a problem body, or anything else.
 * @returns The code, or undefined.
 */
export function refusalCode(body: unknown): RefusalCode | undefined {
  if (typeof body !== "object" || body === null) return undefined;
  const code = (body as { code?: unknown }).code;
  return typeof code === "string" ? (code as RefusalCode) : undefined;
}

/**
 * The words one code is said with — the key every code owns in `fr.json`.
 *
 * @param code The code.
 * @returns Its translation key.
 */
export function refusalKey(code: RefusalCode): string {
  return `${NAMESPACE}.${code}`;
}

/** What a server failure that carries no code the interface knows is said with. */
const SERVER_FAILED = refusalKey("internal");

/** The first status by which a server says IT failed, whatever was asked. */
const SERVER_ERROR = 500;

/**
 * Whether a server broke down rather than refuse: a proxy's 502 was said « Ce réglage a été refusé » (played on dev,
 * 2026-12-26).
 *
 * @param body What the server answered.
 * @returns True for a status that says so.
 */
function brokeDown(body: unknown): boolean {
  const status = (body as { status?: unknown } | null | undefined)?.status;
  return typeof status === "number" && status >= SERVER_ERROR;
}

/**
 * Says why an episode file cannot be renamed.
 *
 * @param reason The reason, as the engine codes it.
 * @param name The file that bears a name already, when the engine names it.
 * @returns The sentence.
 */
export function correctionWords(reason: string, name?: unknown): string {
  const words = "screens.maintenance.offCatalogue";
  return reason === "name_taken" && typeof name === "string"
    ? i18next.t(`${words}.takenBy`, { name })
    : i18next.t(`${words}.block.${reason}`);
}

/**
 * Says why a request was refused.
 *
 * @param body What the server answered.
 * @param fallback The surface's own words for a refusal that carries no code
 *     the interface knows.
 * @returns The sentence to show.
 */
export function refusalWords(body: unknown, fallback: string): string {
  const code = refusalCode(body);
  if (code === undefined || !i18next.exists(refusalKey(code))) return i18next.t(brokeDown(body) ? SERVER_FAILED : fallback);
  const params = { ...(body as { params?: Record<string, string | number | string[]> }).params } as Record<string, unknown>;
  const invalid = code === INVALID ? invalidReason(params) : undefined;
  if (invalid !== undefined) return i18next.t(`settings.invalidReasons.${invalid.reason}`, { limit: invalid.limit });
  const reason = `screens.maintenance.offCatalogue.block.${String(params.reason)}`;
  if (code === CORRECTION && i18next.exists(reason)) return correctionWords(String(params.reason), params.name);
  // A PROBE'S REASON IS A CODE TOO, worded before the sentence takes it.
  if (code === STILL_FAILING && typeof params.reason === "string") {
    params.reasonSaid = i18next.t(`settings.trackerReasons.${params.reason}`, { defaultValue: params.reason });
  }
  return i18next.t(refusalKey(code), params);
}

/** The status of a write the engine refused for what it asked. */
const REFUSED_WRITE = 422;

/**
 * Says why a write failed: its code's words, else — for a refusal of what was
 * asked that carries none — the layer's own message, else the failure's.
 *
 * @param failure The status, the detail, the code and the params of the write.
 * @returns The sentence, or undefined when no server answered.
 */
export function writeRefusalWords(
  failure: { status: number; detail?: string; code?: unknown; params?: unknown },
): string | undefined {
  const code = refusalCode(failure);
  if (code === undefined && failure.status === REFUSED_WRITE) return failure.detail;
  return failureWords(failure);
}

/**
 * Says why a read failed, when a server answered it.
 *
 * @param failure What the read was refused with.
 * @returns The refusal's words — its code's, else a server failure's — or undefined when
 *     no server answered (a network error, a cancellation): the surface then says its own.
 */
export function failureWords(failure: unknown): string | undefined {
  if (typeof failure !== "object" || failure === null) return undefined;
  if (typeof (failure as { status?: unknown }).status !== "number") return undefined;
  return refusalWords(failure, SERVER_FAILED);
}
