// Row 1005: the downloads list card says the SERVED judgement of an obligation, as its panel does — one
// derivation (`obligation-state.ts`) read by the card, the panel, the removal confirmations and the alert.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { dayOf } from "./format";
import { stateOf } from "./obligation-state";
import { factsOf, hoursSharedOf } from "./panel-torrent";
import { alertOf, type Download, type Obligation } from "./queries";
import { runningOn } from "./cross-seed-verbs";
import { openRemoveConfirm } from "./remove-verb";
import { codesOf, torrentItemMarkup } from "./torrent-card";

const [seeded] = DOWNLOADS as unknown as Download[];
const entry: Download = { ...seeded, tracker: "c411", crossSeed: null };

// A RUNNING OBLIGATION (invented figures): 72 h owed, nothing closed, no stamp.
const running: Obligation = {
  infoHash: entry.infoHash, sourceTracker: "c411", title: null, dispatchedPath: null, minimumRatio: 1,
  requiredRatio: 1.1, seedRule: "time_or_ratio", minimumSeedTimeSeconds: 72 * 3600, observedRatio: 0.28,
  accumulatedSeedTimeSeconds: 91 * 3600, ruleShown: "today",
  writtenRule: { seedRule: "time_or_ratio", minimumRatio: 0, minimumSeedTimeSeconds: 72 * 3600 },
  todayRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 },
  metEarlierAt: null, hitAndRunCount: null, addedAt: 1790601605, satisfiedAt: null, satisfiedBy: null,
  breachedAt: null, releasedAt: null, releasedBy: null, crossSeedOf: null,
};

// EVERY SHAPE the server serves, with the state it is and the panel's « Obligation » line (key, dated).
const SHAPES: [string, Partial<Obligation>, ReturnType<typeof stateOf>, string][] = [
  ["owed", {}, "running", "obligationRunning"],
  // ROW 1005: met by the seed time NOW, the old stamp dating a looser rule — served with no `satisfiedAt`.
  ["met by seed time, undated", { satisfiedBy: "seedTime" }, "met", "obligationMetNowBy.seedTime"],
  ["met by ratio, undated", { satisfiedBy: "ratio" }, "met", "obligationMetNowBy.ratio"],
  ["met by seed time, dated", { satisfiedAt: 1790900000, satisfiedBy: "seedTime" }, "met", "obligationMetBy.seedTime"],
  ["met, arm unknown, dated", { satisfiedAt: 1790900000 }, "met", "obligationMet"],
  ["met earlier, owed again", { metEarlierAt: 1790700000 }, "running", "obligationMetEarlier"],
  ["broken", { breachedAt: 1790950000 }, "broken", "obligationBroken"],
  ["released", { releasedAt: 1790960000, releasedBy: "removedHere" }, "released", "obligationReleased"],
];

/** The card's own obligation marks of an entry, as markup. */
const marksOf = (obligation: Obligation, breached = false): { open: boolean; done: boolean } => {
  const markup = torrentItemMarkup(entry, obligation, breached, () => undefined);
  return { open: markup.includes("torrents/obligation-open"), done: markup.includes("torrents/obligation-done") };
};
/** The words of the panel's « Obligation » line. */
const panelLine = (obligation: Obligation): string | undefined =>
  factsOf(entry, obligation).find((line) => line.c === i18next.t("screens.torrents.panel.obligation"))?.v;

describe("where an obligation stands", () => {
  it.each(SHAPES)("%s reads as the server judges it", (_name, fields, state) => {
    expect(stateOf({ ...running, ...fields })).toBe(state);
  });
});

describe("the card and the panel say one state from one served fact", () => {
  it.each(SHAPES)("%s", (_name, fields, state, key) => {
    const obligation = { ...running, ...fields };
    const marks = marksOf(obligation);

    expect(marks.open).toBe(state === "running");
    expect(marks.done).toBe(state === "met");
    expect(panelLine(obligation)).toBe(i18next.t(`screens.torrents.panel.${key}`, {
      date: dayOf(obligation.releasedAt ?? obligation.breachedAt ?? obligation.metEarlierAt ?? obligation.satisfiedAt ?? 0),
    }));
  });

  it("never says « en cours » of a row met by the seed time, nor draws a due date for it", () => {
    // THE ROW OF THE DEFECT: served met (deadline state `met`), `satisfiedAt` null, `satisfiedBy` seedTime.
    const met = { ...running, satisfiedBy: "seedTime" as const };
    const done: Download = { ...entry, deadlineState: "met", deadline: null };
    const markup = torrentItemMarkup(done, met, false, () => undefined);

    expect(markup).not.toContain("torrents/obligation-open");
    expect(markup).not.toContain("torrents/deadline");
    expect(markup).toContain("torrents/obligation-done");
    expect(codesOf(done, met, false).map((code) => code.word)).toContain(i18next.t("screens.torrents.obligationDone"));
    expect(codesOf(done, met, false).map((code) => code.word)).not.toContain(i18next.t("screens.torrents.obligationOpen"));
  });
});

