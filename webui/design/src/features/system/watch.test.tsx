// « Vérifier maintenant »'s line says what the check found, and when (row 536 D17, D18).
//
// THE LINE WAS A CLAIM THE RUN DID NOT MAKE. A check that found 196 episodes already owned and enqueued none
// read « 196 détectés », because the server's `detected` counts everything it considered, owned included; and
// once the operator had launched one the date it ran at was dropped. Each case below is the line a seen screen
// did not say, over the counts the dev run recorded (`enqueued 0, skipped_owned 196`).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const STARTED = "2026-12-21T16:47:26+00:00";
const OWNED = { detected: 196, enqueued: 0, skipped_owned: 196, skipped_dup: 0, skipped_covered: 0, resurrected: 0 };
const NEW = { detected: 199, enqueued: 3, skipped_owned: 196, skipped_dup: 0, skipped_covered: 0, resurrected: 0 };

const held = vi.hoisted(() => ({
  launched: undefined as { runUid?: string; failed?: boolean } | undefined,
  run: undefined as object | undefined,
  schedulers: undefined as object[] | undefined,
  read: [] as unknown[],
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const [address] = options.queryKey;
    // The run's own key is the history's with its identifier after it.
    const run = options.queryKey.length > 1;
    // WHICH RUN THE BLOCK ASKED FOR, kept: a failed check's run is never read for figures.
    if (run) held.read.push(options.queryKey[1]);
    const data = address === "veille/launched" ? held.launched
      : run ? (options.queryKey[1] === undefined ? undefined : held.run)
        : address === "/api/v1/maintenance/schedulers" ? held.schedulers : undefined;
    return { data, isError: false, isPending: false, isFetching: false, error: null, refetch: vi.fn() };
  },
}));

/** A detection run, as the history answers it. */
const detection = (counts: object, extra: object = {}) => ({
  runUid: "r", trigger: "web", dryRun: false, startedAt: STARTED, endedAt: STARTED, outcome: "success",
  durationS: 3, kind: "maintenance", command: "follow-detect", steps: [{ name: "follow-detect", status: "success", counts }],
  ...extra,
});

/** The detection job, as the schedulers answer it: its last pass is the fact the block reads at rest. */
const job = (extra: object = {}) => [
  { id: "health-check", lastAt: 1, lastOutcome: "success", lastRunUid: "h" },
  { id: "follow-detect", lastAt: Date.parse(STARTED) / 1000, lastOutcome: "success", lastRunUid: "r", ...extra },
];

/** The block as drawn, in French: its markup and its visible text. */
async function drawn(): Promise<{ html: string; text: string }> {
  await i18next.changeLanguage("fr");
  const { WatchBlock } = await import("./watch");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(WatchBlock)));
  return { html, text: html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ") };
}

/** The visible text of the block, in French. */
const block = async (): Promise<string> => (await drawn()).text;

describe("the veille's line", () => {
  it("says nothing new and how many were already owned, at rest, never « détectés »", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
    expect(text).not.toContain("196 détectés"); // french-ok: the rendered line
  });

  it("keeps the date of the check once the operator's own has ended", async () => {
    held.launched = { runUid: "r" };
    held.run = detection(OWNED);
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
  });

  it("counts what is new, and only that, when the check enqueued something", async () => {
    held.launched = { runUid: "r" };
    held.run = detection(NEW);
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("3 nouveaux films ou épisodes à chercher"); // french-ok: the rendered line
    expect(text).not.toContain("199"); // french-ok: the rendered line
  });

  it("still reads a run that recorded only `detected`, as before", async () => {
    held.launched = undefined;
    held.run = detection({ detected: 2 });
    held.schedulers = job();
    expect(await block()).toContain("2 nouveaux films ou épisodes à chercher"); // french-ok: the rendered line
  });

  it("says a run still waiting for the supervisor waits, and is no error", async () => {
    held.launched = { runUid: "r" };
    held.run = detection({}, { outcome: "queued", endedAt: null, durationS: null, steps: [] });
    held.schedulers = job({ lastAt: null, lastOutcome: null, lastRunUid: null });
    const text = await block();
    expect(text).toContain("En attente"); // french-ok: the rendered line
    expect(text).not.toContain("n'a pas pu"); // french-ok: the rendered line
  });
});

