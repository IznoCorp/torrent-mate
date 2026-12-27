// The commit button on a setting's panel says why it filed nothing: an empty new row of a list, a schedule nobody can read.
//
// WHAT MAKES THIS NON-VACUOUS. Both were silent: the empty row was a tap that did nothing, and the unreadable
// schedule was filed as a pending edit the server refused at the save (journeys of 2026-12-25). The verb is run
// against the field as the panel draws it, and the pending edits and the message are read after it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { SETTINGS_STATE } from "./state";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
  fields: new Map<string, { value: string; blur?: () => void }>(),
}));
const LIST = { file: "encoding", key: "library.video.rejected_codecs", type: "list", raw: ["mpeg2"] as unknown[] };
const CRON = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" };

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  heldSettings: () => [LIST, CRON],
  heldDigest: () => "read",
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => shown.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) }, redraw: vi.fn(),
  panel: { close: vi.fn(), produce: vi.fn() },
  dialog: undefined, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  sharedQueryClient: { getQueryData: () => [{ id: "t", fileNames: [], files: [], settings: [LIST, CRON] }] },
}));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  shown.toasts.length = 0;
  shown.fields.clear();
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
  // THE PANEL'S FIELDS, as the verb looks them up: one element per `data-part` and setting.
  vi.stubGlobal("CSS", { escape: (text: string) => text });
  vi.stubGlobal("document", {
    querySelector: (selector: string) => {
      const part = /data-part="([^"]+)"/.exec(selector)?.[1] ?? "";
      const field = /data-field="([^"]+)"/.exec(selector)?.[1] ?? "";
      return shown.fields.get(`${part}|${field}`) ?? null;
    },
  });
  await import("./panel-setting");
});

describe("the commit button of a setting's panel", () => {
  it("says an empty new row adds nothing, and files nothing", () => {
    SETTINGS_STATE.adding = "encoding:library.video.rejected_codecs";
    shown.fields.set("field/list-input|encoding:library.video.rejected_codecs", { value: "  " });

    shown.verbs.get("commitsetting")!("encoding:library.video.rejected_codecs", {} as HTMLElement);

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(shown.toasts).toEqual([i18next.t("settings.field.emptyRow")]);
  });

  // « Ajouter » said it in the toast alone, which leaves after six seconds: the field then held no word of it.
  it.each(["commitsetting", "addfield"])("says it at the field too, whichever button was tapped (%s)", async (verb) => {
    await import("./verbs");
    const { dropRefusal, refusalAt } = await import("./refusal-toast");
    const identifier = "encoding:library.video.rejected_codecs";
    dropRefusal();
    SETTINGS_STATE.adding = identifier;
    shown.fields.set(`field/list-input|${identifier}`, { value: "" });

    shown.verbs.get(verb)!(identifier, {} as HTMLElement);

    expect(refusalAt(identifier)).toBe(i18next.t("settings.field.emptyRow"));
  });

  it("files the typed row, and says nothing", () => {
    SETTINGS_STATE.adding = "encoding:library.video.rejected_codecs";
    shown.fields.set("field/list-input|encoding:library.video.rejected_codecs", { value: "vc1" });

    shown.verbs.get("commitsetting")!("encoding:library.video.rejected_codecs", {} as HTMLElement);

    expect(SETTINGS_STATE.modifs.get("encoding:library.video.rejected_codecs")).toEqual(["mpeg2", "vc1"]);
    expect(shown.toasts).toEqual([]);
  });

  it("refuses a schedule nobody can read, says why, and files nothing", () => {
    shown.fields.set("field/input|schedules:schedules.jobs.search.cron", { value: "every day at three" });

    shown.verbs.get("commitsetting")!("schedules:schedules.jobs.search.cron", {} as HTMLElement);

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(shown.toasts).toEqual([i18next.t("settings.field.scheduleRefused")]);
  });

  it("files a schedule in five fields", () => {
    shown.fields.set("field/input|schedules:schedules.jobs.search.cron", { value: "15 4 * * *", blur: () => undefined });

    shown.verbs.get("commitsetting")!("schedules:schedules.jobs.search.cron", {} as HTMLElement);

    expect(SETTINGS_STATE.modifs.get("schedules:schedules.jobs.search.cron")).toBe("15 4 * * *");
  });
});
