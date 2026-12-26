// The restart: what its question says of the work under way, and the one message shown while it runs.
//
// WHAT THIS HOLDS. A restart asked on dev killed a running indexing its question had not named, saying of any work
// that it « reprendra où elle s'est arrêtée »; while it ran, the frame said in red that the connection was lost, and
// « Service redémarré » stood over a notice that still said a restart was owed (played on 2026-12-26).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { SETTINGS_STATE } from "./state";

const net = vi.hoisted(() => ({
  answers: [] as (() => unknown)[],
  asked: [] as string[],
  dialogs: [] as unknown[],
  toasts: [] as string[],
  reconnections: 0,
  condition: "connected",
  heard: new Set<() => void>(),
}));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("held"),
  read: async (path: string) => {
    net.asked.push(path);
    return net.answers.shift()!();
  },
  send: async () => ({ ok: true }),
  sharedQueryClient: { invalidateQueries: async () => undefined },
  isRequestFailure: () => false,
  onReplayed: vi.fn(),
  heldWrites: () => 0,
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) }, redraw: vi.fn(),
  dialog: { open: (descriptor: unknown) => net.dialogs.push(descriptor), close: vi.fn() },
  panel: {}, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/relay", () => ({ reconnectNow: () => { net.reconnections += 1; } }));
vi.mock("../../lib/relay-condition", () => ({
  readCondition: () => ({ condition: net.condition }),
  subscribeToCondition: (listener: () => void) => {
    net.heard.add(listener);
    return () => net.heard.delete(listener);
  },
}));

const { askToRestart } = await import("./restart-question");
const { restartService } = await import("./restart");
const { onEditsWritten } = await import("../../lib/pending-edits-door");
const { restartUnderWay } = await import("../../lib/restart-under-way");

/** Asks for the restart over some runs, and reads the question. */
async function questionOver(answer: () => unknown): Promise<string> {
  net.answers.push(answer);
  await askToRestart();
  const { body } = net.dialogs.at(-1) as DialogDescriptor;
  return body.map((block) => block.type === "paragraph" ? block.runs.map((run) => run.text).join("")
    : block.type === "warning" ? `! ${block.strong} ${block.text}` : "?").join("\n");
}

const run = (kind: string, fate: string, command: string | null = null, dryRun = false) => ({ kind, command, dryRun, fate });

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  net.answers.length = 0;
  net.asked.length = 0;
  net.dialogs.length = 0;
  net.toasts.length = 0;
  net.reconnections = 0;
  net.condition = "connected";
  net.heard.clear();
  SETTINGS_STATE.restarting = false;
});

describe("the question asked before a restart", () => {
  it("names the maintenance command it stops, and says it does not resume", async () => {
    const said = await questionOver(() => ({ running: [
      run("tunnel", "resumes"), run("maintenance", "stopped", "library-index"), run("tunnel", "resumes"),
    ] }));

    expect(net.asked).toEqual(["/api/v1/config/restart-web"]);
    const lines = said.split("\n").slice(1);
    expect(lines[0]).toMatch(/^! « .+ » est en cours : le redémarrage l'arrête, et l'opération ne reprend pas/); // french-ok: the rendered copy
    expect(lines[0]).not.toContain("library-index");
    expect(lines[1]).toMatch(/2 fois est en cours : .+ reprend d'elle-même là où elle en était/); // french-ok: the rendered copy
    expect(lines).toHaveLength(2);
  });

  it("says what goes on, and says nothing is interrupted when nothing runs", async () => {
    expect(await questionOver(() => ({ running: [run("pipeline", "continues")] })))
      .toContain("Un passage du pipeline est en cours et continue pendant le redémarrage."); // french-ok: the rendered copy
    const idle = await questionOver(() => ({ running: [] }));
    expect(idle).toContain("Rien n'est en cours"); // french-ok: the rendered copy
    expect(idle).not.toContain("reprendra");
  });

  it("is asked all the same when the server cannot say, and says so", async () => {
    const said = await questionOver(() => { throw new TypeError("Failed to fetch"); });

    expect(said).toContain("! Travail en cours inconnu."); // french-ok: the rendered copy
    expect((net.dialogs.at(-1) as DialogDescriptor).actions[0].target).toEqual({ "data-confirmrestart": "1" });
  });

  it("is asked once for two taps", async () => {
    net.answers.push(() => ({ running: [] }));
    await Promise.all([askToRestart(), askToRestart()]);
    expect(net.dialogs).toHaveLength(1);
  });
});

describe("a restart under way", () => {
  it("is said over only once the pages it governs have read again and the connection is back", async () => {
    vi.useFakeTimers();
    try {
      let read = () => {};
      onEditsWritten(() => new Promise<void>((resolve) => { read = resolve; }));
      net.answers.push(() => ({ restartRequired: false }));
      net.condition = "lost";

      const restarted = restartService();
      expect(restartUnderWay()).toBe(true);
      await vi.advanceTimersByTimeAsync(3_000);
      expect(net.reconnections).toBe(1);
      expect(net.toasts).toEqual([]);

      net.condition = "connected";
      for (const listener of [...net.heard]) listener();
      await vi.advanceTimersByTimeAsync(10);
      expect(net.toasts).toEqual([]);
      expect(restartUnderWay()).toBe(true);

      read();
      await vi.advanceTimersByTimeAsync(10);
      await restarted;
      expect(net.toasts).toEqual([i18next.t("screens.settings.restartDone")]);
      expect(restartUnderWay()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("is one sentence on the bar, which no longer says one is needed", async () => {
    const { RestartBar } = await import("./banners");
    const draw = () => renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
      createElement(RestartBar, { status: { restartRequired: true, restartAvailable: true, files: [], processes: [] } as never })));

    expect(draw()).toContain("Redémarrage nécessaire"); // french-ok: the rendered copy
    SETTINGS_STATE.restarting = true;
    const under = draw();
    expect(under).toContain(i18next.t("screens.settings.restarting"));
    expect(under).not.toContain("Redémarrage nécessaire"); // french-ok: the rendered copy
    expect(under).not.toContain("data-restart");
  });
});
