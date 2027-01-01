// « Valider » on a setting's panel ends the act where the save is: a value taken closes the panel onto the page
// and its save bar, a value refused keeps the panel open with its refusal.
//
// WHAT MAKES THIS NON-VACUOUS. On the preprod (the operator, phone, 2026-12-26) 15 was typed in « Taille maximale
// d'une release (Go) » and « Valider » tapped: the panel stayed up over the save bar, with a chip and one more
// button — « Clic sur validé rien ne se passe on ne sait pas si ça valide ». The verb is run against the field as
// the panel draws it; the panel's close, the pending edits and the save bar's own markup are read after it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";
import { draftSetting } from "./pending-edits";
import { settingsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";

const shown = vi.hoisted(() => ({
  closed: 0,
  toasts: [] as string[],
  saved: [] as string[],
  produced: [] as string[],
  blurred: [] as string[],
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
  fields: new Map<string, { value: string; blur: () => void; validity: { badInput: boolean } }>(),
}));
const SIZE = { file: "acquire", key: "acquire.max_film_size_gb", type: "number", raw: null, minimum: 1 };
const CEILING = { ...SIZE, key: "acquire.held_size_gb", raw: 80 };
// The two shapes the preprod serves (reading of 2026-12-27): a default no file writes, and a number that takes no null.
const ALERT = { file: "tracker", key: "tracker.providers.c411.economy.alert_threshold", type: "number", raw: 1.2, written: false };
const RATIO = { file: "tracker", key: "tracker.providers.c411.economy.min_ratio", type: "number", raw: 1, required: true };
const NAME = { file: "web", key: "web.title", type: "text", raw: "TorrentMate" };
const ROOT = { file: "paths", key: "paths.staging", type: "path", raw: "/Volumes/Staging", absolute: true };
const WAIT = { file: "acquire", key: "acquire.grace", type: "duration", raw: "2h" };
const CRON = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" };
const CODECS = { file: "encoding", key: "library.video.rejected_codecs", type: "list", raw: ["mpeg2"] as unknown[] };
const ENABLED = { file: "schedules", key: "schedules.enabled", type: "boolean", raw: true };
const BOUND = { file: "watch_seed", key: "rwk.disk_ceiling_gb", type: "number", raw: 100 };
const EVERY = [BOUND, SIZE, CEILING, ALERT, RATIO, NAME, ROOT, WAIT, CRON, CODECS, ENABLED];
const TOPICS = [{ id: "t", fileNames: [], files: [], settings: EVERY }];

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  heldSettings: () => EVERY,
  heldDigest: () => "read",
}));
vi.mock("./save-edits", () => ({ saveEdits: vi.fn(), saveSetting: (identifier: string) => { shown.saved.push(identifier); } }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => shown.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) }, redraw: vi.fn(),
  panel: {
    close: () => { shown.closed += 1; },
    produce: (kind: string, subject: string) => shown.produced.push(`${kind}:${subject}`),
  },
  dialog: undefined, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ forbidden: [], holds: () => true }),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  sharedQueryClient: { getQueryData: () => TOPICS },
}));

const cache = {
  held: <Data,>(key: readonly unknown[]): Data | undefined =>
    (key[0] === settingsQuery.queryKey[0] ? TOPICS : undefined) as Data | undefined,
};

/**
 * The commit action of one setting's panel, as the producer builds it now.
 *
 * @param identifier The setting's `<file>:<key>`.
 * @returns The action, or undefined when the panel offers none.
 */
function commitOf(identifier: string): Action | undefined {
  const descriptor = producerFor("setting")!(identifier, cache as never) as PanelDescriptor;
  return (descriptor.blocs as ({ actions?: (Action | null)[] } | null)[])
    .flatMap((block) => block?.actions ?? [])
    .find((action): action is Action => action?.target?.commitsetting !== undefined);
}

/**
 * Puts a text in the field the verb will look up.
 *
 * @param part The field's `data-part`.
 * @param identifier The setting's `<file>:<key>`.
 * @param value What the field holds.
 * @param badInput Whether the browser could not read what is typed: the value is then empty.
 */
function typed(part: string, identifier: string, value: string, badInput = false): void {
  shown.fields.set(`${part}|${identifier}`, { value, blur: () => { shown.blurred.push(identifier); }, validity: { badInput } });
}

/**
 * Taps « Valider » on one setting's panel.
 *
 * @param identifier The setting's `<file>:<key>`.
 */
