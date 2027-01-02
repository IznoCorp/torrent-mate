// W-2: a run's error is a code, and the interface words it in the reader's language.
//
// A failure the engine composed (a queue timeout, a requeue timeout, a step timeout) arrives as
// `errorCode` with its facts in `errorParams`; the English line that stays in `error` is the
// log's and is never drawn beside it. An exception's text arrives in `error` alone and is drawn
// as recorded. Each leg reads the rendered failure against the catalogue's own words, in both
// languages, so a code with no words, or words in the wrong language, fails here and not on a
// reader's screen.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import "../../i18n";
import { speak } from "../../i18n";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import type { Schemas } from "../../lib/contract-schemas";
import { RunBody } from "./run-screen";

type Run = Schemas["RunDetail"];
type Code = NonNullable<Run["errorCode"]>;

/** The health check's code: worded from its findings, one sentence each, in a suite of its own below. */
const HEALTH = "health_anomalies";

/** The nightly check's code: a report, no failure, said by its own suite (`coherence-report.test.ts`). */
const REPORT = "coherence_checked";

/** Every code of the contract's closed set: a code added there and missing here fails the typecheck. */
const CODES: Record<Exclude<Code, typeof HEALTH | typeof REPORT>, Record<string, string | number>> = {
  queue_timeout: { seconds: 1800 },
  requeue_timeout: { seconds: 1800 },
  step_timeout: { step: "library-gc --older-than-days 30", seconds: 600 },
  nfo_no_id: { folder: "Metropolis (1927)" },
  no_filed_folder: {},
  no_torrent_client: {},
  torrent_not_completed: { hash: "a".repeat(40) },
  ingest_refused: { kind: "failed", reason: "copy failed" },
  sort_refused: { status: "error", detail: "disk read failed" },
  clean_failed: { problems: "step.enforce.sanitize_failed" },
  scrape_failed: { error: "TMDB down" },
  provider_key_refused: { provider: "tmdb" },
  library_folder_taken: { folder: "Heat (1995)" },
  question_unwritten: {},
  folder_lost: { folder: "Heat (1995)" },
  not_a_medium: { name: "Rally Masters", directory: "098-AUTRES", movies: "001-MOVIES", shows: "002-TVSHOWS" },
  enforce_failed: { problems: "step.enforce.sanitize_failed" },
  verify_blocked: { status: "blocked", checks: "no_empty_dirs" },
  verify_blocked_at_dispatch: { status: "blocked", checks: "no_empty_dirs" },
  dispatch_refused: { action: "skipped", reason: "disk full" },
  no_medium: {},
  job_failed: { code: 1 },
  config_invalid: {},
  engine_error: {},
  search_inconclusive: {},
  follow_not_active: {},
  release_gone: {},
  release_not_taken: {},
  release_already_chosen: {},
  torrent_category_missing: { category: "tm-play" },
  torrent_category_misplaced: { category: "tm-play" },
  torrent_client_unread: {},
  library_unread: {},
};

/** The codes whose engine text is kept as a detail under their words. */
const DETAILED: Code[] = [
  "config_invalid", "engine_error", HEALTH, "ingest_refused", "sort_refused", "clean_failed", "scrape_failed",
  "enforce_failed", "verify_blocked", "verify_blocked_at_dispatch", "dispatch_refused", "torrent_not_completed",
];

/** The facts that are the engine's own codes, said in words: what each catalogue calls them. */
const SAID = (catalogue: typeof FR | typeof EN): Record<string, string> => ({
  "library-gc --older-than-days 30": catalogue.screens.maintenance.actions["library-gc"].title,
  no_empty_dirs: catalogue.checks.no_empty_dirs,
});

/** The technical detail the passage's screen draws under the failure, as text. */
const detailOf = (extra: Partial<Run>): string | undefined =>
  renderToStaticMarkup(createElement(RunBody, { run: run(extra) }))
    .match(/data-part="run\/error-detail"[^>]*>(.*?)<\/pre>/s)?.[1];

const LOG_LINE = "Timed out: an English line of the log";

const run = (extra: Partial<Run>): Run => ({
  runUid: "a", trigger: "web", dryRun: false, startedAt: "2026-07-14T10:01:00+00:00", endedAt: null,
  outcome: "error", durationS: 1, kind: "maintenance", command: "library-gc", steps: [], error: null,
  optionsJson: null, outputTail: null, ...extra,
});

/** The failure the passage's screen draws, as text (the markup's apostrophe, read back). */
const failureOf = (extra: Partial<Run>): string | undefined =>
  renderToStaticMarkup(createElement(RunBody, { run: run(extra) }))
    .match(/data-part="run\/error">(.*?)<\/p>/)?.[1]
    ?.replaceAll("&#x27;", "'");

afterEach(() => speak("fr"));

