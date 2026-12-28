// A lever of Système says at the tap that it was taken, and a second tap asks nothing twice.
//
// WHAT MAKES THIS NON-VACUOUS. The registered verbs are run as a press runs them, over a write the test holds
// open: the section is RENDERED while the write is out. « Mettre le rangement en pause » kept its idle face until the
// reads came back, and each further press sent the pause again.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const net = vi.hoisted(() => ({
  sent: [] as string[],
  open: [] as { resolve: (answer: unknown) => void; reject: (failure: unknown) => void }[],
  verbs: new Map<string, (value: string) => void>(),
  toasts: [] as string[],
}));
const LOCKS = {
  pipelineLock: { held: true, ageS: 4, stale: false, pid: 1, holder: null, command: null, runUid: null },
  sentinels: { pause: false, pauseAgeS: null },
  sweep: { status: "ready", orphans: [] },
};
const PIPELINE = { state: "running", watcherEnabled: false, watcherDown: false, watcherConfigured: true };

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const address = options.queryKey[0];
    const data = address === "/api/v1/maintenance/locks" ? LOCKS : address === "/api/v1/pipeline/status" ? PIPELINE : undefined;
    return { data, isError: false, isPending: false, isFetching: false, error: null, refetch: vi.fn() };
  },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ phase: "ready", scen: "" }), useStoreContent: () => 0 }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => void net.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (_method: string, address: string) => {
    net.sent.push(address);
    return new Promise((resolve, reject) => { net.open.push({ resolve, reject }); });
  },
}));

const { Levers } = await import("./levers");
const { flightOf, forgetFlights } = await import("../../lib/acts-in-flight");

/** The section as it is drawn now. */
const drawn = () => renderToStaticMarkup(createElement(Levers));
/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 10; turn += 1) await Promise.resolve(); };

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  net.sent.length = 0;
  net.open.length = 0;
  net.toasts.length = 0;
  forgetFlights();
  PIPELINE.state = "running";
});

describe("« Mettre le rangement en pause »", () => {
  it("says what it pauses and what goes on", () => {
    expect(drawn()).toContain(i18next.t("screens.system.pauseScope").replaceAll("'", "&#x27;"));
  });

  it.each(["idle", "running", "queued"])("is offered whatever runs, nothing included (%s)", (state) => {
    PIPELINE.state = state;
    expect(drawn()).toContain(i18next.t("screens.system.pauseAll"));
    expect(drawn().includes(i18next.t("screens.system.nothingRunning"))).toBe(state === "idle");
  });

  it("turns busy with words at the tap, sends once, and comes back when the answer lands", async () => {
    const idle = drawn();
    expect(idle).toContain(i18next.t("screens.system.pauseAll"));

    net.verbs.get("pipeline-pause")!("");
    net.verbs.get("pipeline-pause")!("");
    net.verbs.get("watcher")!("on");

    expect(net.sent).toEqual(["/api/v1/pipeline/pause"]);
    const busy = drawn();
    expect(i18next.exists("screens.system.leverAsked.pause")).toBe(true);
    expect(busy).toContain(i18next.t("screens.system.leverAsked.pause"));
    expect(busy).not.toContain(`>${i18next.t("screens.system.pauseAll")}<`);
    // EVERY LEVER WAITS FOR THE ONE THAT IS OUT: both buttons are off.
    expect(busy.match(/disabled=""/g)).toHaveLength(2);

    net.open[0].resolve(undefined);
    await settled();
    expect(flightOf("pipeline-lever")).toBeUndefined();
    expect(drawn()).toContain(`>${i18next.t("screens.system.pauseAll")}<`);
  });

  it("is given back, its refusal said, when the server refuses", async () => {
    net.verbs.get("pipeline-pause")!("");
    net.open[0].reject({ status: 409, body: { code: "pipeline.not_running" } });
    await settled();

    expect(net.toasts).toHaveLength(1);
    expect(drawn()).not.toContain('disabled=""');
  });
});

describe("« Vérifier les nouveautés maintenant »", () => {
  it("turns busy with words at the tap and sends once", async () => {
    net.verbs.get("watch-now")!("");
    net.verbs.get("watch-now")!("");

    expect(net.sent).toEqual(["/api/v1/acquisition/detect"]);
    expect(i18next.exists("screens.system.watchAsked")).toBe(true);
    expect(drawn()).toContain(i18next.t("screens.system.watchAsked"));

    net.open[0].reject(new TypeError("Failed to fetch"));
    await settled();
    expect(drawn()).toContain(`>${i18next.t("screens.system.watchNow")}<`);
    // THE « ⋮ » SHEET DRAWS NO BLOCK: a refusal it did not say read as a check taken.
    expect(net.toasts).toHaveLength(1);
    expect(net.toasts[0]).not.toBe(i18next.t("verbs.system.watchLaunched"));
  });

  it("says that what it detects is searched and taken at once", async () => {
    net.verbs.get("watch-now")!("");
    net.open[0].resolve({ runUid: "r" });
    await settled();
    expect(net.toasts).toEqual([i18next.t("verbs.system.watchLaunched")]);
  });
});
