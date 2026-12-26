// A deadline says its hour within two days OF THE PAGE'S CLOCK, never of the wall clock: under the mock
// layer the page's today is frozen, and a card read against the real date would draw its hour or not
// according to the day the harness runs — a capture moving with no code change.
//
// WHAT MAKES THIS NON-VACUOUS. The clock is frozen on a day long gone, and both deadlines are dated from
// it: against the real date each is far in the past, so a reading off the wall clock says the hour of
// both and fails the first test.
import { describe, expect, it } from "vitest";
import "../../i18n";
import "../../lib/unit-words";
import { dayOf, epochOfDay, freezeClock, stampOf } from "../../lib/clock";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import type { Download } from "./queries";
import { deadlineOf } from "./torrent-card";

freezeClock("2001-02-03");

// AN INVENTED ENTRY: no real title, tracker nor figure.
const [seeded] = DOWNLOADS as unknown as Download[];
const invented: Download = {
  ...seeded, name: "Harbor.Lights.S01E03.1080p.WEB", title: "Harbor Lights", tracker: "rivertrack",
  ids: null, poster: null, crossSeed: null, rulesTracker: null, deadlineState: "dated", deadline: null,
};

describe("a dated deadline, read at the page's clock", () => {
  it("says the day alone when it is further than two days from the frozen day", () => {
    const deadline = epochOfDay("2001-03-01");

    expect(deadlineOf({ ...invented, deadline })?.date).toBe(dayOf(deadline));
  });

  it("says its hour within two days of the frozen day", () => {
    const deadline = epochOfDay("2001-02-04");

    expect(deadlineOf({ ...invented, deadline })?.date).toBe(stampOf(deadline));
  });
});
