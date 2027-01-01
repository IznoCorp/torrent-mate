// « Lancer » says at the tap that the ask left, on the button pressed, and both runs wait for its answer.
//
// WHAT MAKES THIS NON-VACUOUS. The registered verb is run as a press runs it over a write the test holds open,
// and the command's panel is PRODUCED while the write is out: its buttons kept their idle face, so a press
// read as one not taken until the queue's message came.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const net = vi.hoisted(() => ({
  sent: [] as string[],
  open: [] as { resolve: (answer: unknown) => void; reject: (failure: unknown) => void }[],
  verbs: new Map<string, (value: string, element: { dataset: Record<string, string> }) => void>(),
  toasts: [] as string[],
  redrawn: 0,
  dialogs: [] as { heading: string; body: unknown; actions: { text: string; run?: () => void; dismiss?: boolean }[] }[],
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));
vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => null, useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: never) => void net.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) },
  dialog: { open: (descriptor: never) => void net.dialogs.push(descriptor), close: () => undefined },
  panel: { produce: () => undefined, close: () => undefined, redraw: () => { net.redrawn += 1; } },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (_method: string, address: string) => {
    net.sent.push(address);
    return new Promise((resolve, reject) => { net.open.push({ resolve, reject }); });
  },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-action");
const { installMaintenanceVerbs } = await import("./action-verbs");
const { forgetFlights } = await import("../../lib/acts-in-flight");
const { askingRealQuery, launchedRunQuery } = await import("./panel-outcome");
const { maintenanceActionsQuery } = await import("./queries");

await i18next.changeLanguage("fr");

type Button = { text: string; desactive?: boolean; target?: unknown };

/** The run buttons of the command's panel, as it is produced now. */
function buttons(): Button[] {
  const panel = producerFor("action")!("library-gc", { held: (key: readonly unknown[]) => client.getQueryData(key) } as never)!;
  const blocks = panel.blocs as ({ type: string; actions?: (Button | null)[] } | null)[];
  return blocks.find((block) => block?.type === "actions")!.actions!.filter((one): one is Button => one !== null);
}

/** The command: it writes, and offers a blank run. */
const COMMAND = { id: "library-gc", group: "fix", risk: "write", long: true, dryRun: true, unavailable: null };
let client: QueryClient;
/** Presses the command's run, for real or blank. */
const press = (dry = false) => net.verbs.get("maintenance-run")!("library-gc", { dataset: { dryRun: String(dry) } });
/** Presses « Lancer » and confirms what it asks. */
const confirmed = () => {
  press();
  net.dialogs.at(-1)!.actions.find((action) => action.run !== undefined)!.run!();
};
/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 10; turn += 1) await Promise.resolve(); };

beforeEach(() => {
  net.sent.length = 0;
  net.open.length = 0;
  net.toasts.length = 0;
  net.redrawn = 0;
  net.dialogs.length = 0;
  forgetFlights();
  client = new QueryClient();
  client.setQueryData(maintenanceActionsQuery.queryKey, [COMMAND] as never);
  vi.spyOn(client, "refetchQueries").mockResolvedValue();
  installMaintenanceVerbs(client);
});

describe("« Lancer », while its ask is out", () => {
  it("says the ask left on the button pressed, turns both runs off, and sends once", async () => {
    const idle = buttons();
    expect(idle.map((one) => one.desactive)).toEqual([undefined, undefined]);

    confirmed();
    confirmed();

    expect(net.sent).toHaveLength(1);
    expect(net.redrawn).toBeGreaterThan(0);
    const busy = buttons();
    expect(i18next.exists("panels.maintenance.asked")).toBe(true);
    expect(busy.map((one) => one.desactive)).toEqual([true, true]);
    expect(busy.map((one) => one.text)).toContain(i18next.t("panels.maintenance.asked"));
    expect(busy.every((one) => one.target === undefined)).toBe(true);

    net.open[0].resolve({ uid: "run-1" });
    await settled();
    expect(net.toasts).toEqual([i18next.t("verbs.maintenance.queued")]);
  });

  // Dev, 2026-12-26: « Lancer » stayed live while the blank run was still waiting or running.
  it("offers no run while the one it asked is not over, and both once it is", async () => {
    press(true);
    net.open[0].resolve({ uid: "run-1" });
    await settled();
    expect(buttons().map((one) => one.desactive)).toEqual([true, true]);
    expect(buttons().every((one) => one.target === undefined)).toBe(true);

    client.setQueryData(launchedRunQuery("library-gc"), { uid: "run-1", dry: true, over: true });
    expect(buttons().map((one) => one.desactive)).toEqual([undefined, undefined]);
  });

  it("is given back, its refusal said, when the server refuses", async () => {
    confirmed();
    net.open[0].reject({ status: 409, body: { code: "maintenance.duplicate" } });
    await settled();

    expect(net.toasts).toHaveLength(1);
    expect(buttons().map((one) => one.desactive)).toEqual([undefined, undefined]);
  });
});

// Played on a copy, 2027-01-01: « Terminée à blanc : rien n'a été modifié » stayed while the real run was asked.
describe("a real run, while its ask is out", () => {
  it("is said asked from the tap, over what the blank run left, and no longer once answered", async () => {
    confirmed();
    expect(client.getQueryData(askingRealQuery("library-gc"))).toBe(true);
    net.open[0].resolve({ uid: "run-1" });
    await settled();
    expect(client.getQueryData(askingRealQuery("library-gc"))).toBe(false);
  });

  it("is no longer said asked once refused, and a blank run never says it", async () => {
    confirmed();
    net.open[0].reject({ status: 409, body: { code: "maintenance.duplicate" } });
    await settled();
    expect(client.getQueryData(askingRealQuery("library-gc"))).toBe(false);
    forgetFlights();
    press(true);
    expect(client.getQueryData(askingRealQuery("library-gc"))).not.toBe(true);
  });
});

// Dev, 2026-12-26: one tap ran a command that writes, for real.
describe("« Lancer », on a command that writes", () => {
  it("asks first, naming the command and what it does, and sends nothing on the tap", () => {
    press();

    expect(net.sent).toEqual([]);
    expect(net.dialogs).toHaveLength(1);
    expect(net.dialogs[0].heading).toContain(i18next.t("screens.maintenance.actions.library-gc.title"));
    expect(JSON.stringify(net.dialogs[0].body)).toContain(i18next.t("panels.maintenance.write.writes"));
  });

  it("asks nothing for a blank run, nor for a command that only reads", () => {
    press(true);
    expect(net.sent).toHaveLength(1);
    forgetFlights();
    client.setQueryData(maintenanceActionsQuery.queryKey, [{ ...COMMAND, risk: "ro" }] as never);
    press();
    expect(net.sent).toHaveLength(2);
    expect(net.dialogs).toEqual([]);
  });
});
