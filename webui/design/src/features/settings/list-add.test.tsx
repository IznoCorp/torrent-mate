// « Ajouter » on a list setting opens an empty row the person types; nothing is filed until a value is typed.
//
// WHAT MAKES THIS NON-VACUOUS. The verb used to push the literal « valeur N » into the pending edits, and the save
// wrote it into the configuration (BUGS.md, settings, old row 666). The pending edits are read right after the tap,
// then after an empty row, then after a typed one.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { rendererFor } from "../../ui/panel/contract";
import { SETTINGS_STATE } from "./state";

const verbs = vi.hoisted(() => new Map<string, (value: string, element: HTMLElement) => void>());
const LIST = { file: "acquire", key: "acquire.accepted_audio", type: "list", raw: ["VF"] as unknown[] };
const IDENTIFIER = "acquire:acquire.accepted_audio";

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  heldSettings: () => [LIST],
  heldDigest: () => "read-acquire",
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));

/** The list field as the panel draws it. */
async function field(): Promise<string> {
  await i18next.changeLanguage("fr");
  await import("./panel-field");
  return renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: LIST } as never) as never);
}

beforeEach(async () => {
  LIST.raw = ["VF"];
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
  await import("./verbs");
});

describe("« Ajouter » on a list setting", () => {
  it("files nothing on the tap, and opens an empty field", async () => {
    verbs.get("addfield")!(IDENTIFIER, {} as HTMLElement);

    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    const drawn = await field();
    expect(drawn).toContain('data-part="field/list-input"');
    expect(drawn).not.toMatch(/valeur \d/); // french-ok: the placeholder text the verb used to write
    expect(drawn).toContain('value=""');
  });

  it("draws no empty field before the tap", async () => {
    expect(await field()).not.toContain('data-part="field/list-input"');
  });

  it("takes no empty row, and takes the typed value into the list drawn, filed by nothing yet", async () => {
    const { addListItem } = await import("./pending-edits");
    verbs.get("addfield")!(IDENTIFIER, {} as HTMLElement);

    addListItem(IDENTIFIER, "   ");
    expect([...SETTINGS_STATE.modifs]).toEqual([]);

    addListItem(IDENTIFIER, " VOSTFR ");
    expect(SETTINGS_STATE.draft?.value).toEqual(["VF", "VOSTFR"]);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(SETTINGS_STATE.adding).toBeNull();
  });

  it("takes a number in a list of numbers the person has just emptied", async () => {
    const { addListItem } = await import("./pending-edits");
    LIST.raw = [10, 20];
    SETTINGS_STATE.modifs.set(IDENTIFIER, []);

    addListItem(IDENTIFIER, "5");

    expect(SETTINGS_STATE.draft?.value).toEqual([5]);
  });

  it("keeps a typed text as text in a list of texts, emptied or not", async () => {
    const { addListItem } = await import("./pending-edits");
    SETTINGS_STATE.modifs.set(IDENTIFIER, []);

    addListItem(IDENTIFIER, "5");

    expect(SETTINGS_STATE.draft?.value).toEqual(["5"]);
  });
});