function validate(identifier: string): void {
  shown.verbs.get("commitsetting")!(identifier, {} as HTMLElement);
}

/** The save bar's markup, as the frame draws it now. */
async function saveBar(): Promise<string> {
  const { SaveBar } = await import("./banners");
  return renderToStaticMarkup(createElement(SaveBar));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  shown.closed = 0;
  shown.toasts.length = 0;
  shown.saved.length = 0;
  shown.produced.length = 0;
  shown.blurred.length = 0;
  shown.fields.clear();
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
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

describe("« Valider » on a value the setting takes", () => {
  it.each([
    ["a number", "acquire:acquire.max_film_size_gb", "15", 15],
    ["a text", "web:web.title", "Chez nous", "Chez nous"],
    ["a path", "paths:paths.staging", "/Volumes/Other", "/Volumes/Other"],
    ["a duration", "acquire:acquire.grace", "3h", "3h"],
    ["a schedule", "schedules:schedules.jobs.search.cron", "15 4 * * *", "15 4 * * *"],
  ])("closes the panel of %s, with the edit pending and the save bar drawn", async (_kind, identifier, text, value) => {
    typed("field/input", identifier, text);

    validate(identifier);

    expect(shown.closed).toBe(1);
    expect(SETTINGS_STATE.modifs.get(identifier)).toBe(value);
    // THE KEYBOARD LEAVES WITH THE PANEL: the field is blurred while the panel is still the one open.
    expect(shown.blurred).toEqual([identifier]);
    expect(shown.toasts).toEqual([]);
    const bar = await saveBar();
    expect(bar).toContain(i18next.t("screens.settings.pendingOne", { count: 1 }));
    expect(bar).toContain('data-save="1"');
  });

  it("closes the panel of a list on the row just typed", async () => {
    const identifier = "encoding:library.video.rejected_codecs";
    SETTINGS_STATE.adding = identifier;
    typed("field/list-input", identifier, "vc1");

    validate(identifier);

    expect(shown.closed).toBe(1);
    expect(SETTINGS_STATE.modifs.get(identifier)).toEqual(["mpeg2", "vc1"]);
    expect(await saveBar()).toContain('data-save="1"');
  });

  it.each([
    ["a switch", "schedules:schedules.enabled", false],
    ["a list", "encoding:library.video.rejected_codecs", ["mpeg2", "vc1"]],
  ])("is offered to %s once it is changed, and closes its panel", async (_kind, identifier, value) => {
    expect(commitOf(identifier)).toBeUndefined();
    draftSetting(identifier, value);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);

    expect(commitOf(identifier)?.text).toBe(i18next.t("panels.setting.commit"));
    validate(identifier);

    expect(shown.closed).toBe(1);
    expect(SETTINGS_STATE.modifs.get(identifier)).toEqual(value);
    expect(await saveBar()).toContain('data-save="1"');
  });

  it("keeps the field's focus through the press, so no blur re-produces the panel under the finger", () => {
    expect(commitOf("acquire:acquire.max_film_size_gb")?.keepsFocus).toBe(true);
  });
});

describe("one of RWK's bounds", () => {
  const identifier = "watch_seed:rwk.disk_ceiling_gb";

  it("is saved by the one act its panel offers", () => {
    expect(commitOf(identifier)?.text).toBe(i18next.t("panels.setting.saveNow"));
    typed("field/input", identifier, "120");
    validate(identifier);
    expect([shown.closed, shown.saved]).toEqual([1, [identifier]]);
  });

  it("asks nothing of the server when its value did not change, or is refused", () => {
    typed("field/input", identifier, "100");
    validate(identifier);
    typed("field/input", identifier, "12-", true);
    validate(identifier);
    expect([shown.closed, shown.saved]).toEqual([1, []]);
  });

  it("leaves every other setting to the save bar", () => {
    typed("field/input", "acquire:acquire.max_film_size_gb", "15");
    validate("acquire:acquire.max_film_size_gb");
    expect(shown.saved).toEqual([]);
  });
});

