// A step's reason, said in the interface's words (K8-G8).
//
// THE ENGINE SENDS A CODE AND ITS FACTS — a name, a count, a path inside the
// staging, an exception's class — and each code owns its sentence under
// `reasons` in the resources. A parameter that is itself a code (a check, a
// category) or a list is worded first, under the same name with « Said ».
import i18next from "i18next";

import type { Schemas } from "./contract-schemas";

type StepReason = Schemas["StepReason"];
type RunDetail = Schemas["RunDetail"];

/**
 * A disk's name, the same wherever it is named: a configured disk as its
 * configuration names it, the two volumes the pipeline works in by their words.
 *
 * @param id The disk's id.
 * @returns The name.
 */
export const diskName = (id: string): string =>
  i18next.t(`screens.system.disk.${id}`, { defaultValue: id });

/** The code whose three counts make one list of what was found. */
const SCRAPED = "step.scrape.scraped";

/** The code whose `cause` words the end of its sentence. */
const IDENTITY_UNVERIFIED = "step.dispatch.identity_unverified";

/** The parameters that name a code, and where its word lives. */
const NAMED: Record<string, string> = {
  check: "checks",
  checks: "checks",
  category: "reasons.category",
};

/**
 * One parameter's value, worded: a code by its word, a list joined.
 *
 * @param name The parameter's name.
 * @param value Its value.
 * @returns The words, or undefined when the value is said as it comes.
 */
function worded(name: string, value: StepReason["params"][string]): string | undefined {
  const where = NAMED[name];
  const word = (one: string) => (where === undefined ? one : i18next.t(`${where}.${one}`, { defaultValue: one }));
  if (Array.isArray(value)) return value.map(word).join(", ");
  return where === undefined ? undefined : word(String(value));
}

/**
 * What a scraped medium got, as one list.
 *
 * @param params The reason's counts: `nfo`, `artwork`, `episodes`.
 * @returns The list in words.
 */
function found(params: StepReason["params"]): string {
  const parts = [
    params.nfo ? i18next.t("reasons.found.nfo") : null,
    params.artwork ? i18next.t("reasons.found.artwork", { count: Number(params.artwork) }) : null,
    params.episodes ? i18next.t("reasons.found.episodes", { count: Number(params.episodes) }) : null,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(", ") : i18next.t("reasons.found.nothing");
}

/**
 * One reason, as a line.
 *
 * @param reason The code and its facts.
 * @returns The sentence; the code itself for one the interface has no word for.
 */
export function reasonInWords(reason: StepReason): string {
  const values: Record<string, unknown> = { ...reason.params };
  for (const [name, value] of Object.entries(reason.params)) {
    const said = worded(name, value);
    if (said !== undefined) values[`${name}Said`] = said;
  }
  if (reason.code === SCRAPED) values.found = found(reason.params);
  // A REASON STORED BEFORE ITS CAUSE EXISTED (or one this build does not know) says the plain fact, never a bare
  // placeholder.
  if (reason.code === IDENTITY_UNVERIFIED) {
    const cause = typeof reason.params.cause === "string" ? reason.params.cause : "";
    const known = cause !== "" && i18next.exists(`reasons.identityCause.${cause}`);
    values.causeSaid = i18next.t(`reasons.identityCause.${known ? cause : "unknown"}`);
  }
  // A DISK IS NAMED AS SYSTÈME NAMES IT, never by its id where it has a name.
  if (typeof reason.params.disk === "string") values.disk = diskName(reason.params.disk);
  if (Array.isArray(reason.params.disks)) values.disksSaid = reason.params.disks.map(diskName).join(", ");
  return i18next.t(`reasons.${reason.code}`, { ...values, defaultValue: reason.code });
}

// The refusal whose facts may name the failure's own reason, and the fact that names it (row 864).
const INGEST_REFUSED = "ingest_refused";
const REASON_CODE = "reasonCode";

/**
 * The failure's own reason a refused ingest recorded among its facts (row 864).
 *
 * @param params The passage's facts.
 * @returns The reason and its facts; undefined where none is named.
 */
function ownReason(params: RunDetail["errorParams"]): StepReason | undefined {
  const code = params?.[REASON_CODE];
  if (typeof code !== "string" || params == null) return undefined;
  const facts = Object.fromEntries(Object.entries(params).filter(([name]) => name !== REASON_CODE));
  return { code, params: facts } as StepReason;
}

/**
 * The failure a passage recorded, in the reader's words.
 *
 * A FAILURE THE ENGINE COMPOSED (a timeout) ARRIVES AS A CODE AND ITS FACTS, worded under
 * `screens.run.errors`; the English line it keeps in `error` is the log's, never shown beside it.
 * An exception's text is data and is shown as recorded.
 *
 * @param run The passage.
 * @returns The failure in words; `null` when the passage recorded none.
 */
export function runErrorInWords(run: Pick<RunDetail, "error" | "errorCode" | "errorParams">): string | null {
  // A DESTINATION A SANDBOX'S GUARD REFUSED (row 718) is said plainly: the `reason` beside it is the guard's raw line.
  if (run.errorCode === "dispatch_refused" && run.errorParams?.refusal === "outside_sandbox")
    return i18next.t("screens.run.dispatchOutsideSandbox");
  // A REFUSED INGEST NAMING ITS FAILURE'S OWN REASON (row 864) is said with that reason's sentence and facts.
  const own = run.errorCode === INGEST_REFUSED ? ownReason(run.errorParams) : undefined;
  if (own !== undefined) return reasonInWords(own);
  // A DISPATCH THAT SAID WHY (row 949) carries its step reason's code and facts beside the raw line: said as the
  // batch passage says it, never as « refusé (skipped) : Replace blocked… ».
  if (run.errorCode === "dispatch_refused" && typeof run.errorParams?.reasonCode === "string") {
    const { reasonCode, action: _action, reason: _reason, refusal: _refusal, ...facts } = run.errorParams;
    return reasonInWords({ code: String(reasonCode), params: facts } as StepReason);
  }
  if (run.errorCode) return i18next.t(`screens.run.errors.${run.errorCode}`, { ...run.errorParams });
  return run.error ?? null;
}
