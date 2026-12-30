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
  account: undefined as object | undefined,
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
        : address === "/api/v1/maintenance/schedulers" ? held.schedulers
          : address === "/api/v1/auth/me" ? held.account : undefined;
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
  return { html, text: html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/[ \n]+/g, " ") };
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

describe("what became of what the check found", () => {
  const AFTER = { ...NEW, enqueued: 3 };
  const next = { id: "search", lastAt: null, lastOutcome: null, lastRunUid: null, nextAt: Date.parse("2026-12-22T14:40:00Z") / 1000 };

  it("says how many are available and how many were taken, once they were searched", async () => {
    held.launched = { runUid: "r" };
    held.run = detection({ ...AFTER, available: 2, grabbed: 1, unsearched: 0 });
    held.schedulers = [...job(), next];
    const text = await block();
    expect(text).toContain("3 nouveaux films ou épisodes détectés, 2 disponibles, 1 récupéré."); // french-ok: the rendered line
    expect(text).not.toContain("Prochaine recherche"); // french-ok: the rendered line
  });

  it("says they are not searched yet, and when they will be, instead of a zero nobody counted", async () => {
    held.launched = { runUid: "r" };
    held.run = detection({ ...AFTER, available: 0, grabbed: 0, unsearched: 3 });
    held.schedulers = [...job(), next];
    const text = await block();
    expect(text).toContain("3 nouveaux films ou épisodes détectés, pas encore cherchés. Prochaine recherche automatique :"); // french-ok: the rendered line
    expect(text).not.toContain("0 disponible"); // french-ok: the rendered line
  });

  it("says what could not be read, beside what was found", async () => {
    held.launched = undefined;
    held.run = detection({ ...OWNED, skipped_partial: 1, ownership_unknown: 2 });
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("1 série n"); // french-ok: the rendered line
    expect(text).toContain("2 films ou épisodes laissés de côté"); // french-ok: the rendered line
  });

  it.each([
    ["launched here", { runUid: "r" }, {}],
    ["read at rest", undefined, { lastOutcome: "error" }],
  ])("gives a failed check its own reason, %s", async (_where, launched, last) => {
    held.launched = launched;
    held.run = detection({}, { outcome: "error", steps: [], error: "raw", errorCode: "config_invalid", errorParams: null });
    held.schedulers = job(last);
    const text = await block();
    expect(text).toContain("La configuration des fournisseurs de métadonnées est invalide"); // french-ok: the rendered line
    expect(text).not.toContain("raw");
  });
});

