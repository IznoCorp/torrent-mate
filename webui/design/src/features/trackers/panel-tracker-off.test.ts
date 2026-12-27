// A tracker's panel says only what somebody read, and finds its policy in whichever file holds it.
//
// The rehearsal's screen reading (finding 9) read « Joignabilité · Joignable » beside « Le tracker est désactivé :
// son compte n'est pas lu. »: a tracker switched off is not asked, so nothing says it answers. And on an
// environment whose `local.json5` holds the trackers, the panel said « Aucune politique réglée » over a policy
// the catalogue serves, because it looked for it under the file `tracker` alone.
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import type { Setting, Tracker } from "./queries";

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  icons: {},
}));

const { policyActions, policyNote, reachabilityLines, seedTimeOnly, statedRules } = await import("./panel-tracker");

const on = { ...(TRACKERS[0] as unknown as Tracker), enabled: true, disabled: null, reachable: true, unreachableSince: null };
const offByOperator: Tracker = { ...on, enabled: false, disabled: { by: "operator", reason: null, since: null } as Tracker["disabled"] };
const offByOutage: Tracker = {
  ...on, reachable: false, unreachableSince: 1_789_862_400,
  disabled: { by: "failure", reason: "unreachable", since: 1_789_862_400 } as Tracker["disabled"],
};

describe("a tracker's reachability line", () => {
  it("says a tracker that is on answers", () => {
    expect(reachabilityLines(on).map((line) => line.v)).toEqual([i18next.t("screens.trackers.panel.reachable")]);
  });

  it("is not drawn for a tracker switched off: nobody asks it", () => {
    expect(reachabilityLines(offByOperator)).toEqual([]);
  });

  it("still dates the outage that switched a tracker off", () => {
    const [line] = reachabilityLines(offByOutage);
    expect(line.v).not.toBe(i18next.t("screens.trackers.panel.reachable"));
    expect(line.c).toBe(i18next.t("screens.trackers.panel.reachability"));
  });
});

describe("a tracker's policy rows", () => {
  const key = `tracker.providers.${on.name}.economy.min_ratio`;

  it("are found under the local override, and open that setting's own panel", () => {
    const rows = policyActions(on.name, [{ file: "local", key, type: "number", raw: 1, precision: 1 }] as Setting[]);
    expect(rows.map((row) => row.target)).toEqual([{ setting: `local:${key}` }]);
  });

  it("are found under the tracker's file as before", () => {
    const rows = policyActions(on.name, [{ file: "tracker", key, type: "number", raw: 1, precision: 1 }] as Setting[]);
    expect(rows.map((row) => row.target)).toEqual([{ setting: `tracker:${key}` }]);
  });
});

describe("the note over a policy that sets no seed time", () => {
  // LaCale, preprod reading of 2026-12-27: « dès que sa durée de partage minimale est atteinte » over a duration
  // nobody had set.
  const time = (raw: unknown) => [
    { file: "tracker", key: `tracker.providers.${on.name}.economy.min_seed_time`, type: "duration", raw }] as Setting[];

  it("explains no duration when none is set", async () => {
    await i18next.changeLanguage("fr");
    const said = policyNote([], statedRules(on.name, time(null), 3), false);
    expect(said).toContain("Aucune durée de partage n'est renseignée"); // french-ok: the note, as rendered
    expect(said).not.toContain("est atteinte"); // french-ok: the explanation it replaces
  });

  it("explains it when it is set", () => {
    expect(statedRules(on.name, time("72h"), 3)).toBe(3);
  });
});

describe("the policy of a tracker whose obligations seed time alone meets", () => {
  // Journeys 2026-12-25, draupnirr and v3x: `seed_time_only` is on, no `min_ratio` is written, and the panel
  // drew « Ratio plancher : 1,0 » (the catalogue's default) under « le ratio à partir duquel un torrent peut
  // être retiré sans dette ».
  const economy = `tracker.providers.${on.name}.economy`;
  const settings = (timeOnly: boolean) => [
    { file: "tracker", key: `${economy}.min_ratio`, type: "number", raw: 1, precision: 1 },
    { file: "tracker", key: `${economy}.min_seed_time`, type: "duration", raw: 259200 },
    { file: "tracker", key: `${economy}.seed_time_only`, type: "boolean", raw: timeOnly },
  ] as Setting[];
  // THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
  const TIME_ONLY = "seule la durée de partage libère un torrent"; // french-ok: the time-only note, as rendered
  const FLOOR = "dès que son ratio dépasse le plancher d'une marge"; // french-ok: the floor's note

  it("draws no ratio floor: no ratio frees a torrent there", async () => {
    await i18next.changeLanguage("fr");
    expect(seedTimeOnly(on.name, settings(true))).toBe(true);
    expect(policyActions(on.name, settings(true)).map((row) => row.target)).toEqual([
      { setting: `tracker:${economy}.min_seed_time` },
    ]);
    expect(policyNote([], 1, true)).toContain(TIME_ONLY);
    expect(policyNote([], 1, true)).not.toContain(FLOOR);
  });

  it("keeps the ratio floor and its note on a tracker a ratio frees too", async () => {
    await i18next.changeLanguage("fr");
    expect(seedTimeOnly(on.name, settings(false))).toBe(false);
    expect(policyActions(on.name, settings(false)).map((row) => row.target)).toEqual([
      { setting: `tracker:${economy}.min_ratio` },
      { setting: `tracker:${economy}.min_seed_time` },
    ]);
    expect(policyNote([], 2, false)).toContain(FLOOR);
  });
});
