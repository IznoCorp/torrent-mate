// A running passage's second line says how long it has been going (B-538).
//
// WHAT MAKES THIS NON-VACUOUS. The ended row's line is held beside it, so a
// running row reading empty — the defect, one text line shorter than the same
// row once ended — fails by the empty string, and the elapsed words are the
// committed resource's, read through the translator the page uses.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { runLabel, whatItDid, whenItRan } from "./run-list";

const STARTED = "2026-08-14T05:08:22+00:00";
const run = (extra: object) => ({
  runUid: "a", trigger: "completion", dryRun: false, startedAt: STARTED, endedAt: null,
  outcome: "running", durationS: null, kind: "pipeline", command: null, steps: [], ...extra,
}) as unknown as Parameters<typeof whatItDid>[0];
const say = i18next.t.bind(i18next) as unknown as Parameters<typeof whatItDid>[1];

describe("whatItDid", () => {
  it("says a running passage's elapsed minutes on its second line", () => {
    const now = Date.parse(STARTED) + 7 * 60_000 + 30_000;
    expect(whatItDid(run({}), say, now)).toBe(i18next.t("screens.system.runRunningSince", { count: 7 }));
  });

  it("says under a minute in words, never « 0 min »", () => {
    const now = Date.parse(STARTED) + 20_000;
    expect(whatItDid(run({}), say, now)).toBe(i18next.t("screens.system.runRunningJustNow"));
  });

  it("keeps the ended passage's report", () => {
    const ended = run({ outcome: "success", durationS: 104, endedAt: STARTED });
    expect(whatItDid(ended, say)).toBe("rien de nouveau · 1 min 44"); // french-ok: the rendered line, asserted
  });
});

// ROW 414 D22. A tunnel passage's row said « 14 h 25 · The Rookie · réussi · 1
// rangé » for each of eight seasons opened together: its opening, no season, no
// release, its duration the sibling's medium-lock wait. And a tunnel still
// climbing had no row. Each line below is the one a seen row did not say.
describe("one medium's tunnel passage", () => {
  const ENDED = "2026-08-14T07:41:05+00:00";
  const passage = (extra: object) => run({
    subject: "The Rookie", season: 4, release: "The.Rookie.S04.1080p", outcome: "success",
    endedAt: ENDED, durationS: 132, steps: [{ name: "dispatch", status: "success", successCount: 1 }], ...extra,
  });
  const clock = (instant: string) => {
    const at = new Date(instant);
    return `${String(at.getHours()).padStart(2, "0")}\u00a0h\u00a0${String(at.getMinutes()).padStart(2, "0")}`;
  };

  it("is dated by its filing and names its season", () => {
    const label = runLabel(passage({}), say as never);
    expect(label).toContain(clock(ENDED));
    expect(label).not.toContain(clock(STARTED));
    expect(label.endsWith(`The Rookie · ${i18next.t("screens.system.runSeason", { season: 4 })}`)).toBe(true);
  });

  it("names its release after what it did", () => {
    expect(whatItDid(passage({}), say)).toBe("1 rangé · 2 min 12 · The.Rookie.S04.1080p"); // french-ok: the rendered line
  });

  it("says the rung a running tunnel is on", () => {
    const now = Date.parse(STARTED) + 7 * 60_000;
    const live = passage({ outcome: "running", endedAt: null, durationS: null, steps: [{ name: "dispatch", status: "running" }] });
    expect(whatItDid(live, say, now))
      .toBe(`${i18next.t("screens.run.step.dispatch")} · ${i18next.t("screens.system.runRunningSince", { count: 7 })}`);
    expect(runLabel(live, say as never)).toContain(clock(STARTED));
  });
});

// One run, two instants: the header said « 02 h 18 » (its filing) where the run list said
// « 02 h 17 » (its start), each bare. An hour now says what it is.
describe("the hour a passage shows", () => {
  it("says it is the start when the passage is dated by its start", () => {
    expect(whenItRan(run({}))).toMatch(/^début /); // french-ok: the rendered word
  });

  it("says it is the end when the passage is dated by its filing", () => {
    const filed = run({ subject: "The Rookie", endedAt: "2026-08-14T07:41:05+00:00" });
    expect(whenItRan(filed)).toMatch(/^fin /); // french-ok: the rendered word
  });
});
