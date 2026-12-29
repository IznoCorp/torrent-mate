// Row 866 and row 864: what a journey kept for seeding, closed by the triage, or refused at its ingest says.
//
// WHAT MAKES THIS NON-VACUOUS. Each leg reads the RENDERED words against the catalogue's own:
// - a closure of the triage that reopened, or fell back on a bare key, fails the card's leg;
// - a closed journey whose unreached rungs still read « à venir » fails the sheet's ladder leg;
// - a sheet whose first line is not the closure's sentence fails the first-line leg;
// - a removed follow whose sheet keeps only the chip fails the « suivi retiré » leg;
// - a refused ingest worded by its bare step, its reason dropped, fails the sheet's and the passage's legs.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { closureMarkup } from "./closure-markup";
import { runErrorInWords } from "../../lib/reasons";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined,
  screens: undefined,
  toast: { show: () => undefined },
  redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

type Closure = NonNullable<MediumCard["closure"]>;
const ID = "journey-866";
const KEYS = [
  "requested",
  "searched",
  "grabbed",
  "downloading",
  "arrived",
  "identified",
  "shelved",
  "verified",
];
// The ladder a journey closed at its ingest answers: lived to the download, stopped on « arrivé », then not applicable.
const CLOSED_LADDER = KEYS.map((rung, index) => ({
  rung,
  state: index < 4 ? "done" : index === 4 ? "pending" : "skipped",
  at: null,
}));

/** The words a card draws, tags out. */
function wordsOf(card: Partial<MediumCard>): string {
  return mediumCardMarkup({ title: "Glass Harbour", ...card })
    .replace(/<[^>]*>/g, " ")
    .replace(/[ \n]+/g, " ");
}

/** The journey sheet's blocks, over one card of the queue and the stages its journey answers. */
function sheetOf(
  card: Record<string, unknown>,
  stages: unknown[],
): { type: string; text?: string; lignes?: { c: string; v: string }[] }[] {
  const own = {
    title: "Glass Harbour",
    journeyId: ID,
    ids: { tmdb: 900001 },
    kind: "movie",
    ...card,
  };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return stages as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return {
          arrivals: [own],
          inFlight: [],
          blocked: [],
          takeable: [],
        } as Result;
      return undefined;
    },
  };
  const descriptor = producerFor("ladder")!(ID, cache);
  if (descriptor === null) throw new Error("the journey sheet did not open");
  return (descriptor.blocs ?? []).filter((block) => block !== null) as {
    type: string;
    text?: string;
    lignes?: { c: string; v: string }[];
  }[];
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a closure of the triage (row 866 (b))", () => {
  it.each(["fr", "en"])(
    "kept for seeding says it will not be filed and that its torrent stays shared, never that it reopens (%s)",
    async (lang) => {
      await i18next.changeLanguage(lang);
      const words = closureMarkup({
        reason: "kept_for_seeding",
        at: 1,
        winner: null,
      });
      expect(words).toBe(
        `${i18next.t("surfaces.card.closure.kept_for_seeding")} ${i18next.t("surfaces.card.closure.shared")}`,
      );
      expect(words).not.toContain(i18next.t("surfaces.card.closure.reopens"));
    },
  );

  it.each(["fr", "en"])(
    "no longer this instance's says it will not be filed here, and a new journey if it comes back (%s)",
    async (lang) => {
      await i18next.changeLanguage(lang);
      const words = closureMarkup({ reason: "not_own", at: 1, winner: null });
      expect(words).toBe(
        `${i18next.t("surfaces.card.closure.not_own")} ${i18next.t("surfaces.card.closure.reopens")}`,
      );
    },
  );

  it("the card of each is closed, with its sentence", () => {
    for (const reason of [
      "kept_for_seeding",
      "not_own",
    ] as Closure["reason"][]) {
      const words = wordsOf({ closure: { reason, at: 1, winner: null } });
      expect(words).toContain(i18next.t(`surfaces.card.closure.${reason}`));
      expect(words).toContain(i18next.t("surfaces.ladder.closed"));
    }
  });

  it("the mark keeps the one form the product gives it, « gardé pour le partage seul »", () => {
    const mark = "gardé pour le partage seul"; // french-ok: the one form of the rendered mark the auditor fixed (row 866)
    expect(
      i18next.t("surfaces.card.closure.kept_for_seeding").toLowerCase(),
    ).toContain(mark);
    expect(i18next.t("screens.torrents.seedOnly").toLowerCase()).toBe(mark);
  });
});

