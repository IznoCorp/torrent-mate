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

const { policyActions, reachabilityLines } = await import("./panel-tracker");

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
