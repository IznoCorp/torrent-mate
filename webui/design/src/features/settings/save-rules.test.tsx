// The rules of a configuration write: one save in flight; only what was sent and written leaves the
// pending edits; a pinned version is renewed only by a write this interface made over it; what is held
// offline is not said saved, and a conflict at replay is said; a refusal names its settings and keeps
// the others; a conflict is said wherever the save bar stands.
//
// WHAT MAKES THIS NON-VACUOUS. The real `send()`, outbox and query cache run over a stand-in engine
// that compares digests as the engine does and moves one at each write, so a stale version really
// conflicts and a held write really departs.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { departAll, forgetOutbox, refusedDepartures } from "../../app/outbox";
import type { Envelope } from "../../app/outbox-store";
import { pendingEdits } from "../../lib/pending-edits-door";
import { createQueryClient, installSharedQueryClient } from "../../lib/query-client";
import { SaveBar } from "./banners";
import { changeSetting } from "./pending-edits";
import { settingsVerbs } from "./panel-setting";
import { settingsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";
import "./verbs";
import "../trackers/cross-seed-verbs";

const held = vi.hoisted(() => new Map<string, Envelope>());
const said = vi.hoisted(() => [] as string[]);
const verbs = vi.hoisted(() => new Map<string, (value: string) => void>());
const shown = vi.hoisted(() => ({ page: "cfg" }));

// THE STORAGE IS NOT WHAT IS READ HERE: the stand-in document holds no IndexedDB.
vi.mock("../../app/outbox-store", () => ({
  keep: async (envelope: Envelope) => {
    held.set(envelope.key, envelope);
    return true;
  },
  waiting: async () => [...held.values()].sort((left, right) => left.order - right.order),
  forget: async (key: string) => {
    held.delete(key);
  },
  forgetEverything: async () => {
    held.clear();
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn(), redraw: vi.fn() },
  dialog: { open: vi.fn(), close: vi.fn() }, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => verbs.set(name, act),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ forbidden: [], holds: () => true }),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn(), read: () => ({ state: shown, version: 0 }) },
  useStoreContent: (select: (content: unknown) => unknown) => select({ state: shown, version: 0 }),
}));

const FREE = "thresholds:thresholds.free";
const DISK = "thresholds:thresholds.disk";
const ACTIVE = "tracker:tracker.providers.a.enabled";

type File = { version: number; values: Record<string, unknown> };

/** The stand-in engine: two files, each with the version a write compares against. */
let engine: {
  files: Record<string, File>;
  writes: { file: string; body: { edits: Record<string, unknown>; digest: string } }[];
  offline: boolean;
  /** While set, a write is answered only once it resolves. */
  gate: Promise<void> | null;
  /** While set, a write is refused with these params. */
  invalid: { keys: string[]; codes: string[] } | null;
};

const digest = (name: string) => `${name}-${engine.files[name].version}`;

/** Another operator's write: the file moves under whoever read it. */
function writtenElsewhere(name: string): void {
  engine.files[name].version += 1;
}

