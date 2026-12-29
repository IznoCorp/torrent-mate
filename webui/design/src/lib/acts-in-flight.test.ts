// An act is in flight from its tap to its answer, and a tap while it is out asks nothing.
//
// WHAT MAKES THIS NON-VACUOUS. The act is held open by the test: the flight is read WHILE it is out, the second
// tap's run is counted, and a failure is seen to give the control back.
import { beforeEach, describe, expect, it } from "vitest";
import { IN_FLIGHT, flightOf, fly, forgetFlights, watchFlights } from "./acts-in-flight";

beforeEach(forgetFlights);

describe("an act in flight", () => {
  it("is read while it is out, refuses a second tap, and lands with its answer", async () => {
    let land: (answer: string) => void = () => undefined;
    let runs = 0;
    const told: (string | undefined)[] = [];
    const stop = watchFlights(() => told.push(flightOf("lever")));
    const run = () => {
      runs += 1;
      return new Promise<string>((resolve) => { land = resolve; });
    };

    const first = fly("lever", "pause", run);
    expect(flightOf("lever")).toBe("pause");
    expect(await fly("lever", "resume", run)).toBe(IN_FLIGHT);
    expect(runs).toBe(1);

    land("done");
    expect(await first).toBe("done");
    expect(flightOf("lever")).toBeUndefined();
    expect(told).toEqual(["pause", undefined]);
    stop();
  });

  it("leaves the flight when it fails, so its control is given back", async () => {
    await expect(fly("lever", "pause", async () => { throw new Error("refused"); })).rejects.toThrow("refused");
    expect(flightOf("lever")).toBeUndefined();
  });

  it("asks nothing for the second tap of a gesture whose answer came between the two, and lets another act go", async () => {
    let runs = 0;
    const run = async () => { runs += 1; };
    await fly("lever", "pause", run);
    expect(await fly("lever", "pause", run)).toBe(IN_FLIGHT);
    expect(runs).toBe(1);
    await fly("lever", "resume", run);
    expect(runs).toBe(2);
  });
});