// Preprod reading of 2026-12-26: a list took a value it already held, and an order list could only be reordered by
// removing and re-adding its members.
describe("a list setting's members", () => {
  it("refuses a value the list already holds, says so, and keeps the row open", async () => {
    const { addListItem } = await import("./pending-edits");
    const { toast } = await import("../../lib/shell-doors");
    verbs.get("addfield")!(IDENTIFIER, {} as HTMLElement);

    expect(addListItem(IDENTIFIER, " VF ")).toBe(false);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    expect(SETTINGS_STATE.draft).toBeNull();
    expect(SETTINGS_STATE.adding).toBe(IDENTIFIER);
    expect(toast?.show).toHaveBeenCalledWith({ message: i18next.t("settings.field.alreadyInList", { value: "VF" }) });
  });

  it("moves a member up and down, one place at a time", async () => {
    LIST.raw = ["VF", "VOSTFR", "MULTI"];
    verbs.get("movefield")!(IDENTIFIER, { dataset: { index: "2", by: "-1" } } as unknown as HTMLElement);
    expect(SETTINGS_STATE.draft?.value).toEqual(["VF", "MULTI", "VOSTFR"]);
    verbs.get("movefield")!(IDENTIFIER, { dataset: { index: "0", by: "1" } } as unknown as HTMLElement);
    expect(SETTINGS_STATE.draft?.value).toEqual(["MULTI", "VF", "VOSTFR"]);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
  });

  it("moves nothing past either end", async () => {
    LIST.raw = ["VF", "VOSTFR"];
    verbs.get("movefield")!(IDENTIFIER, { dataset: { index: "0", by: "-1" } } as unknown as HTMLElement);
    verbs.get("movefield")!(IDENTIFIER, { dataset: { index: "1", by: "1" } } as unknown as HTMLElement);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
  });

  it("offers the two moves on each member of a list of several, and none on a list of one", async () => {
    LIST.raw = ["VF", "VOSTFR"];
    const several = await field();
    expect(several.match(/data-movefield=/g)).toHaveLength(4);
    // THE ENDS OFFER NO MOVE THAT DOES NOTHING: the first cannot go up, the last cannot go down.
    expect(several.match(/data-movefield="[^"]*"[^>]*disabled/g)).toHaveLength(2);
    LIST.raw = ["VF"];
    SETTINGS_STATE.draft = null;
    expect(await field()).not.toContain("data-movefield=");
  });
});

// A structure is not edited here, yet its content was shown nowhere: « 1 entrée » and a note sending to the file.
describe("a structure setting's field", () => {
  it("draws each entry's keys and values, read-only", async () => {
    await i18next.changeLanguage("fr");
    await import("./panel-field");
    const disks = { file: "disks", key: "disks", type: "structure",
      raw: [{ id: "disk-a", path: "/Volumes/Disk A", categories: ["movies", "tv_shows"] }] };
    const drawn = renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: disks } as never) as never);
    expect(drawn).toContain("/Volumes/Disk A");
    expect(drawn).toContain("disk-a");
    expect(drawn).toContain("Films, Séries"); // french-ok: the categories as the interface names them
    expect(drawn).not.toContain("<input");
  });

  // The field laid its children out in a ROW (a field's default): two entries and the note stood side by side and
  // ran out of the panel at every width. A structure's entries and its note are stacked, as a list's rows are.
  it("stacks its entries and its note, never side by side", async () => {
    await i18next.changeLanguage("fr");
    await import("./panel-field");
    const disks = { file: "disks", key: "disks", type: "structure",
      raw: [{ id: "disk-a", path: "/Volumes/Disk A" }, { id: "disk-b", path: "/Volumes/Disk B" }] };
    const drawn = renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: disks } as never) as never);
    const field = /<div class="([^"]*)"[^>]*data-part="field"/.exec(drawn)?.[1].split(" ") ?? [];
    expect(field).toContain("flex-col");
    expect(field).toContain("items-stretch");
    expect(field).not.toContain("items-center");
  });
});

// The written form of a duration (« un nombre et son unité : s, m, h, d … ») is a sentence, and it stood beside the
// input as a unit does — one line, never shrinking — so it ran out of the panel at a phone's width.
describe("a duration setting's field", () => {
  it("says the written form on its own line, free to wrap, never beside the input as a unit", async () => {
    await i18next.changeLanguage("fr");
    await import("./panel-field");
    const life = { file: "tracker", key: "tracker.providers.c411.economy.min_seed_time", type: "duration", raw: "72h" };
    const drawn = renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: life } as never) as never);
    const field = /<div class="([^"]*)"[^>]*data-part="field"/.exec(drawn)?.[1].split(" ") ?? [];
    const form = /<span class="([^"]*)">[^<]*72h/.exec(drawn)?.[1].split(" ") ?? [];
    expect(field).toContain("flex-wrap");
    expect(form).toContain("basis-full");
    expect(form).not.toContain("flex-none");
  });

  it("keeps a number's unit beside its input, on one line", async () => {
    await i18next.changeLanguage("fr");
    await import("./panel-field");
    const hours = { file: "watch_seed", key: "watch.safety_net_hours", type: "number", raw: 720 };
    const drawn = renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: hours } as never) as never);
    const field = /<div class="([^"]*)"[^>]*data-part="field"/.exec(drawn)?.[1].split(" ") ?? [];
    const unit = /<span class="([^"]*)">heures/.exec(drawn)?.[1].split(" ") ?? []; // french-ok: the unit the field draws
    expect(field).not.toContain("flex-wrap");
    expect(unit).toContain("flex-none");
  });
});