describe("the hours a torrent has shared are floored, never rounded up", () => {
  it.each([
    [71.68, "71"], [71.99, "71"], [72, "72"], [0.4, "0"], [90.5, "90"],
  ])("%s h reads %s h", (hours, said) => {
    expect(hoursSharedOf(hours * 3600)).toBe(said);
  });

  it("is what the panel's « Relevé » says beside the « Partage dû »", () => {
    const obligation = { ...running, accumulatedSeedTimeSeconds: Math.round(71.68 * 3600) };
    const observed = factsOf(entry, obligation).find((line) => line.c === i18next.t("screens.torrents.panel.observed"))?.v;

    expect(observed).toContain(i18next.t("screens.torrents.panel.observedSeedTime", { hours: "71" }));
    expect(observed).not.toContain("72");
  });
});

describe("what ends an obligation is what is running, as the card reads it", () => {
  it("lists a running obligation of a cross-seed's entry, and not one met by the seed time", () => {
    const met = { ...running, satisfiedBy: "seedTime" as const };

    expect(runningOn([running.infoHash], [running, { ...met, infoHash: "other" }])).toEqual([running]);
    expect(runningOn([running.infoHash], [met])).toEqual([]);
  });

  it("counts a broken obligation in alert whatever stamp it also carries, as the panel says it broken", () => {
    const broken = { ...running, breachedAt: 1790950000, satisfiedAt: 1790900000, satisfiedBy: "ratio" as const };

    expect(stateOf(broken)).toBe("broken");
    expect(alertOf([], [entry], [broken]).breached.size).toBe(1);
    expect(alertOf([], [entry], [{ ...running, satisfiedBy: "seedTime" }]).breached.size).toBe(0);
  });
});

const shown = vi.hoisted(() => ({ dialogs: [] as unknown[], downloads: [] as unknown[], obligations: [] as unknown[] }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  dialog: { open: (descriptor: unknown) => shown.dialogs.push(descriptor) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  sharedQueryClient: {
    ensureQueryData: ({ queryKey }: { queryKey: string[] }) => Promise.resolve(
      queryKey[0].endsWith("downloads") ? { downloads: shown.downloads } : { items: shown.obligations },
    ),
  },
}));

describe("the removal's confirmation names the obligations it would end", () => {
  // AN ENTRY ON NO CONFIGURED TRACKER, so the tracker is named by the obligation's paragraph alone.
  const alone: Download = { ...entry, tracker: null };
  /** What the confirmation says when the entry owes `owes`. */
  const confirmation = async (owes: Obligation): Promise<string> => {
    shown.dialogs.length = 0;
    shown.downloads = [alone];
    shown.obligations = [owes];
    openRemoveConfirm(alone.infoHash, "");
    await new Promise((done) => setTimeout(done, 0));
    return JSON.stringify(shown.dialogs[0]);
  };
  const body = i18next.t("verbs.trackers.remove.obligationBody");

  // THE THREE CASES, BEFORE ROW 1005 → AFTER: running named → named; met by the seed time with no
  // `satisfiedAt` named (« en cours », false) → silent; met earlier named → named. Never « libre », and never
  // silent for an obligation the server judges unmet.
  it.each([
    ["running", {}, true],
    ["met by the seed time, with no satisfiedAt", { satisfiedBy: "seedTime" as const }, false],
    ["met earlier, owed again under today's rule", { metEarlierAt: 1790700000 }, true],
  ])("an obligation %s", async (_name, fields, named) => {
    const said = await confirmation({ ...running, ...fields });

    expect(said.includes(body)).toBe(named);
    expect(said.includes(i18next.t("verbs.trackers.remove.obligation", { tracker: "c411" }))).toBe(named);
    expect(said).not.toMatch(/libre|libérée/);
  });
});
