// A paired list of facts is two columns on a desktop alone: the phone's list is the one every other page draws.
import { describe, expect, it } from "vitest";
import { factList } from "../variants";

describe("a paired fact list", () => {
  it("adds nothing but what a desktop reads", () => {
    const plain = new Set(factList().split(" "));
    const added = factList({ paired: true }).split(" ").filter((one) => !plain.has(one));
    expect(added).toContain("desk:grid-cols-2");
    expect(added.filter((one) => !one.startsWith("desk:"))).toEqual([]);
  });
});
