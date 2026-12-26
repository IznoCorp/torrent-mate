// The commit button on a setting's panel says why it filed nothing: an empty new row of a list, a schedule nobody can read.
//
// WHAT MAKES THIS NON-VACUOUS. Both were silent: the empty row was a tap that did nothing, and the unreadable
// schedule was filed as a pending edit the server refused at the save (journeys of 2026-12-25). The verb is run
// against the field as the panel draws it, and the pending edits and the message are read after it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";
import { settingsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
  fields: new Map<string, { value: string; blur?: () => void }>(),
  produced: [] as string[],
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
  panel: { close: vi.fn(), produce: (kind: string, subject: string) => shown.produced.push(`${kind}:${subject}`) },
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
  shown.produced.length = 0;
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.adding = null;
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

const CRON_ID = "schedules:schedules.jobs.search.cron";

/** The cache the panel's producer reads: the settings, and nothing else answered. */
const cache = {
  held: <Data,>(key: readonly unknown[]): Data | undefined => (key[0] === settingsQuery.queryKey[0]
    ? [{ id: "t", fileNames: ["schedules"], files: [{ name: "schedules", digest: "d" }], settings: [CRON] }]
    : undefined) as Data | undefined,
};

/** The commit button of the schedule's panel, as the panel is produced now. */
function commitButton(): Action | undefined {
  const descriptor = producerFor("setting")!(CRON_ID, cache as never) as PanelDescriptor;
  return (descriptor.blocs as ({ actions?: (Action | null)[] } | null)[])
    .flatMap((block) => block?.actions ?? [])
    .find((action): action is Action => action?.target?.commitsetting !== undefined);
}

// ONE GESTURE, ONE SENTENCE. The press on « Valider » blurs the field, whose native change runs first, and the
// click that ends the press ran the button's verb after it: the refusal was said twice. The field's refusal
// re-produces the panel with ANOTHER commit button, so the pressed one has left the document when its click comes.
describe("the refusal of an unreadable schedule, for the press that blurs its field", () => {
  it("re-produces the panel with another commit button, so the click of that press lands nowhere", async () => {
    const { fileTypedText } = await import("./typed-commit");
    const pressed = commitButton();
    expect(pressed).toBeDefined();

    fileTypedText(CRON as never, CRON_ID, "every day at three");

    expect(shown.toasts).toEqual([i18next.t("settings.field.scheduleRefused")]);
    expect(shown.produced).toEqual([`setting:${CRON_ID}`]);
    expect(commitButton()?.renewal).not.toBe(pressed?.renewal);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
  });

  it("re-produces the panel when the button itself refuses", () => {
    shown.fields.set(`field/input|${CRON_ID}`, { value: "every day at three" });

    shown.verbs.get("commitsetting")!(CRON_ID, {} as HTMLElement);

    expect(shown.toasts).toEqual([i18next.t("settings.field.scheduleRefused")]);
    expect(shown.produced).toEqual([`setting:${CRON_ID}`]);
  });

  it("keeps the commit button of a panel nothing was refused on", () => {
    expect(commitButton()?.renewal).toBe(commitButton()?.renewal);
  });
});

describe("the commit button of a setting's panel", () => {
  it("says an empty new row adds nothing, and files nothing", () => {
    SETTINGS_STATE.adding = "encoding:library.video.rejected_codecs";
    shown.fields.set("field/list-input|encoding:library.video.rejected_codecs", { value: "  " });

    shown.verbs.get("commitsetting")!("encoding:library.video.rejected_codecs", {} as HTMLElement);

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(shown.toasts).toEqual([i18next.t("settings.field.emptyRow")]);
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
