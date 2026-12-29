// A rescrape the rescraper's guard skips is said skipped, once its run has ended (row 987).
//
// WHAT MAKES THIS NON-VACUOUS. The verb is the one the tap registry holds. The ask is accepted, and the run the
// answer names is read as the server serves it: still going, then ended « success » with `skipped: 1, fixed: 0`
// — what a guard's skip records. Before row 987 the last word was « re-demandées aux fournisseurs »: the first
// case goes red on it. A run that wrote says « rafraîchies », one that failed says so, and a run a reader may not
// read (403) leaves the accepted sentence as the last word.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, cell?: HTMLElement) => void>(),
  said: [] as string[],
  runs: [] as unknown[],
  read: [] as string[],
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, cell?: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: {
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || world.said.push(message)),
  },
  panel: { redraw: () => undefined }, screens: undefined,
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  isRequestFailure: (await importOriginal<typeof import("../../lib/query-client")>()).isRequestFailure,
  HELD: Symbol("held"),
  send: async () => ({ provider: "tmdb", providerId: "9101", queued: false, runUid: "run-1" }),
  // THE RUN, as served at each read: the next of the test's answers; an answer that is a refusal is thrown.
  read: async (address: string) => {
    world.read.push(address);
    const next = world.runs.shift();
    if (typeof (next as { status?: unknown } | undefined)?.status === "number") throw next;
    return next;
  },
}));

const TITLE = "Invented Film (2031)";
const { askedOutcomes, forgetAskedOutcomes } = await import("../../lib/asked-outcomes");
const { installMediaVerbs } = await import("./media-verbs");
const { resumeAskedRescrapes } = await import("./rescrape-outcome");
installMediaVerbs({ refetchQueries: async () => undefined } as never);

/**
 * A rescrape's run, as `readRun` serves it.
 *
 * @param outcome How it ended, or that it has not.
 * @param counts What its step counted.
 * @param more What else it carries: the reasons its step kept, the run's own error.
 * @returns The run.
 */
function run(outcome: string, counts: Record<string, number> = {}, { reasons, ...more }: Record<string, unknown> = {}): unknown {
  return { runUid: "run-1", outcome, steps: [{ name: "library-rescrape-item", status: outcome, counts, reasons }], ...more };
}

/** The act's button, carrying its medium's identity beside the verb. */
const BUTTON = {
  getAttribute: (name: string) =>
    ({ "data-provider": "tmdb", "data-provider-id": "9101", "data-kind": "movie" })[name] ?? null,
  setAttribute: () => undefined, removeAttribute: () => undefined,
} as unknown as HTMLElement;

/** Taps « Re-scraper les métadonnées » and lets the run be followed to its end. */
async function rescrape(): Promise<void> {
  vi.useFakeTimers();
  world.verbs.get("rescrape")?.(TITLE, BUTTON);
  await vi.runAllTimersAsync();
  vi.useRealTimers();
}

const ASKED = () => i18next.t("verbs.media.rescrapeAsked", { title: TITLE });

beforeEach(async () => {
  forgetAskedOutcomes();
  world.said.length = 0;
  world.runs.length = 0;
  world.read.length = 0;
  await i18next.changeLanguage("fr");
});

