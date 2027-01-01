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
import { QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { departAll, forgetOutbox, outboxDepth, refusedDepartures } from "../../app/outbox";
import type { Envelope } from "../../app/outbox-store";
import { pendingEdits } from "../../lib/pending-edits-door";
import { createQueryClient, installSharedQueryClient, onReplayed } from "../../lib/query-client";
import { SaveBar, SettingsBanners } from "./banners";
import { heldSaveFollowed } from "./held-save";
import { changedElsewhere, changeSetting } from "./pending-edits";
import { settingsVerbs } from "./panel-setting";
import { settingLabel } from "./labels";
import { heldSettings, settingsQuery, writeConfigurationFile } from "./queries";
import { NotSaved } from "./field-refusal";
import { SETTINGS_STATE, savedRefusal } from "./state";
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
  /** While set, a write that carries one of these keys is refused with these params, and any write for a key left empty. */
  invalid: { keys: string[]; codes: string[]; limits?: string[] } | null;
  /** While set, a write is refused with this code and these params. */
  refusal: { code: string; params?: Record<string, string> } | null;
  /** While set, a write is answered with this body under this status: a proxy's own page, or JSON of its own shape. */
  broken: { status: number; body: string } | null;
  /** Whether a write taken answers that a restart is owed. */
  restart: boolean;
  /** While set, the catalogue cannot be read. */
  unread: boolean;
  /** What each key already applied was answered: a re-send gets the first answer. */
  applied: Map<string, unknown>;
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
    if (engine.unread) throw new TypeError("Failed to fetch");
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
  const key = new Headers(options.headers).get("idempotency-key") ?? "";
  if (engine.applied.has(key)) return answer(engine.applied.get(key));
  const body = JSON.parse(options.body as string) as { edits: Record<string, unknown>; digest: string };
  engine.writes.push({ file, body });
  await engine.gate;
  if (engine.broken !== null) return new Response(engine.broken.body, { status: engine.broken.status });
  if (engine.invalid?.keys.some((key) => key === "" || key in body.edits)) {
    return answer(
      { status: 422, title: "invalid", detail: "invalid", code: "configuration.invalid", params: engine.invalid }, 422);
  }
  const about = engine.refusal?.params?.key
    ?? (engine.refusal?.params?.tracker === undefined ? undefined : `tracker.providers.${engine.refusal.params.tracker}.enabled`);
  if (engine.refusal !== null && (about === undefined || about in body.edits)) return answer({ status: 422, title: "refused", detail: "refused", ...engine.refusal }, 422);
  if (body.digest !== digest(file)) return answer({ restartRequired: false, conflict: true });
  Object.assign(engine.files[file].values, body.edits);
  writtenElsewhere(file);
  engine.applied.set(key, { restartRequired: engine.restart, conflict: false });
  return answer(engine.applied.get(key));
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
        values: {
          "tracker.providers.a.enabled": false, "tracker.providers.a.accepts_uploads": false,
          "tracker.providers.b.accepts_uploads": false,
        },
      },
    },
    writes: [], offline: false, gate: null, invalid: null, refusal: null, broken: null, restart: false, unread: false, applied: new Map(),
  };
  vi.stubGlobal("fetch", fakeFetch);
  await forgetOutbox();
  said.length = 0;
  shown.page = "cfg";
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.bases.clear();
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
    // THE ATTRIBUTE, not the class: the button's classes hold « disabled: » at rest too.
    const closed = /<button[^>]* disabled=""[^>]*data-save/;
    const bar = () => renderToStaticMarkup(createElement(SaveBar));
    expect(bar()).toMatch(closed);
    changeSetting(DISK, 42);
    release();
    await Promise.all([first, second]);

    expect(bar()).toContain("data-save");
    expect(bar()).not.toMatch(closed);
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

  it("writes what was retyped since, and lets go of it", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, 42);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(DISK, 44);
    engine.offline = false;
    await departAll();

    await vi.waitFor(() => expect([...SETTINGS_STATE.modifs.keys()]).toEqual([]));
    expect(said).toContain(savedWords());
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
    shown.page = "trackers";
    expect(textOf(SaveBar)).toContain("thresholds.json5 a changé sur le disque"); // french-ok: the rendered words
  });
});