describe("a release chosen while a tracker did not answer", () => {
  it.each(["fr", "en"])("the journey names the tracker right under the rung of the choice (%s)", async (lang) => {
    await i18next.changeLanguage(lang);
    const ladder = CLOSED_LADDER.map((stage) => stage.rung === "grabbed" ? { ...stage, unansweredTrackers: ["C411"] } : stage);
    const lines = sheetOf({}, ladder).flatMap((block) => block.lignes ?? []).map((line) => line.c);
    const sentence = i18next.t("screens.acquisition.unanswered", { count: 1, trackers: "C411" });
    expect(lines.indexOf(sentence)).toBe(lines.indexOf(i18next.t("surfaces.ladder.rungs.grabbed")) + 1);
    expect(lines.filter((line) => line === sentence)).toHaveLength(1);
  });
});

describe("the sheet of a closed journey (row 866 (c))", () => {
  it("opens on the closure's sentence", () => {
    const closure = { reason: "kept_for_seeding", at: 1, winner: null };
    const blocks = sheetOf({ closure }, CLOSED_LADDER);
    expect(blocks[0]).toEqual({
      type: "note",
      text: `${i18next.t("surfaces.card.closure.kept_for_seeding")} ${i18next.t("surfaces.card.closure.shared")}`,
    });
  });

  it("reads every rung it will not reach « sans objet », the one it stopped on included, none « à venir »", () => {
    const blocks = sheetOf(
      { closure: { reason: "not_own", at: 1, winner: null } },
      CLOSED_LADDER,
    );
    const lines = blocks.find((block) => block.type === "faits")?.lignes ?? [];
    const times = lines.map((line) => line.v);
    expect(times).not.toContain(i18next.t("surfaces.ladder.upcoming"));
    expect(
      times.filter(
        (time) => time === i18next.t("surfaces.ladder.notApplicable"),
      ),
    ).toHaveLength(KEYS.length - 4);
  });

  it("reads the steps under « rangé » « sans objet » too, and drops the note about « à venir »", () => {
    const steps = [
      { rung: "sorted", state: "pending", at: null },
      {
        rung: "enriched",
        state: "pending",
        at: null,
        steps: [{ rung: "metadata", state: "pending", at: null }],
      },
    ];
    const ladder = CLOSED_LADDER.map((stage) =>
      stage.rung === "shelved" ? { ...stage, steps } : stage,
    );
    const blocks = sheetOf(
      { closure: { reason: "kept_for_seeding", at: 1, winner: null } },
      ladder,
    );
    const times = (
      blocks.find((block) => block.type === "faits")?.lignes ?? []
    ).map((line) => line.v);
    expect(times).not.toContain(i18next.t("surfaces.ladder.upcoming"));
    expect(blocks.map((block) => block.text)).not.toContain(
      i18next.t("panels.journey.provenanceNote"),
    );
  });
});

describe("a removed follow (row 866 (a))", () => {
  const RUNNING = KEYS.map((rung, index) => ({
    rung,
    state: index < 3 ? "done" : index === 3 ? "now" : "pending",
    at: null,
  }));

  it("the card keeps the short chip, the sheet says the download will still be filed", () => {
    const requester = { name: "alex", via: "followRemoved" };
    expect(wordsOf({ requester } as Partial<MediumCard>)).toContain(
      i18next.t("surfaces.card.requester.followRemoved"),
    );
    expect(wordsOf({ requester } as Partial<MediumCard>)).not.toContain(
      i18next.t("surfaces.card.requester.followRemovedLine"),
    );
    const texts = sheetOf({ requester }, RUNNING).map((block) => block.text);
    expect(texts).toContain(
      i18next.t("surfaces.card.requester.followRemovedLine"),
    );
  });

  it("a removed one-off request says the same of its download", () => {
    const texts = sheetOf(
      { requesters: [{ name: "alex", via: "requestRemoved" }] },
      RUNNING,
    ).map((block) => block.text);
    expect(texts).toContain(
      i18next.t("surfaces.card.requester.requestRemovedLine"),
    );
  });

  it.each(["followRemoved", "requestRemoved"])("a medium already filed is promised nothing (%s)", (via) => {
    // FILED, its check in Plex still out: the sheet said the download « will still be filed » over a medium shelved.
    const filed = KEYS.map((rung, index) => ({ rung, state: index < 7 ? "done" : "now", at: null }));
    const texts = sheetOf({ requester: { name: "alex", via } }, filed).map((block) => block.text);
    expect(texts).not.toContain(i18next.t(`surfaces.card.requester.${via}Line`));
  });

  it("a live follow, or a closed journey, says nothing of it", () => {
    expect(
      sheetOf({ requester: { name: "alex", via: "follow" } }, RUNNING).map(
        (block) => block.text,
      ),
    ).not.toContain(i18next.t("surfaces.card.requester.followRemovedLine"));
    const closed = {
      requester: { name: "alex", via: "followRemoved" },
      closure: { reason: "kept_for_seeding", at: 1, winner: null },
    };
    expect(
      sheetOf(closed, CLOSED_LADDER).map((block) => block.text),
    ).not.toContain(i18next.t("surfaces.card.requester.followRemovedLine"));
  });
});