// THE OPERATOR, 2026-12-26: « il lance aussitôt la recherche et la récupération, uniquement des épisodes qu'il vient de
// détecter ». One run detects, searches and takes: its figures fill in while it goes, and its end says what was not taken.
describe("a check that searches and takes what it detects", () => {
  const FOUND = { ...NEW, available: 1, grabbed: 0, unsearched: 2 };
  const going = { outcome: "running", endedAt: null, durationS: null };
  const next = { id: "search", lastAt: null, lastOutcome: null, lastRunUid: null, nextAt: Date.parse("2026-12-22T14:40:00Z") / 1000 };
  /** A detection's run whose step says why media are not taken. */
  const heldBack = (counts: object, notTaken: object[], extra: object = {}) =>
    detection({}, { steps: [{ name: "follow-detect", status: "success", counts, notTaken }], ...extra });
  const refusals = (extra: object) => ({ rawCount: 2, acceptedAudio: ["VF"], ...extra });

  it.each([
    ["launched here", { runUid: "r" }],
    ["launched elsewhere", undefined],
  ])("draws its figures while it still runs, %s", async (_where, launched) => {
    held.launched = launched;
    held.run = detection(FOUND, going);
    held.schedulers = [...job({ lastOutcome: "running" }), next];
    const { html, text } = await drawn();
    expect(text).toContain("En cours… 3 nouveaux films ou épisodes détectés, 1 disponible, 0 récupéré, 2 pas encore cherchés"); // french-ok: the rendered line
    expect(text).not.toContain("Prochaine recherche"); // french-ok: the rendered line
    expect(html).toContain('data-part="levers/live-dot"');
  });

  it.each([
    ["the size ceiling", refusals({ maxReleaseSizeDecimalGigabytes: 5, causes: [{ cause: "over_size", count: 2 }] }),
      "2 releases au-dessus de la taille maximale (5 Go)."], // french-ok: the rendered words
    ["a freeleech-only tracker", refusals({ freeleechOnlyTrackers: ["c411"], causes: [{ cause: "not_freeleech", count: 2 }] }),
      "2 releases hors freeleech sur C411."], // french-ok: the rendered words
    ["the language", refusals({ causes: [{ cause: "language", count: 2 }] }), "2 trouvées, aucune en français."], // french-ok: the rendered words
  ])("says what %s refused, once the check has ended", async (_cause, refused, words) => {
    held.launched = { runUid: "r" };
    held.run = heldBack({ ...NEW, available: 2, grabbed: 2, unsearched: 0 }, [{ count: 1, refusals: refused }]);
    held.schedulers = [...job(), next];
    expect(await block()).toContain(`2 récupérés. 1 non récupéré — ${words}`); // french-ok: the rendered line
  });

  it("says a grab that took nothing in the words of the follow's card", async () => {
    held.launched = { runUid: "r" };
    held.run = heldBack({ ...NEW, available: 1, grabbed: 0, unsearched: 0 }, [{ count: 1, grabFailed: "client_refused" }]);
    held.schedulers = job();
    expect(await block()).toContain(i18next.t("screens.acquisition.grabFailed.client_refused"));
  });

  it("says a failed search once, beside what was detected, and leaves no figure waiting", async () => {
    held.launched = { runUid: "r" };
    held.run = heldBack({ ...NEW, available: 0, grabbed: 0, unsearched: 0 }, [{ count: 3, inconclusive: true }],
      { outcome: "error", error: "raw", errorCode: "search_inconclusive", errorParams: null });
    held.schedulers = job();
    const text = await block();
    expect(text).toContain("elle a échoué"); // french-ok: the rendered line
    expect(text).toContain("La recherche n'a rien pu conclure"); // french-ok: the rendered line
    expect(text).toContain("3 nouveaux films ou épisodes détectés, 0 disponible, 0 récupéré."); // french-ok: the rendered line
    expect(text).not.toContain("La dernière recherche n'a rien conclu"); // french-ok: the rendered line
    expect(text).not.toContain("En cours"); // french-ok: the rendered line
  });

  it("says a check cut on its way interrupted, with what it had done and what is left to the next search", async () => {
    held.launched = { runUid: "r" };
    held.run = detection(FOUND, { outcome: "killed" });
    held.schedulers = [...job(), next];
    const text = await block();
    expect(text).toContain("elle a été interrompue."); // french-ok: the rendered line
    expect(text).toContain("1 disponible, 0 récupéré, 2 pas encore cherchés. Prochaine recherche automatique"); // french-ok: the rendered line
    expect(text).not.toContain("En cours"); // french-ok: the rendered line
  });
});

describe("what a tap does, above the button", () => {
  const account = (...rights: string[]) => ({ id: "a", forbiddenWrites: [], role: { id: "r", name: "R", kind: "ordinary", rights } });

  it.each([
    ["any", ["pipeline.control", "acquisition.pilot.any"], true],
    ["own", ["pipeline.control", "acquisition.pilot.own"], true],
    ["detects", ["pipeline.control"], true],
    ["refused", ["acquisition.pilot.any"], false],
  ])("is « %s » for the rights %j", async (scope, rights, offered) => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job();
    held.account = account(...rights);
    const { html, text } = await drawn();
    held.account = undefined;
    // NOT OFFERED, NOT SAID: an act the account does not hold is not shown (product-intent § 17).
    if (offered) expect(text).toContain(i18next.t(`screens.system.watchEffect.${scope}`));
    else expect(html).not.toContain("levers/watch-effect");
    expect(html.includes("data-watch-now")).toBe(offered);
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
    // The last pass is read for its reason, never for its figures.
    expect([...new Set(held.read)]).toEqual([undefined, "r"]);
  });

  it("reads the last pass from the job the server names, never from a page of the history", async () => {
    held.launched = undefined;
    held.run = detection(OWNED);
    held.schedulers = job({ lastRunUid: "run-of-last-month" });
    held.read = [];
    expect(await block()).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
    expect([...new Set(held.read)]).toEqual([undefined, "run-of-last-month"]);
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
    held.run = detection(OWNED, { outcome: "error" });
    held.schedulers = job({ lastOutcome: "error", lastRunUid: "failed-run" });
    expect((await drawn()).html).toContain('data-run="failed-run"');
    held.run = detection(OWNED);
    held.schedulers = job();
    expect((await drawn()).html).not.toContain("data-run=");
  });
});