function answer(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

async function fakeFetch(path: string, options: RequestInit = {}): Promise<Response> {
  if (engine.offline) throw new TypeError("Failed to fetch");
  if (path === "/api/v1/config/schema") {
    const names = Object.keys(engine.files);
    return answer([{
      id: "acquisition", fileNames: names, files: names.map((name) => ({ name, digest: digest(name) })),
      settings: names.flatMap((file) => Object.entries(engine.files[file].values)
        .map(([key, raw]) => ({ file, key, type: typeof raw === "number" ? "number" : "boolean", raw }))),
    }]);
  }
  if (path === "/api/v1/config/status") return answer({ restartRequired: false, processes: [] });
  if (path === "/api/v1/config/restart-web") {
    return answer({ status: 409, title: "refused", detail: "refused", code: "restart.not_configured" }, 409);
  }
  const file = path.replace("/api/v1/config/files/", "").split("?")[0];
  const body = JSON.parse(options.body as string) as { edits: Record<string, unknown>; digest: string };
  engine.writes.push({ file, body });
  await engine.gate;
  if (engine.invalid !== null) {
    return answer(
      { status: 422, title: "invalid", detail: "invalid", code: "configuration.invalid", params: engine.invalid }, 422);
  }
  if (body.digest !== digest(file)) return answer({ restartRequired: false, conflict: true });
  Object.assign(engine.files[file].values, body.edits);
  writtenElsewhere(file);
  return answer({ restartRequired: false, conflict: false });
}

let client: ReturnType<typeof createQueryClient>;
const read = () => client.fetchQuery({ ...settingsQuery, staleTime: 0 });

/** Holds every write until the answer is asked for. */
function gated(): () => void {
  let open = () => {};
  engine.gate = new Promise<void>((resolve) => {
    open = resolve;
  });
  return () => {
    engine.gate = null;
    open();
  };
}

const writtenOnce = () => vi.waitFor(() => expect(engine.writes.length).toBeGreaterThan(0));
const savedWords = () => i18next.t("panels.setting.savedToast", { files: "thresholds.json5" });

/** The text of what a component draws, in French. */
function textOf(component: () => ReactElement | null): string {
  return renderToStaticMarkup(createElement(component)).replace(/<[^>]*>/g, " ")
    .replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  engine = {
    files: {
      thresholds: { version: 0, values: { "thresholds.free": 10, "thresholds.disk": 20 } },
      tracker: {
        version: 0,
        values: { "tracker.providers.a.enabled": false, "tracker.providers.b.accepts_uploads": false },
      },
    },
    writes: [], offline: false, gate: null, invalid: null,
  };
  vi.stubGlobal("fetch", fakeFetch);
  await forgetOutbox();
  said.length = 0;
  shown.page = "cfg";
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.refused.clear();
  SETTINGS_STATE.sent.clear();
  SETTINGS_STATE.saving = null;
  SETTINGS_STATE.conflict = false;
  SETTINGS_STATE.conflictFiles = [];
  client = createQueryClient();
  installSharedQueryClient(client);
  await read();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the version pinned at a file's first pending edit", () => {
  it("is the one the save carries, however often the file is read again", async () => {
    changeSetting(FREE, 41);
    writtenElsewhere("thresholds");
    await read();
    changeSetting(DISK, 42);
    await settingsVerbs.save();

    expect(engine.writes[0].body.digest).toBe("thresholds-0");
    expect(SETTINGS_STATE.conflictFiles).toEqual(["thresholds"]);
  });
});

describe("a save in flight", () => {
  it("keeps a value retyped while it was being written", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const saving = settingsVerbs.save();
    await writtenOnce();
    changeSetting(FREE, 43);
    release();
    await saving;

    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(43);
  });

  it("keeps the file's own value retyped while another was being written over it", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const saving = settingsVerbs.save();
    await writtenOnce();
    changeSetting(FREE, 10);
    release();
    await saving;
    await settingsVerbs.save();

    expect(engine.files.thresholds.values["thresholds.free"]).toBe(10);
  });

  it("does not conflict the next save with itself", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const saving = settingsVerbs.save();
    await writtenOnce();
    changeSetting(DISK, 42);
    release();
    await saving;
    await settingsVerbs.save();

    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
    expect(engine.files.thresholds.values["thresholds.disk"]).toBe(42);
  });

  it("is the only one: a second press sends nothing, and the button is closed", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const first = settingsVerbs.save();
    const second = settingsVerbs.save();
    await writtenOnce();
    expect(renderToStaticMarkup(createElement(SaveBar))).toMatch(/<button[^>]*disabled[^>]*data-save/);
    release();
    await Promise.all([first, second]);

    expect(engine.writes).toHaveLength(1);
    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
  });
});

describe("a tracker switch, written at once", () => {
  beforeEach(() => {
    client.setQueryData(["/api/v1/trackers"], [{ name: "b", crossSeed: { enabled: false, acceptsUploads: false } }]);
  });
  const done = () => i18next.t("verbs.crossSeed.uploadsOnDone", { tracker: "b" });

  it("renews the version pinned for the pending edit of the same file", async () => {
    changeSetting(ACTIVE, true);
    verbs.get("uploads-switch")!("b");
    await vi.waitFor(() => expect(said).toContain(done()));
    await settingsVerbs.save();

    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
    expect(engine.files.tracker.values["tracker.providers.a.enabled"]).toBe(true);
  });

  it("leaves another operator's write a conflict", async () => {
    changeSetting(ACTIVE, true);
    writtenElsewhere("tracker");
    await read();
    verbs.get("uploads-switch")!("b");
    await vi.waitFor(() => expect(said).toContain(done()));
    await settingsVerbs.save();

    expect(SETTINGS_STATE.conflictFiles).toEqual(["tracker"]);
  });

  it("says a conflict, and neither done nor switched", async () => {
    writtenElsewhere("tracker");
    const { switchedThisVisit } = await import("../trackers/cross-seed-verbs");
    switchedThisVisit.clear();
    verbs.get("uploads-switch")!("b");
    await vi.waitFor(() => expect(said.length).toBeGreaterThan(0));
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(said).toEqual([i18next.t("verbs.crossSeed.conflict")]);
    expect(switchedThisVisit.size).toBe(0);
  });

  it("says a held switch held, never done", async () => {
    engine.offline = true;
    verbs.get("uploads-switch")!("b");
    await vi.waitFor(() => expect(said.length).toBeGreaterThan(0));
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(said).toEqual([i18next.t("verbs.crossSeed.held")]);
  });
});

