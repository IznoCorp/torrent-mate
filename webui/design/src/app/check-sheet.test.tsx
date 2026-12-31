// The « ⋮ » sheet of Acquisitions follows the check its own button starts, while it stays open.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet is produced ONCE, as the panel host holds it from the tap that opened it, and
// that one descriptor is drawn again after each thing that happens: the tap, the refusal, the run that goes and the
// run that ends. Dev reading of 2026-12-26 at 390 px: over a slow network the button did not change, a refused ask
// said nothing, and « Dernière vérification » kept the hour of the opening after the run had ended.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import { forgetGestures } from "../lib/one-gesture";

const net = vi.hoisted(() => ({
  open: [] as { resolve: (answer: unknown) => void; reject: (failure: unknown) => void }[],
  verbs: new Map<string, (value: string) => void>(),
  toasts: [] as string[],
}));

vi.mock("../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/verbs")>()),
  registerVerb: (name: string, act: (value: string) => void) => void net.verbs.set(name, act),
}));
vi.mock("../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/store-access")>()),
  useUiState: () => ({ page: "acq" }),
}));
vi.mock("../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) },
}));
vi.mock("../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/query-client")>();
  return {
    ...actual,
    // A LIVE BINDING, which a spread would freeze before the cache is installed.
    get sharedQueryClient() { return actual.sharedQueryClient; },
    send: () => new Promise((resolve, reject) => { net.open.push({ resolve, reject }); }),
  };
});

await import("../features/acquisition/panel-more");
await import("../features/system/detection-block");
const { PanelContent } = await import("../ui/panel");
const { producerFor } = await import("../ui/panel/contract");
const { WatchBlock } = await import("../features/system/watch");
const { installSharedQueryClient } = await import("../lib/query-client");
const { forgetFlights } = await import("../lib/acts-in-flight");
const { momentOf } = await import("../lib/clock");

const SCHEDULERS = ["/api/v1/maintenance/schedulers"];
const HISTORY = "/api/v1/pipeline/history";
const BEFORE = 1_786_323_600;
const AFTER = BEFORE + 14_400;
const NEXT = AFTER + 3600;

let client: QueryClient;

/** The detection's job as the schedulers name it, its last pass and how it ended. */
const job = (lastAt: number | null, lastOutcome: string | null = "success", nextAt: number | null = NEXT) => [
  { id: "follow-detect", enabled: nextAt !== null, cron: "", lastAt, lastOutcome, lastRunUid: lastAt === null ? null : "old", nextAt, state: "on_time" },
];

/** A detection's run, as `readRun` answers it. */
const run = (runUid: string, at: number, outcome: string, counts: object, extra: object = {}) => ({
  runUid, trigger: "web", dryRun: false, startedAt: new Date(at * 1000).toISOString(), endedAt: null, outcome, durationS: null,
  kind: "maintenance", command: "follow-detect", steps: [{ name: "follow-detect", status: "success", counts }], ...extra,
});

/** The visible text of some markup. */
const text = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/[ \n]+/g, " ");
/** Draws an element over the cache as it is now. */
const drawn = (element: ReturnType<typeof createElement>): string =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, element));

/** Opens the sheet once, and answers what draws that same sheet again. */
function opened(): () => string {
  const descriptor = producerFor("more")!("", { held: (key) => client.getQueryData(key) });
  return () => drawn(createElement(PanelContent, { descriptor: descriptor! }));
}

/** The sheet's « Vérifier maintenant » button. */
const button = (html: string): string => html.match(/<button[^>]*data-watch-now=""[^>]*>.*?<\/button>/)?.[0] ?? "";
/** The line that says where the check stands. */
const line = (html: string): string => text(html.match(/data-part="levers\/figures">.*?<\/div>/)?.[0] ?? "").replace('data-part="levers/figures">', "");
/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 20; turn += 1) await Promise.resolve(); };

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  net.open.length = 0;
  net.toasts.length = 0;
  forgetFlights();
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  installSharedQueryClient(client);
  client.setQueryData(SCHEDULERS, job(BEFORE));
  client.setQueryData([HISTORY, "old"], run("old", BEFORE, "success", { detected: 4, enqueued: 0, skipped_owned: 4 }));
});

