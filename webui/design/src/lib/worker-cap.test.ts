// Two vitest workers at most outside CI: the machine that runs the suite by hand also serves production.
import { describe, expect, it } from "vitest";
import { capWorkers, workerCap } from "../../worker-cap.mjs";

describe("capWorkers", () => {
  it("lowers what a flag or a default asks beyond two, and keeps less", () => {
    expect(capWorkers(8, {})).toBe(2);
    expect(capWorkers(undefined, {})).toBe(2);
    expect(capWorkers(1, {})).toBe(1);
  });

  it("is not lifted by a CI variable typed by hand", () => {
    expect(capWorkers(8, { CI: "1" })).toBe(2);
  });

  it("leaves the CI runner its own count", () => {
    expect(capWorkers(8, { GITHUB_ACTIONS: "true" })).toBe(8);
  });

  it("caps both the run and the project as vitest resolved them", () => {
    const vitest = { config: { maxWorkers: 8 } };
    const project = { config: { maxWorkers: 7 } };

    workerCap({}).configureVitest({ vitest, project });

    expect([vitest.config.maxWorkers, project.config.maxWorkers]).toEqual([2, 2]);
  });
});