// THE TRIAGE'S WAIT (preprod reading of 2026-12-26, « Avatar 5 »): the download is complete and will NOT be filed, so the
// sheet never says « il sera tout de même rangé », says the card's own reason, and its waiting rung is no bare « — ».
describe.each(["kept_for_seeding", "not_own"])("a download the triage leaves alone, its follow removed (%s)", (reason) => {
  const LEFT = KEYS.map((rung, index) => index < 4 ? { rung, state: "done", at: null }
    : index === 4 ? { rung, state: "waiting", at: null, reason, resumes: "hand", blockedSince: 900 }
    : { rung, state: "pending", at: null });
  const blocks = () => sheetOf({ requester: { name: "alex", via: "followRemoved" }, ladder: LEFT }, LEFT);

  it("never says the download will still be filed", () => {
    expect(blocks().map((block) => block.text)).not.toContain(
      i18next.t("surfaces.card.requester.followRemovedLine"));
  });

  it("says the card's own reason", () => {
    expect(blocks().map((block) => block.text)).toContain(i18next.t(`surfaces.ladder.reasons.${reason}`));
  });

  it("words its waiting rung, never a bare mark", () => {
    const lines = blocks().find((block) => block.type === "faits")?.lignes ?? [];
    const arrived = lines.find((line) => line.c === i18next.t("surfaces.ladder.rungs.arrived"));
    expect(arrived?.v).toBe(i18next.t("surfaces.ladder.waitingUntimed"));
  });
});

describe("a refused ingest names its own reason (row 864)", () => {
  const params = { name: "Glass.Harbour.2031", path: "/staging/Glass Harbour" };
  const own = i18next.t("reasons.step.ingest.transfer_refused", params);

  it("its card names the step, its journey sheet says the whole reason (row 949: the card never says a whole sentence)", () => {
    const failed = {
      failedStep: "ingest",
      failedReason: { code: "step.ingest.transfer_refused", params },
    };
    const words = wordsOf(failed as Partial<MediumCard>);
    expect(words).toContain(i18next.t("screens.run.step.ingest"));
    expect(words).not.toContain(own);
    const RUNNING = KEYS.map((rung, index) => ({
      rung,
      state: index < 4 ? "done" : index === 4 ? "failed" : "pending",
      at: null,
    }));
    expect(
      sheetOf(failed, RUNNING)
        .map((block) => block.text)
        .join(" "),
    ).toContain(own);
  });

  it("on its passage, in place of the generic refusal", () => {
    const words = runErrorInWords({
      error: "ingest failed",
      errorCode: "ingest_refused",
      errorParams: { kind: "failed", reason: "copy failed" },
      failedReason: { code: "step.ingest.transfer_refused", params },
    });
    expect(words).toBe(
      i18next.t("reasons.step.ingest.transfer_refused", params),
    );
  });

  it("a refusal naming no reason keeps its own words", () => {
    const words = runErrorInWords({
      error: "ingest failed",
      errorCode: "ingest_refused",
      errorParams: { kind: "failed", reason: "copy failed" },
      failedReason: null,
    });
    expect(words).toBe(
      i18next.t("screens.run.errors.ingest_refused", {
        kind: "failed",
        reason: "copy failed",
      }),
    );
  });
});
