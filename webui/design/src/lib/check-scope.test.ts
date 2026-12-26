// What a tap on « Vérifier maintenant » does, by the rights the server reads for it.
import { describe, expect, it } from "vitest";
import { checkScope } from "./check-scope";
import { NO_RIGHTS, type Right, type Rights } from "./rights";

/** An account holding some rights. */
const holding = (...held: Right[]): Rights => ({
  known: true, id: "a", forbidden: [], holds: (right) => held.includes(right), holdsAny: (rights) => rights.some((one) => held.includes(one)),
});

describe("the scope of a check", () => {
  it.each([
    ["any", holding("pipeline.control", "acquisition.pilot.any", "acquisition.pilot.own")],
    ["own", holding("pipeline.control", "acquisition.pilot.own")],
    ["detects", holding("pipeline.control")],
    ["refused", holding("acquisition.pilot.any")],
    [null, NO_RIGHTS],
  ])("is %s", (scope, rights) => {
    expect(checkScope(rights)).toBe(scope);
  });
});