describe("the « ⋮ » sheet, open while its check goes", () => {
  it("turns its button busy with words at the tap, before any answer", () => {
    const sheet = opened();
    expect(button(sheet())).toContain(i18next.t("panels.standby.runNow"));
    expect(button(sheet())).not.toContain('disabled=""');

    net.verbs.get("watch-now")!("");

    expect(button(sheet())).toContain('disabled=""');
    expect(button(sheet())).toContain(i18next.t("screens.system.watchAsked"));
  });

  it("says that the ask failed, on the sheet and in a message, and gives the button back", async () => {
    const sheet = opened();
    net.verbs.get("watch-now")!("");
    net.open[0].reject({ status: 500, body: {} });
    await settled();

    expect(text(sheet())).toContain(i18next.t("screens.system.watchFailed"));
    expect(net.toasts).toHaveLength(1);
    expect(button(sheet())).toContain(i18next.t("panels.standby.runNow"));
    expect(button(sheet())).not.toContain('disabled=""');
  });

  it("follows the run to its end: running with its figures, then its own hour and the three figures", async () => {
    const sheet = opened();
    expect(text(sheet())).toContain(momentOf(BEFORE));
    net.verbs.get("watch-now")!("");
    net.open[0].resolve({ runUid: "new" });
    await settled();
    // BUSY WHILE ITS CHECK GOES: given back at the answer, each press sent the ask again (play of 2026-12-27).
    expect(button(sheet())).toContain('disabled=""');
    net.verbs.get("watch-now")!("");
    expect(net.open).toHaveLength(1);
    // ACCEPTED, ITS RUN NOT READ YET: the previous check's hour stood there as if nothing had been asked.
    expect(text(sheet())).toContain(i18next.t("screens.system.watchAsked"));
    expect(text(sheet())).not.toContain(momentOf(BEFORE));

    const found = { detected: 3, enqueued: 3, skipped_owned: 0 };
    client.setQueryData([HISTORY, "new"], run("new", AFTER, "running", { ...found, available: 1, grabbed: 0, unsearched: 2 }));
    expect(text(sheet())).toContain("En cours… 3 nouveaux films ou épisodes détectés, 1 disponible, 0 récupéré"); // french-ok: the rendered line
    expect(button(sheet())).toContain('disabled=""');
    net.verbs.get("watch-now")!("");
    expect(net.open).toHaveLength(1);

    client.setQueryData([HISTORY, "new"], run("new", AFTER, "success", { ...found, available: 2, grabbed: 2, unsearched: 0 }));
    const said = text(sheet());
    expect(said).toContain("3 nouveaux films ou épisodes détectés, 2 disponibles, 2 récupérés"); // french-ok: the rendered line
    expect(said).toContain(momentOf(AFTER));
    expect(said).not.toContain(momentOf(BEFORE));
    expect(button(sheet())).not.toContain('disabled=""');
    // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
    forgetGestures();
    net.verbs.get("watch-now")!("");
    expect(net.open).toHaveLength(2);
    expect(said).not.toContain("En cours"); // french-ok: the rendered line
  });

  it("says a run that failed after its start, with why", async () => {
    const sheet = opened();
    net.verbs.get("watch-now")!("");
    net.open[0].resolve({ runUid: "new" });
    await settled();
    client.setQueryData([HISTORY, "new"], run("new", AFTER, "error", {}, { steps: [], error: "raw", errorCode: "config_invalid", errorParams: null }));
    expect(text(sheet())).toContain(i18next.t("screens.system.watchFailed"));
    expect(text(sheet())).toContain(i18next.t("screens.run.errors.config_invalid"));
  });

  it("says word for word what the system page's block says, at each moment", async () => {
    const sheet = opened();
    const same = () => {
      expect(line(sheet())).not.toBe("");
      expect(line(sheet())).toBe(line(drawn(createElement(WatchBlock))));
    };
    same();
    net.verbs.get("watch-now")!("");
    net.open[0].resolve({ runUid: "new" });
    await settled();
    for (const outcome of ["queued", "running", "success", "error", "killed"]) {
      client.setQueryData([HISTORY, "new"], run("new", AFTER, outcome, { enqueued: 1, available: 0, grabbed: 0, unsearched: 1 }));
      same();
    }
  });
});

// READ, NOT DECLARED (preprod D-01, § 13): the sheet once printed two constants, « il y a 22 min » and « dans 38 min ».
describe("the « ⋮ » sheet at rest", () => {
  it("says the last pass and the next one the scheduler names, and moves with the read while it is open", () => {
    const sheet = opened();
    expect(text(sheet())).toContain(momentOf(BEFORE));
    expect(text(sheet())).toContain(momentOf(NEXT));
    client.setQueryData(SCHEDULERS, job(BEFORE, "success", NEXT + 86_400));
    expect(text(sheet())).toContain(momentOf(NEXT + 86_400));
    expect(text(sheet())).not.toMatch(/il y a 22 min|dans 38 min/); // french-ok: the retired constants, asserted absent
  });

  it("claims nothing the read does not hold: no pass yet, and a detection that is off", () => {
    client.setQueryData(SCHEDULERS, job(null, null, null));
    const said = text(opened()());
    expect(said).toContain(i18next.t("screens.system.watchIdle"));
    expect(said).toContain(i18next.t("panels.standby.noNext"));
  });

  it.each([["error", "watchLastFailed"], ["killed", "watchLastKilled"], ["incomplete", "watchLastIncomplete"]])(
    "says a last pass that ended %s as such", (outcome, key) => {
      client.setQueryData(SCHEDULERS, job(BEFORE, outcome));
      client.removeQueries({ queryKey: [HISTORY, "old"] });
      expect(text(opened()())).toContain(i18next.t(`screens.system.${key}`, { when: momentOf(BEFORE) }));
    });

  it.each([
    ["any", ["pipeline.control", "acquisition.pilot.any"], true],
    ["own", ["pipeline.control", "acquisition.pilot.own"], true],
    ["detects", ["pipeline.control"], true],
    ["refused", ["acquisition.pilot.own"], false],
  ])("says what a tap does, « %s », to the rights %j, once the account is read, and offers its button: %s", (scope, rights, offered) => {
    const sheet = opened();
    expect(sheet()).not.toContain("sheet/check-effect");
    client.setQueryData(["/api/v1/auth/me"], { id: "a", forbiddenWrites: [], role: { id: "r", name: "R", kind: "ordinary", rights } });
    // NOT OFFERED, NOT SAID: an act the account does not hold is not shown (product-intent § 17).
    expect(i18next.exists(`screens.system.watchEffect.${scope}`)).toBe(offered);
    if (offered) expect(text(sheet())).toContain(i18next.t(`screens.system.watchEffect.${scope}`));
    else expect(sheet()).not.toContain("sheet/check-effect");
    expect(button(sheet()) !== "").toBe(offered);
  });
});
