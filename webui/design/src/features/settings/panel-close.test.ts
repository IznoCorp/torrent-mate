// A setting's panel carries a close control that can be tapped.
//
// WHAT MAKES THIS NON-VACUOUS. The panel says « Fermez ce panneau : la barre d'enregistrement… » and at phone width
// showed nothing to tap but its handle (film journey of 2026-12-26): the actions are read off the descriptor the
// producer builds, and the verb is run.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";
import { secretsQuery, settingsQuery } from "./queries";

const shown = vi.hoisted(() => ({
  closed: 0,
  writes: true,
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
}));
const PORT = { file: "web", key: "web.port", type: "number", raw: 8710 };
const DISKS = { file: "disks", key: "disks", type: "structure", raw: [{ id: "a" }] };

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => shown.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(),
  panel: { close: () => { shown.closed += 1; }, produce: vi.fn() },
  dialog: undefined, icons: { x: "x", check: "check" }, bridge: {}, screens: {},
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => shown.writes }),
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));

const cache = {
  held: <Data,>(key: readonly unknown[]): Data | undefined => (key[0] === secretsQuery.queryKey[0]
    ? [{ key: "TMDB_API_KEY", defined: true }] : key[0] === settingsQuery.queryKey[0]
    ? [{ id: "t", fileNames: ["web", "disks"], files: [], settings: [PORT, DISKS] }]
    : undefined) as Data | undefined,
};

/**
 * The actions of one panel, as its producer builds it now.
 *
 * @param identifier The setting's `<file>:<key>`, or the secret's key.
 * @param kind The panel's kind.
 * @returns The actions drawn.
 */
function actionsOf(identifier: string, kind: "setting" | "secret" = "setting"): Action[] {
  const descriptor = producerFor(kind)!(identifier, cache as never) as PanelDescriptor;
  return (descriptor.blocs as ({ actions?: (Action | null)[] } | null)[])
    .flatMap((block) => block?.actions ?? [])
    .filter((action): action is Action => action !== null);
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  shown.closed = 0;
  shown.writes = true;
  await import("./panel-setting");
  await import("./panel-secret");
});

describe("a secret's panel", () => {
  it.each([true, false])("carries the same close control (writes allowed: %s)", (writes) => {
    shown.writes = writes;
    const close = actionsOf("TMDB_API_KEY", "secret").at(-1)!;

    expect(close.text).toBe(i18next.t("panels.setting.close"));
    const [[verb, value]] = Object.entries(close.target!);
    shown.verbs.get(verb)!(value as string, {} as HTMLElement);
    expect(shown.closed).toBe(1);
  });
});

describe("a setting's panel", () => {
  it.each([["web:web.port", true], ["disks:disks", true], ["web:web.port", false]])(
    "offers « Fermer » on %s (writes: %s), and the tap closes it",
    (identifier, writes) => {
      shown.writes = writes;

      const close = actionsOf(identifier).find((action) => action.target?.closesetting !== undefined);

      expect(close?.text).toBe(i18next.t("panels.setting.close"));
      expect(close?.desactive).not.toBe(true);
      shown.verbs.get("closesetting")!(identifier, {} as HTMLElement);
      expect(shown.closed).toBe(1);
    },
  );
});
