// A journey over a medium being filed can be abandoned, and one stopped on purpose never says its step failed.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet and the card are drawn over served shapes, and read for what they offer: on
// dev (2026-12-28) a medium copying or waiting for its disk offered nothing, and a stop read « L'étape a échoué ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import type { QueuedAct } from "../../lib/queued-acts";
import type { Action, PanelCache } from "../../ui/panel/contract";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
// THE ACCOUNT HOLDS EVERY RIGHT: what is offered is judged, not who may.
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true, holdsAny: () => true, id: "account-1" }),
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");
const { filingAbandonCardAct } = await import("./filing-abandon");

const TITLE = "An Invented Title";
const FILING = {
  item: TITLE, disk: "Disk1", folder: `movies/${TITLE}`, state: "waiting", since: 1790000000,
  bytesDone: 0, bytesTotal: 10, etaSeconds: null, position: 2, queueLength: 2,
};
const LADDER = [
  { rung: "arrived", state: "done", at: 1790000000 },
  { rung: "shelved", state: "now", at: 1790000001, filing: FILING },
];
const CARD = {
  title: TITLE, acquisitionId: "acquisition-41", journeyId: "journey-41", mediaId: "medium-41", ids: { tmdb: 41 },
  kind: "movie", poster: null, ladder: LADDER,
} as unknown as QueueCard;

/** The blocks of the journey's sheet. */
function blocksOver(card: Record<string, unknown>, acts: Partial<QueuedAct>[] = []) {
  const served = { ...CARD, ...card };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return served.ladder as Result;
      if (address === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [served], blocked: [], takeable: [] } as Result;
      if (address === "/api/v1/acts") return { acts } as Result;
      return undefined;
    },
  };
  return producerFor("ladder")!("acquisition-41", cache)?.blocs ?? [];
}

/** The acts the sheet offers. */
function actsOver(...asked: Parameters<typeof blocksOver>): Action[] {
  const block = blocksOver(...asked).find((one) => one?.type === "actions") as { actions?: Action[] } | undefined;
  return Object.values(block ?? {}).flatMap((value) => (Array.isArray(value) ? (value as (Action | null)[]).filter((act) => act !== null) : []));
}

/** Everything the sheet says. */
const wordsOver = (...asked: Parameters<typeof blocksOver>): string => JSON.stringify(blocksOver(...asked)).replace(/\u00a0/g, " ");

const WAITING = {
  uid: "act-1", verb: "discard_staged", title: TITLE, state: "queued", waitReason: "items_held", journeyId: "journey-41",
  mediaId: "medium-41", cancellable: true, mine: true,
} as const;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("what its card says on one line", () => {
  it("names the trackers that do not answer, which its card counts", () => {
    const silent = { rung: "searched", state: "waiting", at: null, reason: "tracker_unreachable", resumes: "auto", tracker: "alpha, beta" };

    expect(wordsOver({ ladder: [silent] })).toContain("alpha et beta ne répondent pas"); // french-ok: rendered
  });
});

