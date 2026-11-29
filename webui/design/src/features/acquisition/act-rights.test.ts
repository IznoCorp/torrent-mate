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
  it("is offered to an account that reads « À traiter », whether or not it may ask", () => {
    expect(offeredActs(MARK_SEEN, {}, holding(["library.read", "acquisition.todo.view"]))).toHaveLength(1);
  });

  it("is offered to a signed-in account holding no acquisition right at all", () => {
    expect(offeredActs(MARK_SEEN, {}, holding(["library.read"]))).toHaveLength(1);
  });
});
