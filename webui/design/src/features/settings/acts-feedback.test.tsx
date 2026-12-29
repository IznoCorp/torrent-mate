// Each act of Réglages that asks the server says, at the tap, that it was taken: its control turns busy with
// words, a second tap asks nothing twice, the outcome is said when it lands and a failure gives the control back.
//
// WHAT MAKES THIS NON-VACUOUS. On the preprod (the operator, phone, 2026-12-26) « Redémarrer maintenant » stayed
// as it was while the service went down and came back — « on voit encore le bouton redémarrer comme si c'était
// rien passé » — and « Service redémarré » was said on the server's acknowledgement, before any restart. The
// save bar's button was disabled with its idle word, and a secret's act stayed tappable while its write was out.
// The writes here are held open by the test: the busy state is read WHILE they are out, never after.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";
import { secretsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";
import { askedOutcomes, forgetAskedOutcomes, keepAsked } from "../../lib/asked-outcomes";

/** A write held open: what the test answers it with, later. */
type Open = { resolve: (answer: unknown) => void; reject: (failure: unknown) => void };

const net = vi.hoisted(() => ({
  held: undefined as unknown,
  sent: [] as string[],
  open: [] as Open[],
  status: [] as (() => unknown)[],
  asked: 0,
  toasts: [] as string[],
  closed: 0,
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
}));
const PORT = { file: "web", key: "web.port", type: "number", raw: 8710 };
const SECRET = "TMDB_API_KEY";

/**
 * A request that stays out until the test answers it.
 *
 * @param line The request, as the journal names it.
 * @returns The answer, when the test gives one.
 */
function held(line: string): Promise<unknown> {
  net.sent.push(line);
  return new Promise((resolve, reject) => { net.open.push({ resolve, reject }); });
}

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (method: string, path: string) => held(`${method} ${path}`),
  // THE STATUS, as the service answers it question after question; none left, the service is down.
  read: async () => {
    net.asked += 1;
    const next = net.status.shift();
    if (next === undefined) throw new TypeError("Failed to fetch");
    return next();
  },
  sharedQueryClient: {
    invalidateQueries: async () => undefined, refetchQueries: async () => undefined, getQueryData: () => net.held,
  },
}));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  heldSettings: () => [PORT],
  heldDigest: () => "read",
  writeConfigurationFile: (name: string) => held(`PUT file ${name}`),
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => net.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) }, redraw: vi.fn(),
  panel: { close: () => { net.closed += 1; }, redraw: vi.fn(), produce: vi.fn() },
  dialog: { open: vi.fn(), close: vi.fn() }, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ forbidden: [], holds: () => true }),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));

/** The page's notices, as drawn now over a service that owes a restart. */
async function notices(): Promise<string> {
  const { SettingsBanners } = await import("./banners");
  const client = new QueryClient();
  client.setQueryData(["/api/v1/config/status"], { restartRequired: true });
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SettingsBanners)));
}

/** The save bar, as drawn now. */
async function saveBar(): Promise<string> {
  const { SaveBar } = await import("./banners");
  return renderToStaticMarkup(createElement(SaveBar));
}

/** The acts of the secret's panel, as produced now. */
function secretActs(): Action[] {
  const cache = {
    held: <Data,>(key: readonly unknown[]): Data | undefined =>
      (key[0] === secretsQuery.queryKey[0] ? [{ key: SECRET, defined: true }] : undefined) as Data | undefined,
  };
  const descriptor = producerFor("secret")!(SECRET, cache as never) as PanelDescriptor;
  return (descriptor.blocs as ({ actions?: (Action | null)[] } | null)[])
    .flatMap((block) => block?.actions ?? [])
    .filter((action): action is Action => action !== null);
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  net.sent.length = 0;
  net.open.length = 0;
  net.status.length = 0;
  net.asked = 0;
  net.toasts.length = 0;
  forgetAskedOutcomes();
  net.closed = 0;
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.refused.clear();
  SETTINGS_STATE.sent.clear();
  SETTINGS_STATE.saving = null;
  SETTINGS_STATE.restarting = false;
  SETTINGS_STATE.writingSecrets?.clear();
  vi.stubGlobal("CSS", { escape: (text: string) => text });
  vi.stubGlobal("document", { querySelector: () => ({ value: "a-new-key" }) });
  await import("./panel-setting");
  await import("./panel-secret");
  await import("./secret-verbs");
});

afterEach(() => {
  vi.useRealTimers();
});