describe("the veille's last check, at rest", () => {
  it.each([
    ["error", "elle a échoué"], // french-ok: the rendered words
    ["killed", "elle a été interrompue"], // french-ok: the rendered words
  ])("says a last check that ended %s as such, never as a check that found something", async (outcome, words) => {
    held.launched = undefined;
    // Its failed run still carries counts: they are not the check's findings.
    held.run = detection(NEW, { outcome });
    held.schedulers = job({ lastOutcome: outcome });
    held.read = [];
    const text = await block();
    expect(text).toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).toContain(words);
    expect(text).not.toContain("à chercher"); // french-ok: the rendered line
    expect(text).not.toContain("Rien de nouveau"); // french-ok: the rendered line
    // Two reads are declared, the launched run's and the last pass's: neither names a run.
    expect(held.read).toEqual([undefined, undefined]);
  });

  it("reads the last pass from the job the server names, never from a page of the history", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job({ lastRunUid: "run-of-last-month" });
    held.read = [];
    expect(await block()).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
    expect(held.read).toEqual([undefined, "run-of-last-month"]);
  });

  it.each([
    ["not read yet", undefined],
    ["read", "running"],
  ])("says a check still running runs, its run %s, never a finished check that found nothing", async (_read, outcome) => {
    held.launched = undefined;
    // A pass nobody launched from this screen (the night's, another tab's): it has counted nothing yet.
    held.run = outcome === undefined ? undefined : detection({}, { outcome, endedAt: null, durationS: null, steps: [] });
    held.schedulers = job({ lastOutcome: "running" });
    const { html, text } = await drawn();
    expect(text).toContain("En cours"); // french-ok: the rendered line
    expect(text).not.toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).not.toContain("Rien de nouveau"); // french-ok: the rendered line
    expect(html).toContain('data-part="levers/live-dot"');
  });

  it("dates the pass once it has finished, the schedulers' answer still naming it running", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job({ lastOutcome: "running" });
    const text = await block();
    expect(text).toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
  });

  it("says a pass that ended badly as such, the schedulers' answer still naming it running", async () => {
    held.launched = undefined;
    held.run = detection(NEW, { outcome: "error" });
    held.schedulers = job({ lastOutcome: "running" });
    const text = await block();
    expect(text).toContain("elle a échoué"); // french-ok: the rendered line
    expect(text).not.toContain("à chercher"); // french-ok: the rendered line
  });

  it("says « jamais lancée » only when the job never ran", async () => {
    held.launched = undefined;
    held.run = undefined;
    held.schedulers = job({ lastAt: null, lastOutcome: null, lastRunUid: null });
    expect(await block()).toContain("jamais lancée"); // french-ok: the rendered line
  });

  it("says when the last check ran while its run is not read yet", async () => {
    held.launched = undefined;
    held.run = undefined;
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).not.toContain("jamais lancée"); // french-ok: the rendered line
  });
});

// Preprod reading of 2026-12-26: under the automatic-processing switch, « Dernière vérification : … — elle a échoué. » and
// « Vérifier maintenant » named no subject. The block names what it checks, and a failed check leads to its passage.
describe("the veille's block names its subject", () => {
  it("is headed by the detection's name, whatever its last check", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job({ lastOutcome: "error" });
    const { html, text } = await drawn();
    expect(html).toMatch(/data-part="levers\/watch-subject"[^>]*>Détection des nouveautés</); // french-ok: the block's heading
    expect(text.indexOf("Détection des nouveautés")).toBeLessThan(text.indexOf("Dernière vérification")); // french-ok: the rendered words
  });

  it("words its button with what it checks", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job();
    const { html } = await drawn();
    const button = html.match(/<button[^>]*data-watch-now=""[^>]*>([^<]*)</)?.[1];
    expect(button).toBe(i18next.t("screens.system.watchNow"));
    expect(button).not.toBe(i18next.t("panels.standby.runNow"));
  });

  it("leads a failed check to its passage, and a check that went well to none", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job({ lastOutcome: "error", lastRunUid: "failed-run" });
    expect((await drawn()).html).toContain('data-run="failed-run"');
    held.schedulers = job();
    expect((await drawn()).html).not.toContain("data-run=");
  });
});