describe("a medium that copies, or waits for its disk", () => {
  it.each(["waiting", "copying", "stalled"])("can be abandoned from its journey while it is %s", (state) => {
    const ladder = [LADDER[0], { ...LADDER[1], filing: { ...FILING, state } }];

    const abandon = actsOver({ ladder }).filter((act) => act.target?.["journey-abandon"] !== undefined);

    expect(abandon.map((act) => act.target)).toEqual([{ "journey-abandon": TITLE, "staged-medium": "medium-41", "journey-id": "journey-41" }]);
  });

  it("says the act that waits and takes it back, in place of asking a second one", () => {
    const acts = actsOver({}, [WAITING]);

    expect(acts.some((act) => act.target?.["journey-abandon"] !== undefined)).toBe(false);
    expect(acts.filter((act) => act.target?.["queued-act-cancel"] !== undefined).map((act) => act.target)).toEqual([{ "queued-act-cancel": "act-1" }]);
    expect(wordsOver({}, [WAITING])).toContain("En file — Mise en quarantaine");
  });

  it("keeps its own act while its neighbour's waits on the folder they share", () => {
    const acts = actsOver({ mediaId: null, removalMediaId: "medium-41" }, [{ ...WAITING, journeyId: "journey-42" }]);

    expect(acts.filter((act) => act.target?.["journey-abandon"] !== undefined).map((act) => act.target))
      .toEqual([{ "journey-abandon": TITLE, "staged-medium": "medium-41", "journey-id": "journey-41" }]);
  });

  it("offers neither once the act runs, nor once the medium left the staging", () => {
    const running = actsOver({}, [{ ...WAITING, state: "running", cancellable: false, waitReason: null }]);
    const filed = actsOver({ mediaId: null });

    for (const act of [...running, ...filed]) {
      expect(act.target?.["journey-abandon"]).toBeUndefined();
      expect(act.target?.["queued-act-cancel"]).toBeUndefined();
    }
  });

  it("offers it on its card too, there alone", () => {
    expect(filingAbandonCardAct(CARD)?.attributes).toEqual({ "data-journey-abandon": TITLE, "data-staged-medium": "medium-41", "data-journey-id": "journey-41" });
    expect(filingAbandonCardAct({ ...CARD, ladder: [LADDER[0]] } as unknown as QueueCard)).toBeUndefined();
    expect(filingAbandonCardAct({ ...CARD, mediaId: null })).toBeUndefined();
  });
});

describe("a filed medium under its Plex check", () => {
  const CHECKED = [LADDER[0], { rung: "shelved", state: "done", at: 1790000001 }];

  it("is not asked to be checked again while it waits between two looks", () => {
    const requeue = (card: Record<string, unknown>) => actsOver({ mediaId: null, ...card })
      .filter((act) => act.target?.["journey-requeue"] !== undefined);

    expect(requeue({ ladder: [...CHECKED, { rung: "verified", state: "waiting", at: null }],
      plexCheck: { since: 1790000002, until: 1790000107 } })).toEqual([]);
    expect(requeue({ ladder: [...CHECKED, { rung: "verified", state: "blocked", at: null, reason: "plex_match" }] })).toHaveLength(1);
  });
});

describe("a journey stopped on purpose", () => {
  const STOPPED = { failedStep: "scrape", failedReason: { code: "step.stopped", params: { by: "Camille" } } };
  const FAILED = "échou"; // french-ok: the word a stop must never say

  it("says so on its card, with whose act it was when that is known", () => {
    const words = (reason: unknown) => mediumCardMarkup({
      title: TITLE, failedStep: "scrape", failedReason: reason,
    } as unknown as MediumCard);

    expect(words(STOPPED.failedReason)).toContain("Arrêté volontairement par Camille"); // french-ok: the words of the catalogue
    expect(words({ code: "step.stopped", params: {} })).toContain("Arrêté volontairement à l"); // french-ok: the words of the catalogue
    expect(words(STOPPED.failedReason)).not.toContain(FAILED);
  });

  it("says it on its sheet, and that a relaunch takes it up again", () => {
    expect(wordsOver(STOPPED)).toMatch(/Arrêté volontairement par Camille. Rien n.a échoué/); // french-ok: the words of the catalogue
  });

  it("keeps saying it once resumed, where a step that failed is still said blocked", () => {
    const lifted = (stopped: boolean) => wordsOver({
      ladder: [{ ...LADDER[0], blocks: [{ reason: "step_error", since: 1790000000, resumedAt: 1790000060, ...(stopped ? { stopped } : {}) }] }],
    });

    expect(lifted(true)).toContain("arrêté volontairement"); // french-ok: the words of the catalogue
    expect(lifted(true)).not.toContain("bloqué —"); // french-ok: the words of the catalogue
    expect(lifted(false)).toContain("bloqué —"); // french-ok: the words of the catalogue
  });
});
