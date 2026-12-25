// « Désactiver le traitement automatique » asks before it writes, like the other stopping acts.
//
// WHAT MAKES THIS NON-VACUOUS. The registered verb is run over both values of its control with the write
// recorded: turning it off must send nothing until the confirmation's own button is run, and cancelling sends
// nothing at all; turning it on is sent at once.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const held = vi.hoisted(() => ({
  sent: [] as { address: string; body: unknown }[],
  verbs: new Map<string, (value: string) => void>(),
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (_method: string, address: string, body: unknown) => {
    held.sent.push({ address, body });
  },
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => void held.verbs.set(name, act),
}));

import { fillDialogDoor } from "../../lib/shell-doors";
import "./lever-verbs";

await i18next.changeLanguage("fr");

type Opened = { heading: string; actions: { text: string; run?: () => void; dismiss?: boolean }[] };

const opened: Opened[] = [];
fillDialogDoor({ open: (dialog: Opened) => void opened.push(dialog), close: () => {} } as never);

/** Runs the lever's verb as a press on its control would. */
const press = (value: string) => held.verbs.get("watcher")!(value);

beforeEach(() => {
  held.sent.length = 0;
  opened.length = 0;
});

describe("the automatic processing's lever", () => {
  it("asks a confirmation before turning it off, and sends nothing until it is given", async () => {
    press("off");

    expect(held.sent).toEqual([]);
    expect(opened).toHaveLength(1);
    expect(opened[0]!.heading).toBe(i18next.t("screens.system.turnTriggerOffConfirm.heading"));
    const [confirm, cancel] = opened[0]!.actions;
    expect(cancel!.dismiss).toBe(true);
    expect(cancel!.run).toBeUndefined();

    confirm!.run!();
    await Promise.resolve();

    expect(held.sent).toEqual([{ address: "/api/v1/pipeline/watcher", body: { enabled: false } }]);
  });

  it("turns it on at once: nothing is stopped", async () => {
    press("on");
    await Promise.resolve();

    expect(opened).toEqual([]);
    expect(held.sent).toEqual([{ address: "/api/v1/pipeline/watcher", body: { enabled: true } }]);
  });
});
