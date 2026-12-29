// A save whose page is loaded again before its answer is said by the next page, once, and written once.
//
// WHAT MAKES THIS NON-VACUOUS. The real `send()`, outbox and listeners run over a stand-in for the device's storage
// that outlives the modules, and over a server that keeps each key's first answer, as v1 does. The page loaded again is
// the modules thrown away while the request is out: without the write kept from its tap, the second page says nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "../app/outbox-store";

const disk = vi.hoisted(() => new Map<string, Envelope>());
const said = vi.hoisted(() => [] as string[]);
const marks = new Map<string, string>();
vi.mock("../app/outbox-store", () => ({
  keep: async (envelope: Envelope) => { disk.set(envelope.key, envelope); return true; },
  waiting: async () => [...disk.values()],
  forget: async (key: string) => void disk.delete(key),
  forgetEverything: async () => disk.clear(),
}));
vi.mock("./shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  redraw: () => undefined, panel: { close: () => undefined, redraw: () => undefined }, icons: {},
}));
vi.mock("./store-access", () => ({ store: { touch: () => undefined }, useStoreContent: () => undefined }));

/** What the server applied, by key: a second arrival gets the first answer. */
let applied: Map<string, { status: number; body: unknown }>;
let writes: string[];
/** What it answers a write it takes. */
let answer: { status: number; body: unknown };
/** Whether the answer of a write reaches the page that asked. */
let answering: boolean;

const FILE = "/api/v1/config/files/";
const saved = { status: 200, body: { conflict: false, restartRequired: false } };

/** Loads the application's settings and accounts, as a page does. */
async function load() {
  vi.resetModules();
  const i18next = (await import("../i18n")).default;
  await i18next.changeLanguage("fr");
  const client = await import("./query-client");
  client.installSharedQueryClient(client.createQueryClient());
  const outbox = await import("../app/outbox");
  await import("../features/settings/save-edits");
  await import("../features/account/roster-panels");
  return { ...client, ...outbox, i18next };
}

const settle = () => vi.advanceTimersByTimeAsync(20_000);

beforeEach(() => {
  vi.useFakeTimers();
  disk.clear();
  marks.clear();
  said.length = 0;
  applied = new Map();
  writes = [];
  answer = saved;
  answering = true;
  const page = new EventTarget();
  vi.stubGlobal("addEventListener", page.addEventListener.bind(page));
  vi.stubGlobal("removeEventListener", page.removeEventListener.bind(page));
  vi.stubGlobal("dispatchEvent", page.dispatchEvent.bind(page));
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => marks.get(key) ?? null, setItem: (key: string, value: string) => void marks.set(key, value) });
  vi.stubGlobal("fetch", async (path: string, options: RequestInit = {}) => {
    const key = new Headers(options.headers).get("idempotency-key");
    if (key === null) {
      return new Response(JSON.stringify(path.endsWith("/config/schema") ? [] : { digest: "after" }), { status: 200 });
    }
    if (!applied.has(key)) {
      applied.set(key, answer);
      writes.push(`${options.method} ${path}`);
    }
    if (!answering) return new Promise<Response>(() => undefined);
    const { status, body } = applied.get(key)!;
    return new Response(JSON.stringify(body), { status });
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const setting = { edits: { "thresholds.free": 41 }, digest: "before" };

describe.each([
  ["a setting", "PUT", `${FILE}thresholds`, setting, "panels.setting.savedToast", { files: "thresholds.json5" }],
  ["a schedule", "PUT", `${FILE}schedules`, { ...setting, edits: { "schedules.enabled": true } }, "panels.setting.savedToast", { files: "schedules.json5" }],
  ["the ranking", "PUT", `${FILE}ranking.json5`, { ...setting, edits: { "ranking.criteria": [] } }, "panels.setting.savedToast", { files: "ranking.json5" }],
  ["a tracker's switch", "PUT", `${FILE}tracker`, { ...setting, edits: { "tracker.providers.a.enabled": true } }, "panels.setting.savedToast", { files: "tracker.json5" }],
  ["an upload permission", "PUT", `${FILE}tracker`, { ...setting, edits: { "tracker.providers.a.accepts_uploads": true } }, "panels.setting.savedToast", { files: "tracker.json5" }],
  ["an account's role", "PATCH", "/api/v1/accounts/42", { role: "member" }, "screens.accounts.saved", {}],
  ["a role's rights", "PATCH", "/api/v1/roles/7", { rights: [] }, "screens.accounts.saved", {}],
] as const)("%s", (_name, method, path, body, sentence, facts) => {
  it.each([["loaded again", true], ["killed with no event", false]])("is said by the next page when its own was %s, written once", async (_how, told) => {
    answering = false;
    const first = await load();
    void first.send(method, path, body);
    await vi.advanceTimersByTimeAsync(0);
    if (told) globalThis.dispatchEvent(new Event("pagehide"));
    answering = true;

    const next = await load();
    next.installOutbox();
    await settle();

    expect(said).toEqual([next.i18next.t(sentence, facts)]);
    expect(writes).toEqual([`${method} ${path}`]);
    expect(disk.size).toBe(0);
  });

  it("owes nothing once its own page was answered", async () => {
    const page = await load();
    await page.send(method, path, body);
    said.length = 0;

    const next = await load();
    next.installOutbox();
    await settle();

    expect(said).toEqual([]);
    expect(writes).toHaveLength(1);
  });
});

it("says a refusal the first page did not see, with its reason", async () => {
  answer = { status: 422, body: {
    status: 422, title: "invalid", detail: "invalid", code: "configuration.invalid",
    params: { keys: ["thresholds.free"], codes: ["greater_than_equal"], limits: ["0"] } } };
  answering = false;
  const first = await load();
  void first.send("PUT", `${FILE}thresholds`, setting);
  await vi.advanceTimersByTimeAsync(0);
  globalThis.dispatchEvent(new Event("pagehide"));
  answering = true;

  const next = await load();
  next.installOutbox();
  await settle();

  expect(said).toHaveLength(1);
  expect(said[0]).toContain(next.i18next.t("settings.invalidReasons.greater_than_equal", { limit: "0" }));
});
