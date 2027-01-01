// What only the holder of the advanced information reads: how a medium was identified, and what a tracker counted.
//
// Everybody read « Identification » and « Coût ratio », which the household does not need (operator, 2027-01-01).
import { expect, it } from "vitest";
import ACCOUNTS from "../../mocks/seeds/accounts.json";

import journey from "../acquisition/panel-journey.ts?raw";
import sheet from "./media-screen.tsx?raw";

it("is asked of the right at both places, and no role but the Admin's holds it", () => {
  expect(sheet).toMatch(/holds\("library\.details"\) \? <DecisionBlock/);
  expect(journey).toMatch(/releaseCost === undefined \|\| !heldRights\(\)\.holds\("library\.details"\)/);
  expect(ACCOUNTS.roles.filter((role) => (role.rights as string[]).includes("library.details")).map((role) => role.id)).toEqual(
    ACCOUNTS.roles.filter((role) => (role.rights as string[]).includes("playback.view")).map((role) => role.id),
  );
});