describe("a save that waits, edited again", () => {
  /** What the one entry of the queue carries. */
  const carried = () => [...held.values()].map((one) => (one.body as { edits: Record<string, unknown> }).edits);
  const KEY = "tracker.providers.a.enabled";

  it("sends what the screen shows: the last value, in the one entry", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    const first = [...held.keys()];
    changeSetting(FREE, 43);
    changeSetting(FREE, 44);
    await heldSaveFollowed();
    expect(carried()).toEqual([{ "thresholds.free": 44 }]);
    // ANOTHER BODY IS ANOTHER REQUEST: under the first key the server could answer the first one's answer.
    expect([...held.keys()]).not.toEqual(first);
    engine.offline = false;
    await departAll();

    expect(engine.writes.map((write) => write.body.edits)).toEqual([{ "thresholds.free": 44 }]);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("sends nothing of a switch put back, and nothing waits any more", async () => {
    changeSetting(ACTIVE, true);
    engine.offline = true;
    await settingsVerbs.save();
    expect(carried()).toEqual([{ [KEY]: true }]);
    changeSetting(ACTIVE, false);
    await heldSaveFollowed();

    expect(held.size).toBe(0);
    expect(outboxDepth()).toBe(0);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
    expect(SETTINGS_STATE.sent.size).toBe(0);
    engine.offline = false;
    await departAll();
    expect(engine.writes).toEqual([]);
  });

  it("takes back the one setting put back and leaves the others", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, 42);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(FREE, engine.files.thresholds.values["thresholds.free"]);
    await heldSaveFollowed();
    expect(carried()).toEqual([{ "thresholds.disk": 42 }]);
    engine.offline = false;
    await departAll();

    expect(engine.files.thresholds.values["thresholds.disk"]).toBe(42);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("cancels it from the panel, and says so", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    await settingsVerbs.cancelEdit(FREE);

    expect(said.at(-1)).toBe(i18next.t("panels.setting.cancelledToast"));
    expect(held.size).toBe(0);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("changes nothing in a write that is leaving: the edit waits for the next save", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    engine.offline = false;
    const release = gated();
    const leaving = departAll();
    await writtenOnce();
    changeSetting(FREE, 43);
    await heldSaveFollowed();
    release();
    await leaving;

    expect(engine.writes.map((write) => write.body.edits)).toEqual([{ "thresholds.free": 41 }]);
    expect([...SETTINGS_STATE.modifs]).toEqual([[FREE, 43]]);
  });
});

describe("a file with a write still held", () => {
  beforeEach(() => {
    client.setQueryData(["/api/v1/trackers"], ["a", "b"].map(
      (name) => ({ name, crossSeed: { enabled: false, acceptsUploads: false } })));
  });
  const uploads = (name: string) => engine.files.tracker.values[`tracker.providers.${name}.accepts_uploads`];

  /** Switches one tracker's uploads on while the network is gone, and waits for it to be held. */
  async function switchHeld(name: string): Promise<void> {
    verbs.get("uploads-switch")!(name);
    await vi.waitFor(() => expect([...held.values()].some((one) =>
      `tracker.providers.${name}.accepts_uploads` in (one.body as { edits: object }).edits)).toBe(true));
  }

  /** Holds a write of the same file asked another way (a cross-seed switch that stops its running pairs): it stays apart. */
  async function heldApart(): Promise<void> {
    await writeConfigurationFile(
      "tracker", { "tracker.providers.b.cross_seed": false }, digest("tracker"), "?stopRunningCrossSeeds=true");
  }

  /** Brings the network back, sends what waits, and holds that nothing was taken for a conflict. */
  async function replayedWithoutConflict(): Promise<void> {
    engine.offline = false;
    await departAll();
    expect(held.size).toBe(0);
    expect(refusedDepartures()).toHaveLength(0);
    expect(said).not.toContain(i18next.t("screens.settings.replayConflict", { files: "tracker.json5" }));
    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
  }

  it("takes two switches made offline, both written", async () => {
    engine.offline = true;
    await switchHeld("b");
    await switchHeld("a");
    expect(held.size).toBe(1);
    await replayedWithoutConflict();

    expect([uploads("a"), uploads("b")]).toEqual([true, true]);
  });

  it("takes a switch then a save, both written", async () => {
    changeSetting(ACTIVE, true);
    engine.offline = true;
    await switchHeld("b");
    await settingsVerbs.save();
    await replayedWithoutConflict();

    expect(uploads("b")).toBe(true);
    expect(engine.files.tracker.values["tracker.providers.a.enabled"]).toBe(true);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("takes a save then a switch, both written", async () => {
    changeSetting(ACTIVE, true);
    engine.offline = true;
    await settingsVerbs.save();
    await switchHeld("b");
    await replayedWithoutConflict();

    expect(uploads("b")).toBe(true);
    expect(engine.files.tracker.values["tracker.providers.a.enabled"]).toBe(true);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("takes a switch back out of the write it waited in, once another carries it", async () => {
    engine.offline = true;
    await heldApart();
    await writeConfigurationFile("tracker", { "tracker.providers.b.cross_seed": true }, digest("tracker"));

    // SENT, THE FIRST ONE WOULD STOP PAIRS for a switch that ends where it was.
    expect([...held.values()].map((one) => [one.path.includes("?"), (one.body as { edits: unknown }).edits]))
      .toEqual([[false, { "tracker.providers.b.cross_seed": true }]]);
  });

  it("keeps a later write with the held one when the network is back and nothing has left yet", async () => {
    changeSetting(ACTIVE, true);
    engine.offline = true;
    await switchHeld("b");
    engine.offline = false;
    await settingsVerbs.save();
    await vi.waitFor(() => expect(SETTINGS_STATE.modifs.size).toBe(0));

    expect(refusedDepartures()).toHaveLength(0);
    expect(uploads("b")).toBe(true);
    expect(engine.writes.map((write) => write.body.digest)).toEqual(["tracker-0"]);
  });

  it("keeps a departed write queued until the version it left can be read, then moves the next one", async () => {
    engine.offline = true;
    await heldApart();
    await switchHeld("a");
    engine.offline = false;
    engine.unread = true;
    await departAll();
    expect(held.size).toBe(2);
    expect(refusedDepartures()).toHaveLength(0);
    engine.unread = false;
    await replayedWithoutConflict();

    expect([uploads("a"), engine.files.tracker.values["tracker.providers.b.cross_seed"]]).toEqual([true, false]);
  });

  it("keeps on disk the version the departing write was sent over: a page closed there re-sends the same body", async () => {
    const onDisk: string[][] = [];
    let watching = true;
    onReplayed(() => {
      if (watching) onDisk.push([...held.values()].map((one) => (one.body as { digest: string }).digest));
    });
    engine.offline = true;
    await heldApart();
    await switchHeld("a");
    await replayedWithoutConflict();
    watching = false;

    expect(onDisk[0]).toEqual(["tracker-0", "tracker-1"]);
  });

  it("still conflicts both with a write someone else made meanwhile", async () => {
    engine.offline = true;
    await heldApart();
    await switchHeld("a");
    writtenElsewhere("tracker");
    engine.offline = false;
    await departAll();

    expect(refusedDepartures()).toHaveLength(2);
    expect([uploads("a"), engine.files.tracker.values["tracker.providers.b.cross_seed"]]).toEqual([false, undefined]);
  });
});

describe("a configuration the engine will not take", () => {
  it("drops the setting it names, saves the others of its file at the same tap, and says both", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, -1);
    engine.invalid = { keys: ["thresholds.disk"], codes: ["greater_than"], limits: ["0"] };
    await settingsVerbs.save();

    expect(engine.files.thresholds.values).toMatchObject({ "thresholds.free": 41, "thresholds.disk": 20 });
    expect([...SETTINGS_STATE.modifs.keys()]).toEqual([]);
    expect([...SETTINGS_STATE.refused.keys()]).toEqual([DISK]);
    expect(said).toHaveLength(1);
    expect(said[0]).toContain(i18next.t("settings.invalidReasons.greater_than", { limit: "0" }));
    expect(said[0]).toContain(savedWords());
  });

  it("says each setting's own reason, when it refuses two", async () => {
    changeSetting(FREE, 41);
    changeSetting(DISK, -1);
    engine.invalid = { keys: ["thresholds.free", "thresholds.disk"], codes: ["int_type", "greater_than"], limits: ["", "0"] };
    await settingsVerbs.save();

    expect(savedRefusal(FREE)).toBe(i18next.t("settings.invalidReasons.whole_number"));
    expect(savedRefusal(DISK)).toBe(i18next.t("settings.invalidReasons.greater_than", { limit: "0" }));
    expect(said[0]).toContain(savedRefusal(FREE));
    expect(said[0]).toContain(savedRefusal(DISK));
  });

  it("says the reason under the setting's own field, until it is changed again", async () => {
    changeSetting(DISK, -1);
    engine.invalid = { keys: ["thresholds.disk"], codes: ["greater_than"], limits: ["0"] };
    await settingsVerbs.save();
    const field = () => textOf(() => createElement(NotSaved, { identifier: DISK }));

    expect(field()).toContain(i18next.t("settings.invalidReasons.greater_than", { limit: "0" }).slice(-20));
    changeSetting(DISK, 5);
    expect(field().trim()).toBe("");
  });

  it.each([["isolation", "thresholds.free"], ["isolation_no_scope", "thresholds.free"], ["overridden_locally", "thresholds.free"], ["path_relative", "thresholds.free"], ["whole", ""]])(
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

describe("a refusal that names no list of keys", () => {
  const OTHER = "tracker:tracker.providers.b.accepts_uploads";

  it.each([
    ["a tracker", { code: "tracker.still_failing", params: { tracker: "a", reason: "key_refused" } }, []],
    ["one key", { code: "configuration.password_in_url", params: { key: "tracker.providers.a.enabled" } }, []],
    ["nothing", { code: "configuration.password_in_url" }, [ACTIVE, OTHER]],
  ])("saves the file's other edits when it names %s, and keeps them all when it names none", async (_, refusal, kept) => {
    changeSetting(ACTIVE, true);
    changeSetting(OTHER, true);
    engine.refusal = refusal;
    await settingsVerbs.save();

    expect([...SETTINGS_STATE.modifs.keys()]).toEqual(kept);
    expect([...SETTINGS_STATE.refused.values()].map((one) => one.code)).toEqual([refusal.code]);
  });
});

describe("« Annuler la modification » on a setting whose write has left", () => {
  const tooLate = () => i18next.t("panels.setting.cancelTooLate");

  it("says it cannot be cancelled, never that nothing was written", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const saving = settingsVerbs.save();
    await writtenOnce();
    changeSetting(FREE, 43);
    settingsVerbs.cancelEdit(FREE);

    expect(said).toEqual([tooLate()]);
    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    release();
    await saving;
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });
});

describe("a new edit saved while the save's own write is held", () => {
  it("joins it in the one entry, and is written with it", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(DISK, 42);
    await settingsVerbs.save();
    expect(held.size).toBe(1);
    engine.offline = false;
    await departAll();

    expect(engine.files.thresholds.values["thresholds.disk"]).toBe(42);
    expect(refusedDepartures()).toHaveLength(0);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });
});

describe("a held write a later save replaced, once taken", () => {
  it("carries a value retyped back to what it first carried", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(FREE, 43);
    await settingsVerbs.save();
    changeSetting(FREE, 41);
    engine.offline = false;
    await departAll();

    expect(engine.files.thresholds.values["thresholds.free"]).toBe(41);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
  });

  it("keeps the setting it carried pending, when the write that took it over is refused for another", async () => {
    changeSetting(FREE, 41);
    engine.offline = true;
    await settingsVerbs.save();
    changeSetting(DISK, -1);
    await settingsVerbs.save();
    engine.offline = false;
    engine.invalid = { keys: ["thresholds.disk"], codes: ["greater_than"] };
    await departAll();

    expect(refusedDepartures()).toHaveLength(1);
    expect([...SETTINGS_STATE.modifs]).toEqual([[FREE, 41]]);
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

// SAID WHERE THE PERSON IS. The page's notice stands at its top; the save bar is tapped from anywhere on it
// (played on dev, 2026-12-26: a refused save returned the button to its word and said nothing on screen).
describe("a save that failed", () => {
  it("is said at the tap's own place, naming the file and why, and can be asked again", async () => {
    engine.refusal = { code: "tracker.still_failing", params: { tracker: "a", reason: "key_refused" } };
    changeSetting(ACTIVE, true);
    await settingsVerbs.save();

    expect(said).toHaveLength(1);
    expect(said[0]).toContain("tracker.json5");
    expect(said[0]).toContain(i18next.t("settings.trackerReasons.key_refused"));
  });

  it("names the setting refused, not its file alone", async () => {
    engine.refusal = { code: "configuration.invalid", params: { keys: ["thresholds.free"], codes: ["int_type"] } as never };
    changeSetting(FREE, 41);
    await settingsVerbs.save();

    const [setting] = heldSettings().filter((one) => one.key === "thresholds.free");
    expect(said).toHaveLength(1);
    expect(said[0]).toContain(`${settingLabel(setting)}, dans thresholds.json5`); // french-ok: the rendered words
  });

  // A PROXY ANSWERS IN ITS OWN SHAPE: HTML, nothing at all, or a JSON of its own, which carries no `status`.
  it.each([["an HTML page", "<html>502</html>"], ["nothing", ""], ["a JSON of its own", '{"error":"boom"}']])(
    "is a server's error when the answer is %s, never a network that is gone", async (_case, body) => {
      engine.broken = { status: 502, body };
      changeSetting(FREE, 41);
      await settingsVerbs.save();

      expect(said).toEqual([i18next.t("panels.setting.notSavedToast", {
        files: "thresholds.json5", reason: i18next.t("refusals.internal") })]);
      expect(said[0]).not.toContain("Hors connexion"); // french-ok: the defect's words
      expect(held.size).toBe(0);
      expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);

      // TAPPED AGAIN, the server back: it is asked again, and the value is written.
      engine.broken = null;
      await settingsVerbs.save();
      expect(engine.writes).toHaveLength(2);
      expect(engine.files.thresholds.values["thresholds.free"]).toBe(41);
      expect(said.at(-1)).toBe(savedWords());
    });

  it("says a file that moved is not written", async () => {
    changeSetting(FREE, 41);
    writtenElsewhere("thresholds");
    await settingsVerbs.save();

    expect(said).toEqual([i18next.t("panels.setting.conflictToast", { files: "thresholds.json5" })]);
  });

  it("leaves no notice behind once the edit is cancelled", async () => {
    engine.broken = { status: 503, body: "" };
    changeSetting(FREE, 41);
    await settingsVerbs.save();
    expect(SETTINGS_STATE.refused.size).toBe(1);

    settingsVerbs.cancelEdit(FREE);

    expect(SETTINGS_STATE.refused.size).toBe(0);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });
});

describe("a save after one the network kept", () => {
  it("asks the server again, and says it saved once it answers", async () => {
    engine.offline = true;
    changeSetting(FREE, 41);
    await settingsVerbs.save();
    expect(said).toEqual([i18next.t("panels.setting.heldToast", { files: "thresholds.json5" })]);

    engine.offline = false;
    await settingsVerbs.save();

    expect(engine.files.thresholds.values["thresholds.free"]).toBe(41);
    expect(said.at(-1)).toBe(savedWords());
    expect(said).toHaveLength(2);
    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("says the server's error when it is the server that answers one, not the network", async () => {
    engine.offline = true;
    changeSetting(FREE, 41);
    await settingsVerbs.save();
    engine.offline = false;
    engine.broken = { status: 502, body: '{"error":"boom"}' };

    await settingsVerbs.save();

    expect(engine.writes).toHaveLength(1);
    expect(said.at(-1)).toBe(i18next.t("panels.setting.keptByServerToast", {
      files: "thresholds.json5", reason: i18next.t("refusals.internal") }));
    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
  });
});

describe("a save that leaves a restart owed", () => {
  it("says so with the file saved", async () => {
    engine.restart = true;
    changeSetting(FREE, 41);
    await settingsVerbs.save();

    expect(said).toEqual([`${savedWords()} ${i18next.t("panels.setting.restartToast")}`]);
  });
});

describe("a restart refused", () => {
  it("is said by its code, never as done", async () => {
    await settingsVerbs.restart();

    expect(said).toEqual([i18next.t("refusals.restart.not_configured")]);
  });
});

describe("reloading after a conflict", () => {
  /** Another operator writes one value of a file. */
  function otherWrote(file: string, key: string, value: unknown): void {
    engine.files[file].values[key] = value;
    writtenElsewhere(file);
  }
  const reloaded = async () => {
    settingsVerbs.reload();
    await vi.waitFor(() => expect(SETTINGS_STATE.conflict).toBe(false));
  };

  it("keeps what was typed, and the next save writes it without undoing the other's", async () => {
    changeSetting(FREE, 41);
    otherWrote("thresholds", "thresholds.disk", 99);
    await settingsVerbs.save();
    expect(SETTINGS_STATE.conflict).toBe(true);
    await reloaded();

    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    await settingsVerbs.save();
    expect(SETTINGS_STATE.conflictFiles).toEqual([]);
    expect(engine.files.thresholds.values).toEqual({ "thresholds.free": 41, "thresholds.disk": 99 });
  });

  it("says the value now in place of a setting both changed", async () => {
    changeSetting(FREE, 41);
    otherWrote("thresholds", "thresholds.free", 77);
    await settingsVerbs.save();
    await reloaded();

    const notices = () => textOf(() => createElement(QueryClientProvider, { client }, createElement(SettingsBanners)));
    expect(notices()).toContain("77");
    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    expect(engine.files.thresholds.values["thresholds.free"]).toBe(77);
  });

  it("says nothing of a setting only this person changed", async () => {
    changeSetting(FREE, 41);
    otherWrote("thresholds", "thresholds.disk", 99);
    await settingsVerbs.save();
    await reloaded();

    expect(changedElsewhere()).toEqual([]);
  });

  it("drops an edit the file already holds", async () => {
    changeSetting(FREE, 41);
    otherWrote("thresholds", "thresholds.free", 41);
    await settingsVerbs.save();
    await reloaded();

    expect(SETTINGS_STATE.modifs.size).toBe(0);
  });

  it("stays a conflict while the file cannot be read again", async () => {
    changeSetting(FREE, 41);
    writtenElsewhere("thresholds");
    await settingsVerbs.save();
    engine.unread = true;
    settingsVerbs.reload();
    await vi.waitFor(() => expect(said).toContain(i18next.t("screens.settings.reloadFailed")));

    expect(SETTINGS_STATE.conflict).toBe(true);
    expect(SETTINGS_STATE.modifs.get(FREE)).toBe(41);
    expect(SETTINGS_STATE.digests.get("thresholds")).toBe("thresholds-0");
  });

  it("does not call a value this interface wrote, retyped meanwhile, changed by another", async () => {
    changeSetting(FREE, 41);
    const release = gated();
    const saving = settingsVerbs.save();
    await writtenOnce();
    changeSetting(FREE, 43);
    release();
    await saving;

    expect(changedElsewhere()).toEqual([]);
  });
});
