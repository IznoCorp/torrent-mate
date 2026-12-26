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

await i18next.changeLanguage("fr");

type Button = { text: string; desactive?: boolean; target?: unknown };

/** The run buttons of the command's panel, as it is produced now. */
function buttons(): Button[] {
  const action = { id: "library-gc", group: "fix", risk: "write", long: true, dryRun: true, unavailable: null };
  const panel = producerFor("action")!("library-gc", { held: () => [action] } as never)!;
  const blocks = panel.blocs as ({ type: string; actions?: (Button | null)[] } | null)[];
  return blocks.find((block) => block?.type === "actions")!.actions!.filter((one): one is Button => one !== null);
}

/** Presses the command's run, for real. */
const press = () => net.verbs.get("maintenance-run")!("library-gc", { dataset: { dryRun: "false" } });
/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 10; turn += 1) await Promise.resolve(); };

beforeEach(() => {
  net.sent.length = 0;
  net.open.length = 0;
  net.toasts.length = 0;
  net.redrawn = 0;
  forgetFlights();
  const client = new QueryClient();
  vi.spyOn(client, "refetchQueries").mockResolvedValue();
  installMaintenanceVerbs(client);
});

describe("« Lancer », while its ask is out", () => {
  it("says the ask left on the button pressed, turns both runs off, and sends once", async () => {
    const idle = buttons();
    expect(idle.map((one) => one.desactive)).toEqual([undefined, undefined]);

    press();
    press();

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
    expect(buttons().map((one) => one.desactive)).toEqual([undefined, undefined]);
  });

  it("is given back, its refusal said, when the server refuses", async () => {
    press();
    net.open[0].reject({ status: 409, body: { code: "maintenance.duplicate" } });
    await settled();

    expect(net.toasts).toHaveLength(1);
    expect(buttons().map((one) => one.desactive)).toEqual([undefined, undefined]);
  });
});
