// « Désactiver le traitement automatique » asks before it writes, like the other stopping acts.
//
// WHAT MAKES THIS NON-VACUOUS. The registered verb is run over both values of its control with the write
// recorded: turning it off must send nothing until the confirmation's own button is run, and cancelling sends
// nothing at all; turning it on is sent at once.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const held = vi.hoisted(() => ({
  answer: undefined as unknown,
  refusal: undefined as unknown,
  sent: [] as { address: string; body: unknown }[],
  verbs: new Map<string, (value: string) => void>(),
  turns: new Map<string, (() => string) | undefined>(),
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (_method: string, address: string, body: unknown) => {
    held.sent.push({ address, body });
    if (held.refusal !== undefined) throw held.refusal;
    return held.answer;
  },
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void, turns?: () => string) => {
    held.verbs.set(name, act);
    held.turns.set(name, turns);
  },
}));

import { fillDialogDoor, fillToastDoor } from "../../lib/shell-doors";
import "./lever-verbs";

await i18next.changeLanguage("fr");

type Opened = { heading: string; actions: { text: string; run?: () => void; dismiss?: boolean }[] };

const opened: Opened[] = [];
fillDialogDoor({ open: (dialog: Opened) => void opened.push(dialog), close: () => {} } as never);

/** Runs the lever's verb as a press on its control would. */
const press = (value: string) => held.verbs.get("watcher")!(value);

const said: string[] = [];
fillToastDoor({ show: (toast: { message: string }) => void said.push(toast.message) } as never);

beforeEach(() => {
  held.sent.length = 0;
  held.refusal = undefined;
  held.answer = undefined;
  opened.length = 0;
  said.length = 0;
});

// Row 666: a lever the server refused did nothing and said nothing.
describe("a lever the server refuses", () => {
  it.each(["pipeline-pause", "pipeline-resume"])("says the refusal of %s by its code", async (verb) => {
    held.refusal = { status: 403, title: "refused", detail: "refused", code: "instance.read_only" };

    held.verbs.get(verb)!("");
    await new Promise((done) => setTimeout(done, 0));

    expect(said).toEqual([i18next.t("refusals.instance.read_only")]);
  });

  it("says a lever the outbox keeps is held, never silence (row 850)", async () => {
    const { HELD } = await import("../../lib/query-client");
    held.answer = HELD;

    held.verbs.get("pipeline-pause")!("");
    await new Promise((done) => setTimeout(done, 0));

    // french-ok: the rendered toast
    expect(said).toEqual(["Hors connexion : l'action est gardée et partira au retour du réseau."]);
  });

  it("says the network did not answer when no server did", async () => {
    held.refusal = new TypeError("network down");

    press("on");
    await new Promise((done) => setTimeout(done, 0));

    // french-ok: the rendered toast
    expect(said).toEqual(["Le réseau n'a pas répondu : l'action n'a pas été faite."]);
  });
});

// The two stand in the same place, one after the other: two taps of one gesture paused the pipeline, then resumed it.
describe("the pipeline's pause and its resumption", () => {
  it("turn one thing, held until the server has answered", () => {
    const [pause, resume] = ["pipeline-pause", "pipeline-resume"].map((verb) => held.turns.get(verb)?.());
    expect(pause).toBeTruthy();
    expect(resume).toBe(pause);
    expect(held.verbs.get("pipeline-pause")!("")).toBeInstanceOf(Promise);
  });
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

  // The confirmation closes on the lever, drawn by then « Activer »: the second tap of a slow double tap undid the first.
  it("leaves the lever that takes its place held for the length of a double tap", async () => {
    vi.useFakeTimers();
    try {
      const { DOUBLE_TAP_MS, isHeld } = await import("../../lib/one-gesture");
      const lever = (held.turns.get("watcher") as unknown as (value: string) => string | null)("on")!;
      vi.advanceTimersByTime(10_000);
      press("off");
      opened[0]!.actions[0]!.run!();
      await vi.advanceTimersByTimeAsync(DOUBLE_TAP_MS - 50);
      expect(isHeld(lever)).toBe(true);
      await vi.advanceTimersByTimeAsync(100);
      expect(isHeld(lever)).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });
});
