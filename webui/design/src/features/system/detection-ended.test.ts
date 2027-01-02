// A detection that ended follows says how many: fifteen follows where there were twenty-four read as a loss.
//
// WHAT MAKES THIS NON-VACUOUS. The words are the committed catalogue's, over the counts the engine records; a
// detection that ended none says nothing of it.
import { afterEach, describe, expect, it } from "vitest";
import i18next, { speak } from "../../i18n";
import { endedWords } from "./detection-words";
import { whatItDid, whatRan } from "./run-list";
import { figuresOf } from "./watch";

const say = (key: string, options?: { count: number }) => i18next.t(key, options);

afterEach(() => speak("fr"));

describe("the follows a detection ended", () => {
  it.each([["fr", "9 suivis terminés et retirés"], ["en", "9 completed follows removed"]] as const)( // french-ok: the catalogue's own words, asserted
    "are counted beside what it found, in %s", (language, words) => {
      speak(language);
      expect(figuresOf({ enqueued: 0, skipped_owned: 4, follows_ended: 9 }, i18next.t)).toContain(words);
    });

  it("are those a real run would remove when the run was dry, and the row says it was", () => {
    const run = {
      runUid: "a", kind: "maintenance", command: "follow-detect", trigger: "cli", dryRun: true, outcome: "success",
      startedAt: "2026-12-30T08:00:00+00:00", durationS: 5,
      steps: [{ name: "follow-detect", status: "success", counts: { enqueued: 0, skipped_owned: 4, follows_ended: 9 } }],
    } as never as Parameters<typeof whatItDid>[0];
    const did = whatItDid(run, say as never);
    expect(did).toContain("9 suivis terminés seraient retirés"); // french-ok: the catalogue's own words, asserted
    expect(did).not.toContain("terminés et retirés"); // french-ok: the catalogue's own words, asserted
    expect(whatRan(run, say as never)).toMatch(/ · essai sans modification$/); // french-ok: the catalogue's own words, asserted
    expect(whatRan({ ...run, dryRun: false }, say as never)).not.toContain("essai"); // french-ok: the catalogue's own words, asserted
  });

  it("are not spoken of when there are none", () => {
    expect(endedWords({ enqueued: 2, follows_ended: 0 }, say)).toBeNull();
    expect(endedWords({ enqueued: 2 }, say)).toBeNull();
  });
});