describe.each([
  ["fr", FR],
  ["en", EN],
] as const)("a failure the engine composed, read in %s", (language, catalogue) => {
  it.each(Object.keys(CODES) as (keyof typeof CODES)[])("words %s from its facts, never from the line of the log", (code) => {
    speak(language);
    const words = catalogue.screens.run.errors[code];
    expect(words, `${language} words of ${code}`).toBeTruthy();
    const params = CODES[code];
    const expected = Object.entries(params).reduce((text, [name, value]) => text.replace(`{{${name}}}`, SAID(catalogue as typeof FR)[String(value)] ?? String(value)), words);

    const drawn = failureOf({ error: LOG_LINE, errorCode: code, errorParams: params });

    expect(drawn).toBe(expected);
    expect(drawn).not.toContain(LOG_LINE);
  });

  // Dev, 2026-12-26: a failed run's page read English and codes (« ValueError: … », « no_empty_dirs »).
  it("words an exception with no code as an unexpected error, its text kept as the detail", () => {
    speak(language);
    const raw = { error: "OSError: boom", errorCode: null, errorParams: null };
    expect(failureOf(raw)).toBe(catalogue.screens.run.errors.engine_error);
    expect(detailOf(raw)).toBe("OSError: boom");
  });

  it("draws no code of the engine: neither a check's nor a refusal's", () => {
    speak(language);
    const blocked = { error: LOG_LINE, errorCode: "verify_blocked" as const, errorParams: { status: "blocked", checks: "not_a_known_check" } };
    expect(failureOf(blocked)).not.toMatch(/not_a_known_check/);
    const refused = { error: "disk full", errorCode: "dispatch_refused" as const, errorParams: { action: "skipped", reason: "disk full" } };
    expect(failureOf(refused)).not.toMatch(/skipped|disk full/);
    expect(detailOf(refused)).toBe("disk full");
  });

  it("draws no failure when none was recorded", () => {
    speak(language);
    expect(failureOf({ error: null, errorCode: null, errorParams: null })).toBeUndefined();
  });
});

describe("a job that failed in the worker (the Run page drew « RegistryConfigError — … » and « the job exited 1 »)", () => {
  it("words an exception by its code and keeps its text as a detail, never as the failure", () => {
    speak("fr");
    const raw = "RegistryConfigError — provider config is invalid:\n  [missing_key] section=metadata provider=tmdb";
    expect(failureOf({ error: raw, errorCode: "config_invalid", errorParams: {} })).toBe(FR.screens.run.errors.config_invalid);
    expect(detailOf({ error: raw, errorCode: "config_invalid", errorParams: {} })).toBe(raw);
    expect(failureOf({ error: "the body broke", errorCode: "engine_error", errorParams: { kind: "RuntimeError" } }))
      .toBe(FR.screens.run.errors.engine_error);
  });

  it("words a bare exit code, with no detail: « the job exited 1 » says nothing more", () => {
    speak("fr");
    const failed = { error: "the job exited 1", errorCode: "job_failed" as const, errorParams: { code: 1 } };
    expect(failureOf(failed)).toBe(FR.screens.run.errors.job_failed.replace("{{code}}", "1"));
    expect(detailOf(failed)).toBeUndefined();
  });

  it("says what a failed health check found, one sentence per finding", () => {
    speak("fr");
    const lines = "torrentmate-supervisor: not registered in PM2\nlibrary disk not mounted: Disk2";
    const found = {
      error: lines, errorCode: HEALTH as Code,
      errorParams: { count: 3, services: "torrentmate-supervisor, PM2, app.db", disks: "Disk2", log_errors: 4 },
    };
    const health = FR.screens.run.health;
    const dependency = FR.screens.system.dependency;
    expect(failureOf(found)).toBe([
      health.found_other.replace("{{count}}", "3"),
      health.services.replace("{{services}}", `torrentmate-supervisor, ${dependency.PM2}, ${dependency["app.db"]}`),
      health.disks.replace("{{disks}}", "Disk2"),
      health.log_errors_other.replace("{{count}}", "4"),
    ].join(" "));
    expect(detailOf(found)).toBe(lines);
  });

  // Preprod reading of 2026-12-26: a health check recorded before its findings were kept read « the job exited 1 »
  // beside « anomalies relevées : 1 », with no word on which.
  it("says a check recorded before its findings were kept did not record which, and prints no English line", () => {
    speak("fr");
    const old = { error: "the job exited 1", errorCode: HEALTH as Code, errorParams: { count: 1, unrecorded: 1 } };
    const health = FR.screens.run.health;
    expect(failureOf(old)).toBe(`${health.found_one.replace("{{count}}", "1")} ${health.unrecorded}`);
    expect(detailOf(old)).toBeUndefined();
  });

  it("draws no detail for a code whose words carry its facts", () => {
    expect(detailOf({ error: LOG_LINE, errorCode: "step_timeout", errorParams: { step: "x", seconds: 1 } })).toBeUndefined();
  });

  it("keeps the engine's text as a detail for every code whose words name the act alone", () => {
    for (const code of DETAILED)
      expect(detailOf({ error: LOG_LINE, errorCode: code, errorParams: {} }), code).toBe(LOG_LINE);
  });
});

describe("the two catalogues", () => {
  it("hold words for exactly the contract's codes", () => {
    const codes = [...Object.keys(CODES), HEALTH].sort();
    expect(Object.keys(FR.screens.run.errors).sort()).toEqual(codes);
    expect(Object.keys(EN.screens.run.errors).sort()).toEqual(codes);
  });

  it("name the same facts for a code in both languages", () => {
    const facts = (words: string) => [...words.matchAll(/\{\{(\w+)\}\}/g)].map((one) => one[1]).sort();
    for (const code of Object.keys(CODES) as (keyof typeof CODES)[]) {
      expect(facts(FR.screens.run.errors[code]), code).toEqual(facts(EN.screens.run.errors[code]));
    }
    for (const word of Object.keys(FR.screens.run.health) as (keyof typeof FR.screens.run.health)[]) {
      expect(facts(FR.screens.run.health[word]), word).toEqual(facts(EN.screens.run.health[word]));
    }
  });
});
