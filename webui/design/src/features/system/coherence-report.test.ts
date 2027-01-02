// The nightly check of what the screens say: its passage says what it found, in the reader's language. Nothing
// found, the anomalies by name, or a torrent client that did not answer; never an error's words, for the job
// did not fail.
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

const drawn = (outcome: Run["outcome"], errorParams: Run["errorParams"], error: string | null = null): string =>
  renderToStaticMarkup(createElement(RunBody, { run: {
    runUid: "a", trigger: "schedule", dryRun: false, startedAt: "2026-07-14T04:50:00+00:00",
    endedAt: "2026-07-14T04:50:02+00:00", outcome, durationS: 2, kind: "maintenance", command: "coherence-check",
    steps: [], error, errorCode: "coherence_checked", errorParams, optionsJson: null, outputTail: null,
  } as Run })).replaceAll("&#x27;", "'");

afterEach(() => speak("fr"));

describe.each([["fr", FR], ["en", EN]] as const)("the nightly check's passage, read in %s", (language, catalogue) => {
  const words = catalogue.screens.run.coherence;

  it("says nothing was found, and what is not read at night", () => {
    speak(language);
    const page = drawn("success", { count: 0 });
    expect(page).toContain(words.nothing);
    expect(page).toContain(words.disks);
    expect(page).not.toContain(words.clientUnread);
    expect(page).not.toContain(catalogue.screens.run.error);
    expect(page).not.toContain('role="alert"');
  });

  it("says how many anomalies and which, by their titles", () => {
    speak(language);
    const line = "[FOLLOW_NO_REF] Invented Show (follow #1): an English line";
    const page = drawn("warned", {
      count: 3, FOLLOW_NO_REF: 2, FOLLOW_NO_REF_titles: "Invented Show, Other Show", ITEM_WITHOUT_FILE: 1,
    }, line);
    expect(page).toContain(words.found_other.replace("{{count}}", "3"));
    expect(page).toContain(
      words.item.replace("{{what}}", words.rules.FOLLOW_NO_REF).replace("{{number}}", "2")
        .replace("{{titles}}", "Invented Show, Other Show"),
    );
    expect(page).toContain(words.itemNoTitle.replace("{{what}}", words.rules.ITEM_WITHOUT_FILE).replace("{{number}}", "1"));
    expect(page).toContain(line);
    expect(page).not.toContain('role="alert"');
  });

  it("says the torrent client could not be read, and no anomaly", () => {
    speak(language);
    const page = drawn("incomplete", { count: 0, client_unread: 1 });
    expect(page).toContain(words.clientUnread);
    expect(page).not.toContain(words.nothing);
  });
});