describe("a save held offline", () => {
  it("keeps the edits, says them held and not saved, and sends them once", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    await settingsVerbs.save();

    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    expect(held.size).toBe(1);
    expect(said).not.toContain(savedWords());
    expect(said).toContain(i18next.t("panels.setting.heldToast", { files: "thresholds.json5" }));
  });

  it("lets go of what the replay wrote, and keeps what was retyped since", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, 42);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(DISK, 44);
    engine.offline = false;
    await departAll();

    await vi.waitFor(() => expect([...SETTINGS_STATE.modifs.keys()]).toEqual([DISK]));
    expect(said).toContain(savedWords());
    await settingsVerbs.save();
    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
    expect(engine.files.thresholds.values["thresholds.disk"]).toBe(44);
  });

  it("says a conflict met at replay, and keeps the edits", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    writtenElsewhere("thresholds");
    engine.offline = false;
    await departAll();

    await vi.waitFor(() => expect(SETTINGS_STATE.conflictFiles).toEqual(["thresholds"]));
    expect(said).toContain(i18next.t("screens.settings.replayConflict", { files: "thresholds.json5" }));
    expect(refusedDepartures()).toHaveLength(1);
    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
  });
});

describe("a configuration the engine will not take", () => {
  it("names and drops the settings of params.keys, and keeps the others", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, -1);
    engine.invalid = { keys: ["thresholds.disk"], codes: ["greater_than"] };
    await settingsVerbs.save();

    expect([...SETTINGS_STATE.modifs.keys()]).toEqual([FREE]);
    expect([...SETTINGS_STATE.refused.keys()]).toEqual([DISK]);
  });

  it.each([["isolation", ""], ["overridden_locally", "thresholds.free"], ["whole", ""]])(
    "says a %s refusal in its own words",
    async (reason, key) => {
      changeSetting(FREE, 41);
      engine.invalid = { keys: [key], codes: [reason === "whole" ? "value_error" : reason] };
      await settingsVerbs.save();

      const refusal = [...SETTINGS_STATE.refused.values()][0];
      const { writeRefusalWords } = await import("../../lib/refusal");
      expect(writeRefusalWords(refusal)).toBe(i18next.t(`settings.invalidReasons.${reason}`));
    },
  );

  it("keeps every edit on a refusal of the configuration as a whole, said on the setting's row too", async () => {
    changeSetting(FREE, 41);
    engine.invalid = { keys: [""], codes: ["value_error"] };
    await settingsVerbs.save();

    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    expect(pendingEdits()!.refusal(FREE)?.code).toBe("configuration.invalid");
  });
});

describe("a conflict, wherever the save bar stands", () => {
  it("is said by the bar on a page that draws no settings notice", async () => {
    changeSetting(ACTIVE, true);
    writtenElsewhere("tracker");
    await settingsVerbs.save();
    shown.page = "trackers";

    expect(textOf(SaveBar)).toContain("tracker.json5 a changé sur le disque"); // french-ok: the rendered words
    expect(renderToStaticMarkup(createElement(SaveBar))).toContain("data-reloadsettings");
  });

  it("is left to the page's notices on the settings page", async () => {
    changeSetting(ACTIVE, true);
    writtenElsewhere("tracker");
    await settingsVerbs.save();

    expect(textOf(SaveBar)).not.toContain("a changé sur le disque"); // french-ok: the rendered words
  });
});

describe("a restart refused", () => {
  it("is said by its code, never as done", async () => {
    await settingsVerbs.restart();

    expect(said).toEqual([i18next.t("refusals.restart.not_configured")]);
  });
});
