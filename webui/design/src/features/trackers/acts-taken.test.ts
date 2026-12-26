// The Trackers page's acts are said taken at the tap, and none can be fired twice while it is out.
//
// WHAT MAKES THIS NON-VACUOUS. The operator's words (preprod, 2026-12-26): « Clic sur validé rien ne se passe on
// ne sait pas si ça valide ». The write is a promise the test holds open. While it is out: the toast is read (it
// said nothing until the answer), the control is read (it stayed pressable), and the same act is made again (it
// sent the write twice — two « Vu », two removals of one entry, two saves of one switch).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { Schemas } from "../../lib/contract-schemas";

type Said = { message: string; standing?: boolean };

const world = vi.hoisted(() => ({
  verbs: new Map<string, (value: string, element: never) => void>(),
  said: [] as { message: string; standing?: boolean }[],
  sent: [] as string[],
  answers: [] as ((value: unknown) => void)[],
  acceptsUploads: false,
}));

vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, act: (value: string, element: never) => void) => void world.verbs.set(name, act),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  // EVERY WRITE IS HELD OPEN until the test answers it.
  send: (method: string, address: string) => {
    world.sent.push(`${method} ${address}`);
    return new Promise((resolve) => void world.answers.push(resolve));
  },
  sharedQueryClient: {
    invalidateQueries: async () => undefined,
    fetchQuery: async () => [],
    ensureQueryData: async () => undefined,
    getQueryData: () => [{ name: "invented-tracker", crossSeed: { enabled: false, acceptsUploads: world.acceptsUploads } }],
  },
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    show: (said: Said) => void world.said.push(said),
    hide: () => undefined,
    read: () => ({ message: world.said.at(-1) ?? null, shown: true, edge: "bottom" }),
  },
  panel: { redraw: () => undefined, close: () => undefined, produce: () => undefined },
}));

await import("./verbs");
const { removeEntry } = await import("./remove-verb");
const { gesture } = await import("./cross-seed-gesture");

/** A control as the tap registry hands it. */
function control(): { disabled: boolean; busy: boolean; setAttribute: (name: string) => void; removeAttribute: (name: string) => void } {
  const button = {
    disabled: false,
    busy: false,
    setAttribute: (name: string) => void (name === "aria-busy" && (button.busy = true)),
    removeAttribute: (name: string) => void (name === "aria-busy" && (button.busy = false)),
  };
  return button;
}

/** Lets the promises already resolved run. */
async function settle(): Promise<void> {
  await new Promise((done) => setTimeout(done, 0));
}

/** Answers every write held open. */
async function answerAll(value: unknown = undefined): Promise<void> {
  for (const answer of world.answers.splice(0)) answer(value);
  await settle();
}

const ENTRY = {
  infoHash: "a".repeat(40), title: "Invented Film", name: "Invented.Film.2031", tracker: "invented-tracker", sizeBytes: 1,
} as unknown as Schemas["Download"];

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  world.said.length = 0;
  world.sent.length = 0;
  world.answers.length = 0;
  world.acceptsUploads = false;
});

describe("the Trackers page's acts, from the tap to the answer", () => {
  it("« Vu »: busy and said in progress at the tap, written once for two taps, given back at the answer", async () => {
    const button = control();
    const seen = world.verbs.get("obligation-seen")!;

    seen("invented-tracker:abcdef", button as never);
    seen("invented-tracker:abcdef", button as never);
    await settle();

    expect(world.said).toEqual([{ message: i18next.t("verbs.trackers.remove.seenGoing"), standing: true }]);
    expect(button).toMatchObject({ disabled: true, busy: true });
    expect(world.sent).toHaveLength(1);

    await answerAll();

    expect(button).toMatchObject({ disabled: false, busy: false });
  });

  it("« Retirer »: said in progress from the confirmation, sent once for two confirmations, then said done", async () => {
    const first = removeEntry(ENTRY, false);
    const second = removeEntry(ENTRY, false);
    await settle();

    expect(world.said).toEqual([
      { message: i18next.t("verbs.trackers.remove.going", { title: ENTRY.title }), standing: true },
    ]);
    expect(world.sent).toHaveLength(1);

    await answerAll();
    await Promise.all([first, second]);

    expect(world.said.at(-1)).toEqual({ message: i18next.t("verbs.trackers.remove.done", { title: ENTRY.title }) });
  });

  it("a cross-seed gesture: said in progress, sent once for the same gesture made twice", async () => {
    const address = "/api/v1/torrents/abc/cross-seed/exclusions";

    const first = gesture("DELETE", address, { tracker: "invented-tracker" }, () => "lifted");
    const second = gesture("DELETE", address, { tracker: "invented-tracker" }, () => "lifted");
    await settle();

    expect(world.said).toEqual([{ message: i18next.t("verbs.crossSeed.going"), standing: true }]);
    expect(world.sent).toHaveLength(1);

    await answerAll();
    await Promise.all([first, second]);

    expect(world.said.at(-1)).toEqual({ message: "lifted" });
  });

  it("« accepte les uploads »: the switch busy and said in progress, one save for two taps", async () => {
    const button = control();
    const flip = world.verbs.get("uploads-switch")!;

    flip("invented-tracker", button as never);
    flip("invented-tracker", button as never);
    await settle();

    expect(world.said).toEqual([
      { message: i18next.t("verbs.crossSeed.switchGoing", { tracker: "invented-tracker" }), standing: true },
    ]);
    expect(button).toMatchObject({ disabled: true, busy: true });
    expect(world.sent).toHaveLength(1);

    await answerAll({ conflict: false, crossSeedsKeptSeeding: { owed: 0, unknown: 0 } });

    expect(button).toMatchObject({ disabled: false, busy: false });
  });

  it("the cross-seed switch turned on: one save for two taps", async () => {
    const button = control();
    const flip = world.verbs.get("cross-seed-switch")!;

    flip("invented-tracker", button as never);
    flip("invented-tracker", button as never);
    await settle();

    expect(world.sent).toHaveLength(1);
    expect(button).toMatchObject({ disabled: true, busy: true });

    await answerAll({ conflict: false, crossSeedsKeptSeeding: { owed: 0, unknown: 0 } });
  });
});
