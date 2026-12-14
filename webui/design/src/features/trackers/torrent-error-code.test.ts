// W-1: a torrent's error is a code, and the interface words it in the reader's language.
//
// The card and the panel read `errorCode`, never the client's own text (which the backend no
// longer serves: it can carry a tracker URL). Each leg reads the rendered line against the
// catalogue's own words, in both languages, so a code with no words, or words in the wrong
// language, fails here and not on a reader's screen.
import { afterEach, describe, expect, it } from "vitest";
import "../../i18n";
import { speak } from "../../i18n";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { torrentItemMarkup } from "./torrent-card";

type Code = NonNullable<Download["errorCode"]>;

/** Every code of the contract's closed set: a code added there and missing here fails the typecheck. */
const CODES: Record<Code, true> = { client_error: true, missing_files: true, local_error: true, tracker_error: true, other: true };

const [seeded] = DOWNLOADS as unknown as Download[];
const entryWith = (errorCode: Code | null): Download => ({ ...seeded, state: "errored", errorCode, crossSeed: null });

afterEach(() => speak("fr"));

describe.each([
  ["fr", FR],
  ["en", EN],
] as const)("a torrent the client refuses, read in %s", (language, catalogue) => {
  it.each(Object.keys(CODES) as Code[])("words %s on the card and in the panel", (code) => {
    speak(language);
    const words = catalogue.screens.torrents.errorReasons[code];
    expect(words, `${language} words of ${code}`).toBeTruthy();

    const card = torrentItemMarkup(entryWith(code), undefined, false, () => undefined);
    expect(card).toContain(`data-part="torrents/error"`);
    expect(card).toContain(words);

    const state = factsOf(entryWith(code), undefined).find((line) => line.v.includes(words));
    expect(state?.v).toBe(`${catalogue.screens.torrents.states.errored} — ${words}`);
  });

  it("says nothing of an error when the client reports none", () => {
    speak(language);
    const card = torrentItemMarkup(entryWith(null), undefined, false, () => undefined);
    expect(card).not.toContain(`data-part="torrents/error"`);
  });
});

describe("the two catalogues", () => {
  it("hold words for exactly the contract's codes", () => {
    const codes = Object.keys(CODES).sort();
    expect(Object.keys(FR.screens.torrents.errorReasons).sort()).toEqual(codes);
    expect(Object.keys(EN.screens.torrents.errorReasons).sort()).toEqual(codes);
  });
});