describe("« Redémarrer maintenant », once confirmed", () => {
  it("is under way at the tap: the banner says so, and the button asks nothing twice", async () => {
    vi.useFakeTimers();
    const { settingsVerbs } = await import("./panel-setting");

    void settingsVerbs.restart();
    void settingsVerbs.restart();

    const drawn = await notices();
    expect(drawn).toContain(i18next.t("screens.settings.restarting"));
    expect(drawn).toContain('aria-busy="true"');
    expect(drawn).not.toContain('data-restart="1"');
    expect(drawn).not.toContain(i18next.t("screens.settings.restartNow"));
    expect(net.sent).toEqual(["POST /api/v1/config/restart-web"]);
    expect(net.toasts).toEqual([]);
  });

  it("is said done only once the service answers that it owes no restart, on its new process", async () => {
    vi.useFakeTimers();
    const { settingsVerbs } = await import("./panel-setting");
    const { RESTART_ASK_EVERY } = await import("./restart");
    // The old process still up, then nothing, then the new one.
    net.status.push(() => ({ restartRequired: true }), () => { throw new TypeError("Failed to fetch"); },
      () => ({ restartRequired: false }));

    const restarted = settingsVerbs.restart();
    net.open[0].resolve({ ok: true });
    await vi.advanceTimersByTimeAsync(2 * RESTART_ASK_EVERY);

    // ACKNOWLEDGED AND NOT BACK: nothing is said done, and the control stays busy.
    expect(net.toasts).toEqual([]);
    expect(SETTINGS_STATE.restarting).toBe(true);

    await vi.advanceTimersByTimeAsync(RESTART_ASK_EVERY);
    await restarted;

    expect(net.toasts).toEqual([i18next.t("screens.settings.restartDone")]);
    expect(SETTINGS_STATE.restarting).toBe(false);
    expect(net.asked).toBe(3);
  });

  it.each([
    ["never answers", [] as (() => unknown)[], "screens.settings.restartSilent"],
    ["answers that it still owes one", Array.from({ length: 200 }, () => () => ({ restartRequired: true })),
      "screens.settings.restartStillOwed"],
  ])("gives the wait up after its bound when the service %s, and says so truly", async (_case, answers, sentence) => {
    vi.useFakeTimers();
    const { settingsVerbs } = await import("./panel-setting");
    const { RESTART_ASK_EVERY, RESTART_ASKS } = await import("./restart");
    net.status.push(...answers);

    const restarted = settingsVerbs.restart();
    net.open[0].resolve({ ok: true });
    await vi.advanceTimersByTimeAsync(RESTART_ASKS * RESTART_ASK_EVERY);
    await restarted;

    expect(net.asked).toBe(RESTART_ASKS);
    expect(net.toasts).toEqual([i18next.t(sentence, { seconds: (RESTART_ASKS * RESTART_ASK_EVERY) / 1000 })]);
    expect(net.toasts[0]).not.toBe(i18next.t("screens.settings.restartDone"));
    expect(SETTINGS_STATE.restarting).toBe(false);
  });

  // The page loaded again while the service was down: nothing told its reader that it was back (dev, 2026-12-29).
  it("is said done on the page loaded after it, once, and drawn under way until then", async () => {
    vi.useFakeTimers();
    const { resumeAskedRestart, RESTART_ASK_EVERY } = await import("./restart");
    keepAsked("service-restart", { kind: "restart", title: "", at: Date.now() - 5_000 });
    net.status.push(() => { throw new TypeError("Failed to fetch"); }, () => ({ restartRequired: false }));

    const resumed = resumeAskedRestart();
    expect(SETTINGS_STATE.restarting).toBe(true);
    await vi.advanceTimersByTimeAsync(2 * RESTART_ASK_EVERY);
    await resumed;
    await resumeAskedRestart();

    expect(net.toasts).toEqual([i18next.t("screens.settings.restartDone")]);
    expect(SETTINGS_STATE.restarting).toBe(false);
  });

  it.each([[false, ["screens.settings.restartDone"]], [true, []]])(
    "is not under way hours later, the service owing one or not (%s)", async (owed, said) => {
      const { resumeAskedRestart } = await import("./restart");
      keepAsked("service-restart", { kind: "restart", title: "", at: Date.now() - 3_600_000 });
      net.status.push(() => ({ restartRequired: owed }));
      const resumed = resumeAskedRestart();
      expect(SETTINGS_STATE.restarting).toBe(false);
      await resumed;
      expect(net.toasts).toEqual(said.map((key) => i18next.t(key)));
      expect(askedOutcomes()).toEqual({});
    });

  it("gives the button back when the service refuses, and says why", async () => {
    const { settingsVerbs } = await import("./panel-setting");

    const restarted = settingsVerbs.restart();
    net.open[0].reject({ status: 409, title: "Conflict", code: "restart.not_configured" });
    await restarted;

    expect(SETTINGS_STATE.restarting).toBe(false);
    expect(await notices()).toContain('data-restart="1"');
    expect(net.toasts).toHaveLength(1);
    expect(net.asked).toBe(0);
  });
});