describe("« Valider » on a value the setting refuses", () => {
  it.each([
    ["a number under its minimum", "acquire:acquire.max_film_size_gb", "0"],
    ["a relative path", "paths:paths.staging", "Volumes/Other"],
    ["a duration with no unit", "acquire:acquire.grace", "three hours"],
    ["a schedule nobody can read", "schedules:schedules.jobs.search.cron", "every day at three"],
  ])("keeps the panel open on %s, says why, and files nothing", async (_kind, identifier, text) => {
    typed("field/input", identifier, text);

    validate(identifier);

    expect(shown.closed).toBe(0);
    expect(shown.toasts).toHaveLength(1);
    expect(shown.produced).toEqual([]);
    expect(shown.blurred).toEqual([]);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(await saveBar()).toBe("");
  });

  it("keeps the ceiling when the number typed cannot be read, and says so — it is no emptied field", () => {
    // « 15- » and « 1e » in a number field: the browser answers an empty value, and flags it.
    typed("field/input", "acquire:acquire.held_size_gb", "", true);

    validate("acquire:acquire.held_size_gb");

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(shown.closed).toBe(0);
    expect(shown.toasts).toEqual([i18next.t("settings.field.numberUnreadable")]);
  });

  it.each([["read by the browser as nothing", "", true], ["handed as it was typed", "1,2,3", false]])(
    "never advises emptying a number that cannot be empty, on an entry %s", (_kind, text, badInput) => {
      const identifier = "tracker:tracker.providers.c411.economy.min_ratio";
      typed("field/input", identifier, text, badInput);

      validate(identifier);

      expect([...SETTINGS_STATE.modifs]).toEqual([]);
      expect(shown.closed).toBe(0);
      expect(shown.toasts).toEqual([i18next.t("settings.field.numberUnreadableRequired")]);
      expect(shown.toasts[0]).not.toContain("videz"); // french-ok: the advice the refusal gave
    },
  );

  it.each([["a value the list already holds", "mpeg2"], ["an empty row", "  "]])(
    "keeps the panel of a list open on %s", (_kind, text) => {
      const identifier = "encoding:library.video.rejected_codecs";
      SETTINGS_STATE.adding = identifier;
      typed("field/list-input", identifier, text);

      validate(identifier);

      expect(shown.closed).toBe(0);
      expect(shown.toasts).toHaveLength(1);
      expect([...SETTINGS_STATE.modifs]).toEqual([]);
    },
  );
});

describe("a number that may be left empty", () => {
  /**
   * The notes of one setting's panel.
   *
   * @param identifier The setting's `<file>:<key>`.
   * @returns Their texts.
   */
  function notesOf(identifier: string): string[] {
    const descriptor = producerFor("setting")!(identifier, cache as never) as PanelDescriptor;
    return (descriptor.blocs as ({ type: string; text?: string } | null)[])
      .flatMap((block) => (block?.type === "note" && typeof block.text === "string" ? [block.text] : []));
  }

  it("is emptied on purpose, the panel having said what goes", () => {
    typed("field/input", "acquire:acquire.held_size_gb", "");

    expect(notesOf("acquire:acquire.held_size_gb").some((note) => note.includes("80"))).toBe(true);
    validate("acquire:acquire.held_size_gb");

    expect(SETTINGS_STATE.modifs.get("acquire:acquire.held_size_gb")).toBeNull();
    expect(shown.closed).toBe(1);
  });

  it("says an alert threshold emptied switches the alert off, never that it holds no value", () => {
    const identifier = "tracker:tracker.providers.c411.economy.alert_threshold";

    expect(notesOf(identifier).some((note) => note.includes("coupe l'alerte"))).toBe(true); // french-ok: the app's rendered output
    expect(notesOf(identifier)).not.toContain(i18next.t("panels.setting.emptyRemoves", { value: "1,2" }));
    expect(notesOf(identifier)).not.toContain(i18next.t("panels.setting.emptyDropsDefault", { value: "1,2" }));
    expect(notesOf("acquire:acquire.held_size_gb")).toContain(i18next.t("panels.setting.emptyRemoves", { value: "80" }));
  });

  it("says nothing of a removal where no value is held, or none may be missing", () => {
    const removal = i18next.t("panels.setting.emptyRemoves", { value: "" }).split("(")[0];
    expect(notesOf("acquire:acquire.held_size_gb").some((note) => note.startsWith(removal))).toBe(true);
    expect(notesOf("acquire:acquire.max_film_size_gb").some((note) => note.startsWith(removal))).toBe(false);
  });
});

describe("the note under a setting's panel", () => {
  it("no longer tells the person to close the panel themselves", () => {
    const said = i18next.t("panels.setting.nothingWritten");

    expect(said).not.toContain("Fermez ce panneau"); // french-ok: the instruction the note gave
    expect(said).toContain(i18next.t("screens.settings.save"));
  });
});
