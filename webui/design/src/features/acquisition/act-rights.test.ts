// « Marquer comme vu » is the account's own seen mark on a closed tunnel: a
// session write, as the server serves `dismissClosure` (`SignedIn(write=True)`,
// K4b-G11, ruled 2026-11-29 — the maquette's gate aligned to it). No right of
// the catalogue gates it: whoever meets the closure may mark it seen, and the
// read-only instance's server refuses the write.
import { describe, expect, it } from "vitest";
import { rightsOf, type Right } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";
import { offeredActs } from "./act-rights";

/**
 * An account holding exactly the rights named.
 *
 * @param rights The role's rights.
 * @returns The account's rights.
 */
function holding(rights: Right[]) {
  const role = { id: "r", name: "r", kind: "ordinary", rights } as Schemas["Role"];
  return rightsOf({ id: "a", name: "a", email: "a@example.invalid", avatar: "", role, signInKind: "plex", language: "en", forbiddenWrites: [] });
}

const MARK_SEEN = [{ target: { "closure-seen": "Silo|S03E07" } }];

describe("« Marquer comme vu »", () => {
  const HERS = { requesters: [{ id: "b" }] };

  it("is offered to whoever asked for the medium, whatever right it holds", () => {
    expect(offeredActs(MARK_SEEN, { requesters: [{ id: "a" }] }, holding(["library.read"]))).toHaveLength(1);
  });

  it("is offered to who pilots every acquisition, on anybody's and on a direct add", () => {
    expect(offeredActs(MARK_SEEN, HERS, holding(["acquisition.pilot.any"]))).toHaveLength(1);
    expect(offeredActs(MARK_SEEN, {}, holding(["acquisition.pilot.any"]))).toHaveLength(1);
  });

  // ONE MARK FOR EVERYBODY (operator, 2026-12-30): a reader who settled it would settle it for who asked.
  it("is not offered to an account that only reads the others'", () => {
    expect(offeredActs(MARK_SEEN, HERS, holding(["acquisition.todo.view", "acquisition.see.others"]))).toEqual([]);
  });
});
