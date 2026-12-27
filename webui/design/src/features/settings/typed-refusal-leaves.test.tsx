// A refusal said in a setting's panel leaves when the next value is taken; a list that names its possible values
// refuses another; a structure is drawn in the interface's words.
//
// WHAT MAKES THIS NON-VACUOUS. On the preprod (reading of 2026-12-26) the toast « Cette valeur ne peut pas être
// inférieure à 1. Rien n'a été retenu. » stayed over « modifié, pas encore écrit · Nouvelle valeur 80,5 »;
// « pasuntracker » was added to the freeleech-only trackers; and a disk's panel read « id / path / categories »
// over « movies, tv_shows », a tier's « max_age_hours 72 ».
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { rendererFor } from "../../ui/panel/contract";
import { SETTINGS_STATE } from "./state";

const shown = vi.hoisted(() => ({ message: null as string | null, hides: 0 }));
const PORT = { file: "web", key: "web.port", type: "number", raw: 8710, minimum: 1, maximum: 65535, integer: true };
const TRACKERS = {
  file: "acquire", key: "acquire.freeleech_only_trackers", type: "list", raw: [] as unknown[], choices: ["c411", "lacale"],
};
const UNCONFIGURED = { ...TRACKERS, key: "acquire.other_list", choices: [] as string[] };
const DISKS = {
  file: "disks", key: "disks", type: "structure",
  raw: [{ id: "disk1", path: "/Volumes/Disk1", categories: ["movies", "tv_shows"] }],
};
const TIERS = {
  file: "acquire", key: "acquire.cadence.tiers", type: "structure", raw: [{ max_age_hours: 72, interval_minutes: 120 }],
};

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  heldSettings: () => [PORT, TRACKERS, UNCONFIGURED],
  heldDigest: () => "read",
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: {
    show: ({ message }: { message: string }) => { shown.message = message; },
    hide: () => { shown.hides += 1; shown.message = null; },
    read: () => ({ message: shown.message === null ? null : { message: shown.message }, shown: shown.message !== null }),
  },
  redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined, icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  shown.message = null;
  shown.hides = 0;
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
});

describe("a refusal said in a setting's panel", () => {
  it("leaves when the next value typed is taken", async () => {
    const { fileTypedText } = await import("./typed-commit");

    fileTypedText(PORT as never, "web:web.port", "0");
    expect(shown.message).toBe(i18next.t("settings.field.numberBelow", { minimum: "1" }));

    fileTypedText(PORT as never, "web:web.port", "8711");
    expect(SETTINGS_STATE.modifs.get("web:web.port")).toBe(8711);
    expect(shown.message).toBeNull();
  });

  it("leaves as soon as the field is typed in again", async () => {
    const { fileTypedText } = await import("./typed-commit");
    const { dropRefusal } = await import("./refusal-toast");

    fileTypedText(PORT as never, "web:web.port", "80.5");
    expect(shown.message).toBe(i18next.t("settings.field.numberWhole"));
    dropRefusal();

    expect(shown.message).toBeNull();
  });

  it("takes down no message that is not its own", async () => {
    const { fileTypedText } = await import("./typed-commit");
    const { dropRefusal } = await import("./refusal-toast");

    fileTypedText(PORT as never, "web:web.port", "0");
    shown.message = "another message";
    dropRefusal();
    fileTypedText(PORT as never, "web:web.port", "8711");

    expect(shown.message).toBe("another message");
    expect(shown.hides).toBe(0);
  });
});