describe("« Enregistrer », on the save bar", () => {
  it("is busy at the tap with its own word, writes once for two taps, and says what was written", async () => {
    const { settingsVerbs } = await import("./panel-setting");
    SETTINGS_STATE.modifs.set("web:web.port", 8711);

    const saved = settingsVerbs.save();
    void settingsVerbs.save();
    await Promise.resolve();

    const busy = await saveBar();
    expect(busy).toContain(i18next.t("screens.settings.saving"));
    expect(busy).toContain('disabled=""');
    expect(busy).toContain('aria-busy="true"');
    expect(net.sent).toEqual(["PUT file web"]);

    net.open[0].resolve({ restartRequired: false, conflict: false });
    await saved;

    expect(net.toasts).toEqual([i18next.t("panels.setting.savedToast", { files: "web.json5" })]);
    expect(await saveBar()).toBe("");
  });

  it("gives the button back when the write is refused, the edit kept", async () => {
    const { settingsVerbs } = await import("./panel-setting");
    SETTINGS_STATE.modifs.set("web:web.port", 8711);

    const saved = settingsVerbs.save();
    await Promise.resolve();
    net.open[0].reject({ status: 422, title: "Unprocessable", detail: "refused", code: "config.invalid" });
    await saved;

    const idle = await saveBar();
    expect(idle).toContain(i18next.t("screens.settings.save"));
    expect(idle).not.toContain(i18next.t("screens.settings.saving"));
    expect(idle).not.toContain('disabled=""');
    expect(SETTINGS_STATE.refused.size).toBe(1);
  });
});

describe("a secret's act", () => {
  /** The act that replaces the secret, and the one that removes it. */
  const acts = () => {
    const drawn = secretActs();
    return {
      replace: drawn.find((action) => action.target?.replacesecret !== undefined)!,
      remove: drawn.find((action) => action.target?.removesecret !== undefined)!,
    };
  };

  it("is busy at the tap with its own word, writes once for two taps, and says the outcome", async () => {
    // TAPPED IN AN OPEN PANEL, as the panel host counts it: the one the answer closes.
    (await import("../../lib/panel-opening")).panelOpened();
    net.verbs.get("replacesecret")!(SECRET, {} as HTMLElement);
    net.verbs.get("replacesecret")!(SECRET, {} as HTMLElement);

    expect(acts().replace.text).toBe(i18next.t("panels.secret.writing"));
    expect(acts().replace.desactive).toBe(true);
    expect(acts().remove.desactive).toBe(true);
    expect(net.sent).toEqual(["PUT /api/v1/config/secrets"]);

    net.open[0].resolve({ restartRequired: false });
    await vi.waitFor(() => expect(net.toasts).toHaveLength(1));

    expect(net.toasts).toEqual([i18next.t("verbs.secret.replaceDone")]);
    expect(net.closed).toBe(1);
    expect(acts().replace.desactive).toBe(false);
  });

  it("says a key that was absent added, never replaced", async () => {
    net.held = [{ key: SECRET, defined: false }];
    net.verbs.get("replacesecret")!(SECRET, {} as HTMLElement);
    net.open[0].resolve({ restartRequired: false });
    await vi.waitFor(() => expect(net.toasts).toHaveLength(1));
    net.held = undefined;

    expect(net.toasts).toEqual([i18next.t("verbs.secret.addDone")]);
  });

  it("says a removal under way on the removal, and gives both acts back when it is refused", async () => {
    net.verbs.get("confirm-remove-secret")!(SECRET, {} as HTMLElement);

    expect(acts().remove.text).toBe(i18next.t("panels.secret.removing"));
    expect(acts().remove.desactive).toBe(true);
    expect(acts().replace.desactive).toBe(true);

    net.open[0].reject({ status: 422, title: "refused" });
    await vi.waitFor(() => expect(net.toasts).toHaveLength(1));

    expect(acts().remove.text).toBe(i18next.t("panels.secret.removeKey"));
    expect(acts().remove.desactive).toBe(false);
    expect(acts().replace.desactive).toBe(false);
    expect(net.closed).toBe(0);
  });
});
