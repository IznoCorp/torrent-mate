// Row 1005: the downloads list card says the SERVED judgement of an obligation, as its panel does — one
// derivation (`obligation-state.ts`) read by the card, the panel, the removal confirmations and the alert.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import en from "../../i18n/en.json";
import fr from "../../i18n/fr.json";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { freezeClock } from "../../lib/clock";
import { dayOf } from "./format";
import { messageOf } from "./obligation-outcome";
import { standsOpen, stateOf } from "./obligation-state";
import { factsOf, hoursSharedOf, sharedTimeOf } from "./panel-torrent";
import { alertOf, type Download, type Obligation } from "./queries";
import { obligationParagraphs, runningOn, switchStoppedWords } from "./cross-seed-verbs";
import { openRemoveConfirm } from "./remove-verb";
import { codesOf, torrentItemMarkup } from "./torrent-card";

// READ BEFORE THE DEADLINES THE CASES NAME: one already passed reads « reached » (its own cases).
freezeClock("2026-09-20");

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
  // ROW 976: no sweep ever read the torrent and the floor has elapsed since the writing — what the delete
  // permit frees it on. Met, with no stamp and by no observed arm.
  ["met by the time elapsed, never read", { satisfiedBy: "elapsed" }, "met", "obligationMetNowBy.elapsed"],
  ["met by seed time, dated", { satisfiedAt: 1790900000, satisfiedBy: "seedTime" }, "met", "obligationMetBy.seedTime"],
  ["met, arm unknown, dated", { satisfiedAt: 1790900000 }, "met", "obligationMet"],
  ["met earlier, owed again", { metEarlierAt: 1790700000 }, "running", "obligationMetEarlier"],
  ["broken", { breachedAt: 1790950000 }, "broken", "obligationBroken"],
  // THE SERVER STAMPS A BREACH ON EVERY UNRELEASED ROW UNDER A REPLACED PATH, a met one included: a row met
  // before (or at) the stamp is met, never « rompue »; met after it, or met undated, it is broken.
  ["met, then stamped by a breach", { satisfiedAt: 1790900000, satisfiedBy: "ratio", breachedAt: 1790950000 }, "met", "obligationMetBy.ratio"],
  ["met at the very instant of the breach", { satisfiedAt: 1790950000, satisfiedBy: "seedTime", breachedAt: 1790950000 }, "met", "obligationMetBy.seedTime"],
  ["met after the breach", { satisfiedAt: 1790970000, satisfiedBy: "ratio", breachedAt: 1790950000 }, "broken", "obligationBroken"],
  ["met undated, with a breach stamp", { satisfiedBy: "seedTime", breachedAt: 1790950000 }, "broken", "obligationBroken"],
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
      date: dayOf(
        state === "released" ? obligation.releasedAt!
          : state === "broken" ? obligation.breachedAt!
            : obligation.metEarlierAt ?? obligation.satisfiedAt ?? 0,
      ),
    }));
  });

  // ROW 1005 (review a1, finding 1): the panel's lead block (« Atteinte le … ») is the same judgement — a
  // breach met LATER is « rompue » on the card, in the line and in the lead, with no green lead over it.
  it.each(SHAPES)("%s: the lead says no more than the state", (_name, fields, state) => {
    const obligation = { ...running, ...fields };

    expect(messageOf(obligation)?.outcome).toBe(
      state === "released" ? "released" : state === "met" && obligation.satisfiedAt !== null ? "met" : undefined,
    );
  });

  it("draws no « Atteinte » lead over a breach met later, and the card, line and alert say « rompue »", () => {
    const late = { ...running, satisfiedAt: 1790970000, satisfiedBy: "ratio" as const, breachedAt: 1790950000 };

    expect(messageOf(late)).toBeNull();
    expect(stateOf(late)).toBe("broken");
    expect(marksOf(late)).toEqual({ open: false, done: false });
    expect(panelLine(late)).toBe(i18next.t("screens.torrents.panel.obligationBroken", { date: dayOf(late.breachedAt) }));
    expect(alertOf([], [entry], [late]).breached.size).toBe(1);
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

describe("a seed time under an hour says its minutes, never « 0 h »", () => {
  // Journeys of 2026-12-25: a torrent that had shared for forty minutes read « 0 h partagées ».
  it.each([
    [40 * 60, "40 min partagées"], // french-ok: the rendered line
    [59 * 60 + 59, "59 min partagées"], // french-ok: the rendered line
    // french-ok: the rendered line
    [30, "moins d'une minute partagée"],
    // A torrent that never seeded is told apart from one that has for a few seconds.
    [0, "pas encore partagé"], // french-ok: the rendered line
    [3600, "1 h partagées"], // french-ok: the rendered line
  ])("%s s reads « %s »", (seconds, said) => {
    expect(sharedTimeOf(seconds)).toBe(said);
  });

  it("is what the panel's « Relevé » says", () => {
    const obligation = { ...running, accumulatedSeedTimeSeconds: 40 * 60 };
    const observed = factsOf(entry, obligation).find((line) => line.c === i18next.t("screens.torrents.panel.observed"))?.v;

    expect(observed).toContain("40 min");
    expect(observed).not.toContain("0 h");
  });
});

describe("what ends an obligation is what is running, as the card reads it", () => {
  it("lists a running obligation of a cross-seed's entry, and not one met by the seed time", () => {
    const met = { ...running, satisfiedBy: "seedTime" as const };

    expect(runningOn([running.infoHash], [running, { ...met, infoHash: "other" }])).toEqual([running]);
    expect(runningOn([running.infoHash], [met])).toEqual([]);
  });

  // ROW 1005 (auditor E1): the server stamps a breach on every unreleased row under a replaced path, a met
  // one included — such a row is met, so it is NOT in alert, its card says « terminée » and its dialogs are silent.
  it("counts a breach in alert only where no dated meeting stands at or before it", () => {
    const stamped = { ...running, satisfiedAt: 1790900000, satisfiedBy: "ratio" as const, breachedAt: 1790950000 };
    const inAlert = (obligation: Obligation) => alertOf([], [entry], [obligation]).breached.size;

    expect(inAlert(stamped)).toBe(0);
    expect(inAlert({ ...stamped, satisfiedAt: 1790950000 })).toBe(0);
    expect(inAlert({ ...stamped, satisfiedAt: 1790970000 })).toBe(1);
    expect(inAlert({ ...running, breachedAt: 1790950000 })).toBe(1);
    expect(inAlert({ ...running, satisfiedBy: "seedTime" })).toBe(0);
    expect(marksOf(stamped)).toEqual({ open: false, done: true });
    expect(runningOn([running.infoHash], [stamped])).toEqual([]);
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

  // « La retirer » could be the obligation or the torrent. The sentence names what is removed.
  it.each(["obligationBody", "obligationReachedBody"])("names the torrent it removes, never a bare « la » (%s)", (key) => {
    expect(i18next.t(`verbs.trackers.remove.${key}`)).toMatch(/retirer le torrent maintenant la clôt/i); // french-ok: rendered
  });

  // THE CASES, BEFORE ROW 1005 → AFTER: running named → named; met by the seed time with no
  // `satisfiedAt` named (« en cours », false) → silent; met earlier named → named. Never « libre », and never
  // silent for an obligation the server judges unmet.
  it.each([
    ["running", {}, true],
    ["met by the seed time, with no satisfiedAt", { satisfiedBy: "seedTime" as const }, false],
    ["met earlier, owed again under today's rule", { metEarlierAt: 1790700000 }, true],
    ["met, then stamped by a breach", { satisfiedAt: 1790900000, satisfiedBy: "ratio" as const, breachedAt: 1790950000 }, false],
    // REVIEW a1, finding 2: the states no dialog test posed. A broken, a released or a met-by-ratio obligation
    // is not running: « Retirer » closes nothing, so it names nothing.
    ["broken", { breachedAt: 1790950000 }, false],
    ["released", { releasedAt: 1790960000, releasedBy: "removedHere" as const }, false],
    ["met by the ratio, with no satisfiedAt", { satisfiedBy: "ratio" as const }, false],
    ["met by the ratio, dated", { satisfiedAt: 1790900000, satisfiedBy: "ratio" as const }, false],
  ])("an obligation %s", async (_name, fields, named) => {
    const said = await confirmation({ ...running, ...fields });

    expect(said.includes(body)).toBe(named);
    expect(said.includes(i18next.t("verbs.trackers.remove.obligation", { tracker: "c411" }))).toBe(named);
    expect(said).not.toMatch(/libre|libérée/);
  });

  it("says a passed deadline is reached and checked at the next reading, never « before it is met »", async () => {
    freezeClock("2031-01-01");
    try {
      const said = await confirmation(running);
      expect(said).toContain("Échéance atteinte, vérification au prochain relevé"); // french-ok: the operator's words
      expect(said).not.toContain(body);
    } finally {
      freezeClock("2026-09-20");
    }
  });
});

// ROW 1019: an obligation whose seed rule is UNKNOWN (its tracker's rules are not written) is served floors of 0
// that mean nothing. The panel said « 0 h » and « en cours »; every printer now says what the Trackers say.
describe("an obligation whose rules are not written", () => {
  const WRITTEN_UNKNOWN = { seedRule: "unknown" as const, minimumRatio: 0, minimumSeedTimeSeconds: 0 };
  // AS THE SERVER SERVES IT: floors 0, no ratio that frees it, nothing read yet, today's rule unread.
  const unwritten: Obligation = {
    ...running, ...WRITTEN_UNKNOWN, requiredRatio: null, ruleShown: "same", writtenRule: WRITTEN_UNKNOWN,
    todayRule: null, observedRatio: null, accumulatedSeedTimeSeconds: null,
  };
  // The entry beside it, as the server serves it for such a row (`_deadline_state`): rules unwritten, no date.
  const served: Download = { ...entry, deadlineState: "rulesUnwritten", rulesTracker: "c411", deadline: null };
  const UNWRITTEN = i18next.t("screens.torrents.panel.obligationRulesUnwritten");
  const RUNNING_WORDS = i18next.t("screens.torrents.panel.obligationRunning");
  const line = (label: string, from: Obligation = unwritten): string | undefined =>
    factsOf(served, from).find((fact) => fact.c === i18next.t(`screens.torrents.panel.${label}`))?.v;

  // THE ORDER IS KEPT: a row the server closed is closed whatever rule it was owed under.
  it.each([
    ["owed, no rule", {}, "unknown"],
    ["owed again after an older stamp", { metEarlierAt: 1790700000 }, "unknown"],
    ["released", { releasedAt: 1790960000, releasedBy: "removedHere" as const }, "released"],
    ["broken", { breachedAt: 1790950000 }, "broken"],
    ["met, as the server judges it", { satisfiedBy: "ratio" as const }, "met"],
  ])("%s reads %s", (_name, fields, state) => {
    expect(stateOf({ ...unwritten, ...fields })).toBe(state);
  });

  it("is the only state a known rule never reaches", () => {
    expect(stateOf({ ...running, seedRule: "time_only" })).toBe("running");
    expect(stateOf({ ...running, seedRule: "time_or_ratio" })).toBe("running");
  });

  it("stands open as a running one does, and a closed one does not", () => {
    expect(standsOpen(unwritten)).toBe(true);
    expect(standsOpen(running)).toBe(true);
    expect(standsOpen({ ...unwritten, releasedAt: 1790960000, releasedBy: "removedHere" })).toBe(false);
    expect(standsOpen({ ...unwritten, breachedAt: 1790950000 })).toBe(false);
    expect(standsOpen({ ...unwritten, satisfiedBy: "seedTime" })).toBe(false);
  });

  it("says « règles non renseignées » on the panel's lines, never « en cours » nor « 0 h »", () => {
    const hours = i18next.t("screens.torrents.panel.hours", { hours: "0" });

    expect(line("obligation")).toBe(UNWRITTEN);
    expect(line("obligation")).not.toBe(RUNNING_WORDS);
    expect(line("seedOwed")).toBe(UNWRITTEN);
    expect(JSON.stringify(factsOf(served, unwritten))).not.toContain(hours);
  });

  it("draws no ratio line, even from a ratio the server should not have served", () => {
    expect(line("ratioFrees", { ...unwritten, requiredRatio: 1.1 })).toBeUndefined();
    expect(line("ratioFrees", { ...running, seedRule: "time_or_ratio" })).toBeDefined();
  });

  it("keeps what the torrent has done, said as it is read", () => {
    expect(line("observed")).toBe(i18next.t("screens.torrents.panel.notObserved"));
    expect(line("observed", { ...unwritten, observedRatio: 0.4, accumulatedSeedTimeSeconds: 3 * 3600 }))
      .toBe(`${i18next.t("screens.torrents.panel.observedRatio", { ratio: "0,40" })} · ${
        i18next.t("screens.torrents.panel.observedSeedTime", { hours: "3" })}`);
  });

  it("prints the deadline the server served — the rules unwritten — and no due date", () => {
    expect(line("deadline")).toBe(i18next.t("screens.torrents.deadlineStates.rulesUnwritten", { tracker: "c411" }));
    expect(line("deadline")).not.toContain(i18next.t("screens.torrents.deadline", { date: "" }).trim());
  });

  it("wears no « en cours » mark nor « terminée » one on its card, and its legend names neither", () => {
    expect(marksOf(unwritten)).toEqual({ open: false, done: false });
    const words = codesOf(served, unwritten, false).map((code) => code.word);

    expect(words).not.toContain(i18next.t("screens.torrents.obligationOpen"));
    expect(words).not.toContain(i18next.t("screens.torrents.obligationDone"));
    expect(torrentItemMarkup(served, unwritten, false, () => undefined))
      .toContain(i18next.t("screens.torrents.deadlineStates.rulesUnwritten", { tracker: "c411" }));
  });

  it("is not in the alert, which counts what is broken", () => {
    expect(alertOf([], [entry], [unwritten]).breached.size).toBe(0);
  });

  it("names the cross-seed cut with the rules unwritten, never « en cours »", () => {
    const [paragraph] = obligationParagraphs(runningOn([unwritten.infoHash], [unwritten]));
    const said = JSON.stringify(paragraph);

    expect(said).toContain(i18next.t("verbs.crossSeed.obligationUnwritten", { tracker: "c411", title: "" }));
    expect(said).toContain(i18next.t("verbs.crossSeed.obligationUnwrittenBody"));
    expect(said).not.toContain(i18next.t("verbs.crossSeed.obligationBody"));
  });

  // THE APPLICATION CANNOT PROMISE WHAT AN UNKNOWN RULE WOULD MEAN: no « closed released », « never in breach » nor
  // « before it is fulfilled » — it says it does not know, and that the removal stops the sharing.
  it.each([
    ["fr", fr.verbs.trackers.remove, fr.verbs.crossSeed],
    ["en", en.verbs.trackers.remove, en.verbs.crossSeed],
  ])("promises nothing about a breach or a release in its %s dialog sentences", (_language, remove, crossSeed) => {
    for (const words of [remove.obligationUnwritten, remove.obligationUnwrittenBody, crossSeed.obligationUnwritten, crossSeed.obligationUnwrittenBody]) {
      expect(words).not.toMatch(/libér|infraction|clôt|rompu|breach|releas|closes|never/i);
    }
    expect(remove.obligationUnwrittenBody).toMatch(/TorrentMate/);
    expect(crossSeed.obligationUnwrittenBody).toMatch(/TorrentMate/);
  });

  it("is named by the removal's confirmation as kept for its unwritten rules, never as « en cours »", async () => {
    shown.dialogs.length = 0;
    shown.downloads = [{ ...served, tracker: null }];
    shown.obligations = [unwritten];
    openRemoveConfirm(served.infoHash, "");
    await new Promise((done) => setTimeout(done, 0));
    const said = JSON.stringify(shown.dialogs[0]);

    expect(said).toContain(i18next.t("verbs.trackers.remove.obligationUnwritten", { tracker: "c411" }));
    expect(said).toContain(i18next.t("verbs.trackers.remove.obligationUnwrittenBody"));
    expect(said).not.toContain(i18next.t("verbs.trackers.remove.obligation", { tracker: "c411" }));
    expect(said).not.toContain(i18next.t("verbs.trackers.remove.obligationBody"));
  });
});

// A SWITCH TURNED OFF WITH ITS RUNNING PAIRS never cuts a cross-seed that still owes its seeding, or of
// which nothing says it does not: the save's answer counts those kept, and the status message says them.
describe("a switch turned off with its running cross-seeds", () => {
  it("says every one was cut when the save kept none seeding", () => {
    expect(switchStoppedWords("c411", { owed: 0, unknown: 0 }))
      .toBe(i18next.t("verbs.crossSeed.switchOffStoppedDone", { tracker: "c411" }));
  });

  it("says how many are kept seeding, and why, when the save kept some", () => {
    const said = switchStoppedWords("c411", { owed: 2, unknown: 1 });

    expect(said).not.toContain(i18next.t("verbs.crossSeed.switchOffStoppedDone", { tracker: "c411" }));
    expect(said).toContain(i18next.t("verbs.crossSeed.switchOffKeptDone", { tracker: "c411" }));
    expect(said).toContain(i18next.t("verbs.crossSeed.switchOffKeptOwed", { count: 2 }));
    expect(said).toContain(i18next.t("verbs.crossSeed.switchOffKeptUnknown", { count: 1 }));
    expect(said).toMatch(/2 cross-seeds.*1 cross-seed /);
  });

  it("names only the reason that holds", () => {
    const said = switchStoppedWords("c411", { owed: 1, unknown: 0 });

    expect(said).toContain(i18next.t("verbs.crossSeed.switchOffKeptOwed", { count: 1 }));
    expect(said).not.toContain(i18next.t("verbs.crossSeed.switchOffKeptUnknown", { count: 1 }));
  });
});
