// The release list's empty note, read over a list WITH candidates: « None of them fits? » says the candidates were
// all turned down; the « no release matches the profile » sentence is for an answer with no candidate at all.
//
// WHAT THIS HOLDS THAT NOTHING ELSE DOES: the wording's choice between the two answers, read from the rendered
// screen rather than from the catalogue. The sentence is written out here, not read back from fr.json.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Release } from "./types";

// The candidates the read answers with, set per test.
const reads = vi.hoisted(() => ({ releases: [] as unknown[] | undefined, failed: false, queueFailed: false }));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ title: "Dune" }) }));
vi.mock("./queries", () => ({ useReleases: () => ({ data: reads.releases, isError: reads.failed }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/queue", () => ({ useAcquisitionQueue: () => ({ data: undefined, isError: reads.queueFailed }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => ({ state: { scen: "" } }) }));
vi.mock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));

/** A candidate release, with the fields the row draws. */
const candidate = (name: string): Release =>
  ({ name, resolution: "1080p", source: "WEB-DL", language: "fr", seeders: 12, sizeGigabytes: 2.5, score: 80 }) as Release;

/** The visible text of the screen, whitespace folded. */
async function screenText(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { ReleasesScreen } = await import("./releases-screen");
  const html = renderToStaticMarkup(createElement(ReleasesScreen));
  return html.replace(/<[^>]*>/g, "").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

describe("the release list's empty note", () => {
  it("reads « None of them fits? » over a list with candidates", async () => {
    reads.releases = [candidate("Dune.2021.1080p.WEB-DL")];
    expect(await screenText()).toContain("Aucune ne convient ?"); // french-ok: the empty note's title over candidates
  });

  it("reads « no release matches the profile » over an answer with no candidate", async () => {
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain("Aucune release conforme au profil."); // french-ok: the empty note's title over no candidate
    expect(text).not.toContain("Aucune ne convient ?"); // french-ok: the title that must not show over no candidate
  });
});

// Row 903: while the answer is out the screen said « 0 candidats retenus par le profil de qualité » and the empty
// note — a false sentence about the profile. Pending, it says it is searching; failed, that the search did not
// answer; « 0 candidats » is said of a landed empty answer only.
describe("the release list before its answer lands", () => {
  const COUNT = () => i18next.t("screens.releases.rescount", { count: 0 });

  it("says it is searching, and nothing of the profile, while the answer is out", async () => {
    reads.releases = undefined;
    reads.failed = false;
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.searching"));
    expect(text).not.toContain(COUNT());
    expect(text).not.toContain(i18next.t("screens.releases.emptyBody"));
  });

  it("says the search did not answer when its read failed", async () => {
    reads.releases = undefined;
    reads.failed = true;
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.searchFailed"));
    expect(text).not.toContain(i18next.t("screens.releases.searching"));
    expect(text).not.toContain(COUNT());
  });

  it("says the search did not answer when the queue it waits on failed, never « searching » for ever", async () => {
    // The search is asked only once the queue answered: on a failed queue read it is never asked, so its own read
    // neither lands nor fails.
    reads.releases = undefined;
    reads.failed = false;
    reads.queueFailed = true;
    try {
      const text = await screenText();
      expect(text).toContain(i18next.t("screens.releases.searchFailed"));
      expect(text).not.toContain(i18next.t("screens.releases.searching"));
    } finally {
      reads.queueFailed = false;
    }
  });

  it("counts 0 candidates on a landed empty answer, and says nothing of searching", async () => {
    reads.releases = [];
    reads.failed = false;
    const text = await screenText();
    expect(text).toContain(COUNT());
    expect(text).not.toContain(i18next.t("screens.releases.searching"));
  });
});