describe("what an accepted rescrape came to", () => {
  it("says the medium was left as it was when the guard skipped it", async () => {
    world.runs.push(run("queued"), run("running"), run("success", { fixed: 0, skipped: 1, errors: 0 }));

    await rescrape();

    expect(world.read).toEqual(Array(3).fill("/api/v1/pipeline/history/run-1"));
    expect(world.said).toEqual([ASKED(), i18next.t("verbs.media.rescrapeUnchanged", { title: TITLE })]);
  });

  it.each([
    ["an id that names another title", { code: "step.scrape.identity_mismatch", params: { name: TITLE, fetched: "Other Film (2011)" } },
      // french-ok: the rendered words
      "l'identifiant enregistré désigne « Other Film (2011) », pas ce dossier ; corrigez son identification"],
    ["no match", { code: "step.scrape.unmatched", params: { name: TITLE } },
      // french-ok: the rendered words
      "aucune correspondance chez les fournisseurs"],
    ["no sure match", { code: "step.scrape.low_confidence", params: { name: TITLE } },
      // french-ok: the rendered words
      "aucune correspondance n'est assez sûre ; choisissez son identité"],
  ])("says why the medium was left as it was: %s", async (_label, why, words) => {
    world.runs.push(run("success", { fixed: 0, skipped: 1, errors: 0 }, { reasons: [why] }));

    await rescrape();

    const said = world.said.at(-1)?.replace(/\u00a0/g, " ");
    // french-ok: the rendered words
    expect(said).toBe(`Re-scrape de « ${TITLE} » terminé, rien n'a été modifié : ${words}.`);
  });

  it("says the medium left the library when it was deleted while its rescrape waited", async () => {
    world.runs = [run("success", { fixed: 0, errors: 0 }, {
      reasons: [{ code: "step.scrape.medium_gone", params: { name: "Invented Film" } }],
    })];

    await rescrape();

    expect(world.said).toEqual([ASKED(), i18next.t("verbs.media.rescrapeGone", { title: TITLE })]);
  });

  it("says a folder that could not be read as the failure it is, with its cause", async () => {
    const why = { code: "step.scrape.folder_unreadable", params: { name: "Invented Film" } };
    world.runs = [run("error", { fixed: 0, errors: 1 }, { reasons: [why] })];

    await rescrape();

    const reason = i18next.t("reasons.step.scrape.folder_unreadable", why.params);
    expect(world.said).toEqual([ASKED(), i18next.t("verbs.media.rescrapeFailedSaid", { title: TITLE, reason })]);
  });

  it("says the metadata refreshed when the run wrote", async () => {
    world.runs.push(run("success", { fixed: 1, skipped: 0, errors: 0 }));

    await rescrape();

    expect(world.said).toEqual([ASKED(), i18next.t("verbs.media.rescrapeRefreshed", { title: TITLE })]);
  });

  it.each([
    ["the run failed", run("error")],
    ["the run counted an error", run("success", { fixed: 0, skipped: 0, errors: 1 })],
  ])("says the rescrape failed when %s", async (_label, ended) => {
    world.runs.push(ended);

    await rescrape();

    expect(world.said).toEqual([ASKED(), i18next.t("verbs.media.rescrapeFailed", { title: TITLE })]);
  });

  it("says nothing more of a run the reader may not read", async () => {
    world.runs.push({ status: 403, title: "Forbidden", detail: "no right", code: "right.missing" });

    await rescrape();

    expect(world.read).toHaveLength(1);
    expect(world.said).toEqual([ASKED()]);
    expect(askedOutcomes()).toEqual({});
  });

  it.each([
    ["a sheet the disk refused, in few words", run("success", { errors: 1 }, { reasons: [
      { code: "step.scrape.nfo_failed", params: { name: TITLE, errorClass: "PermissionError", cause: "denied" } }] }),
      // french-ok: the rendered words
      "a échoué : fiche non écrite, le disque refuse l'écriture ; vérifiez-le, puis relancez."],
    ["a cause with no few words, in its sentence", run("success", { errors: 1 }, { reasons: [
      { code: "step.scrape.artwork_failed", params: { name: TITLE, errorClass: "Timeout" } }] }),
      // french-ok: the rendered words
      `a échoué. ${TITLE} : visuels non téléchargés (Timeout)`],
    // french-ok: the rendered words
    ["the run's own error", run("error", {}, { error: "boom", errorCode: "engine_error" }), "a échoué. Le moteur a rencontré une erreur inattendue."],
  ])("says why it failed: %s", async (_label, ended, words) => {
    world.runs.push(ended);

    await rescrape();

    expect(world.said.at(-1)?.replace(/\u00a0/g, " ")).toBe(`Le re-scrape de « ${TITLE} » ${words}`); // french-ok: rendered
  });
});

// Dev, 2026-12-29: « Re-scraper les métadonnées », the page loaded again, and its end said nowhere.
describe("a page loaded again after a rescrape", () => {
  /** Loads the page again: its waits are gone, and what the device keeps is left. */
  async function reload(): Promise<void> {
    vi.useFakeTimers();
    resumeAskedRescrapes();
    await vi.runAllTimersAsync();
    vi.useRealTimers();
  }

  /** Taps the act and leaves the page before its run was read. */
  async function askAndLeave(): Promise<void> {
    vi.useFakeTimers();
    world.verbs.get("rescrape")?.(TITLE, BUTTON);
    await vi.advanceTimersByTimeAsync(10);
    vi.clearAllTimers();
    vi.useRealTimers();
    world.said.length = 0;
  }

  it("says what it came to, once", async () => {
    await askAndLeave();
    world.runs.push(run("success", { fixed: 1 }));
    await reload();
    expect(world.said).toEqual([i18next.t("verbs.media.rescrapeRefreshed", { title: TITLE })]);
    await reload();
    expect(world.said).toHaveLength(1);
  });

  it("keeps it for the next arrival where the session is gone", async () => {
    await askAndLeave();
    world.runs.push({ status: 401, title: "Unauthorized", detail: "signed out" });
    await reload();
    expect(world.said).toEqual([]);
    world.runs.push(run("success", { fixed: 0, skipped: 1 }));
    await reload();
    expect(world.said).toEqual([i18next.t("verbs.media.rescrapeUnchanged", { title: TITLE })]);
  });
});