// The toast left after six seconds over a field still holding the refused text, and nothing said anything of it.
describe("a refusal said at its field", () => {
  const LIST_ID = "acquire:acquire.freeleech_only_trackers";
  const TEXT = { file: "web", key: "web.host", type: "text", raw: "one", choices: ["one", "two"] };
  const CRON = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "61 25 * * *" };

  /**
   * One setting's field, as its panel draws it now.
   *
   * @param setting The setting.
   * @returns Its markup.
   */
  async function drawn(setting: unknown): Promise<string> {
    await import("./panel-field");
    return renderToStaticMarkup(rendererFor("field")!({ type: "field", setting } as never) as never).replaceAll("&#x27;", "'");
  }

  it.each([
    ["a number", PORT, "web:web.port", "0"],
    ["a value among few", TEXT, "web:web.host", "three"],
    ["a schedule", CRON, "schedules:schedules.jobs.search.cron", "61 25 * * *"],
  ])("stands under %s once the toast has gone, until the entry changes", async (_kind, setting, identifier, typed) => {
    const { fileTypedText } = await import("./typed-commit");
    const { dropRefusal } = await import("./refusal-toast");
    fileTypedText(setting as never, identifier, typed);
    const said = shown.message!;
    shown.message = null;

    const refused = await drawn(setting);
    expect(refused).toContain('data-part="field/refusal"');
    expect(refused).toContain(said);
    expect(refused).toContain('aria-invalid="true"');

    dropRefusal();
    expect(await drawn(setting)).not.toContain("field/refusal");
  });

  it("stands under a list's new row, and under no other setting's field", async () => {
    const { addListItem } = await import("./pending-edits");
    SETTINGS_STATE.adding = LIST_ID;
    addListItem(LIST_ID, "pasuntracker");

    expect(await drawn(TRACKERS)).toContain('data-part="field/refusal"');
    expect(await drawn(PORT)).not.toContain("field/refusal");
  });

  it("leaves with the panel", async () => {
    const { fileTypedText } = await import("./typed-commit");
    const { panelLeft } = await import("../../lib/panel-opening");
    fileTypedText(PORT as never, "web:web.port", "0");

    panelLeft();

    expect(await drawn(PORT)).not.toContain("field/refusal");
    expect(shown.message).toBeNull();
  });
});

describe("a list that names the values it can hold", () => {
  it("refuses a name that is none of them, naming them, and files nothing", async () => {
    const { addListItem } = await import("./pending-edits");

    expect(addListItem("acquire:acquire.freeleech_only_trackers", "pasuntracker")).toBe(false);

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(shown.message).toBe(i18next.t("settings.field.notAChoice", { value: "pasuntracker", choices: "c411, lacale" }));
  });

  it("takes one of them, as the configuration writes it", async () => {
    const { addListItem } = await import("./pending-edits");

    expect(addListItem("acquire:acquire.freeleech_only_trackers", " C411 ")).toBe(true);

    expect(SETTINGS_STATE.draft?.value).toEqual(["c411"]);
  });

  it("says nothing can be added while nothing is configured", async () => {
    const { addListItem } = await import("./pending-edits");

    expect(addListItem("acquire:acquire.other_list", "c411")).toBe(false);

    expect(shown.message).toBe(i18next.t("settings.field.noChoice", { value: "c411" }));
  });
});

describe("a structure's panel", () => {
  /**
   * The field of one structure, as the panel draws it.
   *
   * @param setting The structure setting.
   * @returns Its markup.
   */
  async function field(setting: unknown): Promise<string> {
    await import("./panel-field");
    return renderToStaticMarkup(rendererFor("field")!({ type: "field", setting } as never) as never);
  }

  it("names a disk's keys and its categories in French", async () => {
    const drawn = await field(DISKS);

    expect(drawn).toContain("<dt>Identifiant</dt>"); // french-ok: the label the panel draws
    expect(drawn).toContain("<dt>Chemin</dt>"); // french-ok: the label the panel draws
    expect(drawn).toContain("<dd>Films, Séries</dd>"); // french-ok: the categories as the interface names them
    expect(drawn).not.toMatch(/<dt>(id|path|categories)<\/dt>/);
    expect(drawn).not.toContain("tv_shows");
  });

  it("says a tier's age in days once it is whole days, and its interval as the least time between two searches", async () => {
    const drawn = await field(TIERS);

    expect(drawn).toContain("<dd>3 jours</dd>"); // french-ok: the value with its unit
    expect(drawn).toContain("<dd>2 heures</dd>"); // french-ok: the value with its unit
    expect(drawn).toContain("<dt>Écart minimal entre deux recherches</dt>"); // french-ok: the label the panel draws
    const odd = await field({ ...TIERS, raw: [{ max_age_hours: 30, interval_minutes: 10080 }] });
    expect(odd).toContain("<dd>30 heures</dd>"); // french-ok: the value with its unit
    expect(odd).toContain("<dd>7 jours</dd>"); // french-ok: the value with its unit
    expect(drawn).not.toContain("max_age_hours");
    expect(drawn).not.toContain("interval_minutes");
  });
});
