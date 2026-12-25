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

  it("does not file an empty row, and files the typed value", async () => {
    const { addListItem } = await import("./pending-edits");
    verbs.get("addfield")!(IDENTIFIER, {} as HTMLElement);

    addListItem(IDENTIFIER, "   ");
    expect([...SETTINGS_STATE.modifs]).toEqual([]);

    addListItem(IDENTIFIER, " VOSTFR ");
    expect(SETTINGS_STATE.modifs.get(IDENTIFIER)).toEqual(["VF", "VOSTFR"]);
    expect(SETTINGS_STATE.adding).toBeNull();
  });

  it("files a number in a list of numbers the person has just emptied", async () => {
    const { addListItem } = await import("./pending-edits");
    LIST.raw = [10, 20];
    SETTINGS_STATE.modifs.set(IDENTIFIER, []);

    addListItem(IDENTIFIER, "5");

    expect(SETTINGS_STATE.modifs.get(IDENTIFIER)).toEqual([5]);
  });

  it("keeps a typed text as text in a list of texts, emptied or not", async () => {
    const { addListItem } = await import("./pending-edits");
    SETTINGS_STATE.modifs.set(IDENTIFIER, []);

    addListItem(IDENTIFIER, "5");

    expect(SETTINGS_STATE.modifs.get(IDENTIFIER)).toEqual(["5"]);
  });
});
