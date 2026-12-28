// « Laisser tel quel » says « mis de côté » once the server has taken it, and never at the tap.
//
// WHAT MAKES THIS NON-VACUOUS. The server's answer is held open here, as a slow one is: what is said while it is
// out is read BEFORE it lands. The act used to say « mis de côté » there, and a refusal contradicted it seconds later.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { LeaveOutcome } from "../../lib/queue";
import type { Message } from "../../ui/toast";

const verbs = vi.hoisted(() => new Map<string, (value: string, element?: HTMLElement) => unknown>());
const layer = vi.hoisted(() => ({ asked: 0, land: null as ((outcome: string) => void) | null, holds: true, cards: [] as unknown[] }));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: HTMLElement) => unknown) => void verbs.set(name, act),
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { resolveTarget: "Lucky", resolveMedium: "aaaaaaaaaaaaaaaa" } }), touch: () => undefined },
}));
vi.mock("../../lib/queue", () => ({
  stagedMediumOf: () => undefined,
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], arrivals: layer.cards }),
  queueActions: {
    leave: () => {
      layer.asked += 1;
      return layer.holds ? new Promise((resolve) => { layer.land = resolve; }) : null;
    },
  },
}));
vi.mock("./plex-verbs", () => ({ heldMatch: () => null, answerMatch: async () => undefined }));

const doors = await import("../../lib/shell-doors");
// What the message layer shows now; null once it is taken off.
let shown: Message | null = null;
doors.fillToastDoor({
  show: (message: Message) => { shown = message; },
  hide: () => { shown = null; },
  read: () => ({ message: shown, shown: shown !== null }),
} as unknown as Parameters<typeof doors.fillToastDoor>[0]);
doors.fillBridgeDoor({ back: () => undefined } as unknown as Parameters<typeof doors.fillBridgeDoor>[0]);
await import("./resolution-verbs");

const TAKEN = i18next.t("verbs.acquisition.leaving", { title: "Lucky" });
const LEFT = i18next.t("verbs.acquisition.left", { title: "Lucky" });

/** Lets what follows an answer run. */
const settled = () => new Promise((resume) => setTimeout(resume, 0));

/**
 * Lands the server's answer.
 *
 * @param outcome What the act came to.
 */
async function land(outcome: LeaveOutcome): Promise<void> {
  layer.land?.(outcome);
  await settled();
}

describe("« Laisser tel quel » on a slow server", () => {
  beforeEach(() => {
    shown = null;
    layer.asked = 0;
    layer.holds = true;
  });

  it("says the act taken at the tap, and set aside only once the server took it", async () => {
    verbs.get("leave")?.("");
    await settled();
    expect(shown).toMatchObject({ message: TAKEN, standing: true });
    await land("left");
    expect(shown).toMatchObject({ message: LEFT });
  });

  it.each<LeaveOutcome>(["refused", "held"])("never says set aside when the act ends « %s »", async (outcome) => {
    verbs.get("leave")?.("");
    await settled();
    expect(shown).toMatchObject({ message: TAKEN });
    await land(outcome);
    // The refusal's or the kept write's own words are the queue's to say: here nothing stands.
    expect(shown).toBe(null);
  });

  it("asks once for two taps while the first is out", async () => {
    verbs.get("leave")?.("");
    verbs.get("leave")?.("");
    await settled();
    expect(layer.asked).toBe(1);
    await land("left");
  });

  it("says that nothing waits on a folder no list holds, never nothing at all", async () => {
    layer.holds = false;
    verbs.get("leave")?.("");
    await settled();
    expect(shown).toMatchObject({ message: i18next.t("verbs.acquisition.leftNothing", { title: "Lucky" }) });
  });

  it("says a folder left before is already set aside", async () => {
    layer.holds = false;
    layer.cards = [{ title: "Lucky", mediaId: "aaaaaaaaaaaaaaaa", ladder: [{ rung: "scrape", state: "aside" }] }];
    verbs.get("leave")?.("");
    await settled();
    expect(shown).toMatchObject({ message: i18next.t("verbs.acquisition.leftAlready", { title: "Lucky" }) });
  });
});
