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

/** Every code of the contract's closed set: a code added there and missing here fails the typecheck. */
const CODES: Record<Code, Record<string, string | number>> = {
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
  enforce_failed: { problems: "step.enforce.sanitize_failed" },
  verify_blocked: { status: "blocked", checks: "no_empty_dirs" },
  verify_blocked_at_dispatch: { status: "blocked", checks: "no_empty_dirs" },
  dispatch_refused: { action: "skipped", reason: "disk full" },
  no_medium: {},
};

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
  it.each(Object.keys(CODES) as Code[])("words %s from its facts, never from the line of the log", (code) => {
    speak(language);
    const words = catalogue.screens.run.errors[code];
    expect(words, `${language} words of ${code}`).toBeTruthy();
    const params = CODES[code];
    const expected = Object.entries(params).reduce((text, [name, value]) => text.replace(`{{${name}}}`, String(value)), words);

    const drawn = failureOf({ error: LOG_LINE, errorCode: code, errorParams: params });

    expect(drawn).toBe(expected);
    expect(drawn).not.toContain(LOG_LINE);
  });

  it("draws an exception as recorded, with no code", () => {
    speak(language);
    expect(failureOf({ error: "OSError: boom", errorCode: null, errorParams: null })).toBe("OSError: boom");
  });

  it("draws no failure when none was recorded", () => {
    speak(language);
    expect(failureOf({ error: null, errorCode: null, errorParams: null })).toBeUndefined();
  });
});

describe("the two catalogues", () => {
  it("hold words for exactly the contract's codes", () => {
    const codes = Object.keys(CODES).sort();
    expect(Object.keys(FR.screens.run.errors).sort()).toEqual(codes);
    expect(Object.keys(EN.screens.run.errors).sort()).toEqual(codes);
  });

  it("name the same facts for a code in both languages", () => {
    const facts = (words: string) => [...words.matchAll(/\{\{(\w+)\}\}/g)].map((one) => one[1]).sort();
    for (const code of Object.keys(CODES) as Code[]) {
      expect(facts(FR.screens.run.errors[code]), code).toEqual(facts(EN.screens.run.errors[code]));
    }
  });
});
