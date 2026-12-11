// The simulated fault falls on a row chosen by its ID, and keeps that row's own facts.
//
// WHAT MAKES THIS NON-VACUOUS. It runs on the COMMITTED seed — the artefact the
// page reads — rather than on a list this file invents, and it asserts the corpus
// before it asserts anything about it: a list of no schedulers, or an id matching
// no row, would make every claim below true of nothing. The reorder is the
// measurement: a fault keyed by POSITION moves onto another job and wears its
// cadence, so the same job must go late whatever order the list arrives in.
import { describe, expect, it } from "vitest";
import SCHEDULERS from "../../mocks/seeds/schedulers.json";
import SERVICES from "../../mocks/seeds/services.json";
import type { Schemas } from "../../lib/contract-schemas";
import { factTone } from "./state-words";
import { FAULTY_SERVICE, LATE_JOB, schedulersDown, servicesDown, withOneRowDown } from "./fault";

const healthy = SCHEDULERS as Schemas["SchedulerFact"][];
const reversed = [...healthy].reverse();

describe("the corpus these claims are made about", () => {
  it("holds more than one scheduler, so an ordering exists to get wrong", () => {
    expect(healthy.length).toBeGreaterThan(1);
  });

  it("holds exactly one row carrying the late job's id, and one the faulty service's", () => {
    expect(healthy.filter((row) => row.id === LATE_JOB)).toHaveLength(1);
    expect(SERVICES.filter((row) => row.id === FAULTY_SERVICE)).toHaveLength(1);
  });

  it("puts that row FIRST, which is what a positional key would also find", () => {
    expect(healthy[0].id).toBe(LATE_JOB);
  });
});

describe("the fault falls on the named row, in any order", () => {
  for (const [order, list] of [["as answered", healthy], ["reversed", reversed]] as const) {
    it(`draws exactly one row late, with its own cadence — ${order}`, () => {
      const late = schedulersDown(list).filter((row) => factTone(row) === "alert");
      expect(late).toHaveLength(1);
      expect(late[0].id).toBe(LATE_JOB);
      expect(late[0].state).toBe("late");
      expect(late[0].cron).toBe(list.find((row) => row.id === LATE_JOB)!.cron);
    });

    it(`leaves every other row exactly as it arrived — ${order}`, () => {
      const drawn = schedulersDown(list);
      expect(drawn.filter((row) => row.id !== LATE_JOB)).toEqual(list.filter((row) => row.id !== LATE_JOB));
      expect(drawn.map((row) => row.id)).toEqual(list.map((row) => row.id));
    });
  }

  it("stops the engine, and no other service", () => {
    const drawn = servicesDown(SERVICES as Schemas["ServiceFact"][]);
    expect(drawn.filter((row) => factTone(row) === "alert").map((row) => row.id)).toEqual([FAULTY_SERVICE]);
  });
});

describe("an id matching no row alters nothing", () => {
  it("returns the healthy list rather than drawing a plausible lie", () => {
    expect(withOneRowDown(healthy, "no-such-job", () => ({ state: "late" as const }))).toEqual(healthy);
  });
});
