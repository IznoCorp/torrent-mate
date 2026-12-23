// The reassign chooser's buttons carry the follow's key beside the verb (served-state P1, M11).
//
// WHAT MAKES THIS NON-VACUOUS. The chooser is produced by its own producer from the subject the follow
// panel's « Réaffecter… » opens it on (`follow|<title>|<key>`), over a roster of three accounts and one
// requester: every button offered must carry exactly that key, and a subject naming no key carries an
// empty one, which the verb refuses to send. A button built without the key fails the first case.
import { describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { FOLLOW_KEY } from "../../lib/act-ids";
import "./reassign";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("./act-rights", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./act-rights")>()),
  heldAcquisition: () => ({ requesters: [{ id: "a", name: "Alpha" }] }),
}));

/** An account of the roster, every right held so each is eligible. */
function account(id: string, name: string) {
  return { id, name, role: { id: "admin", name: "Admin", kind: "admin", rights: [] } };
}

/** What the chooser reads: the roster, three accounts. */
const cache = {
  held: () => ({ accounts: [account("a", "Alpha"), account("b", "Bravo"), account("c", "Charlie")], roles: [] }),
} as unknown as PanelCache;

/** The targets of the chooser's buttons, opened on this subject. */
function buttons(subject: string): Record<string, string>[] {
  const descriptor = producerFor("reassign")?.(subject, cache) as unknown as {
    blocs: { type: string; actions?: { target: Record<string, string> }[] }[];
  };
  return descriptor.blocs.flatMap((bloc) => bloc.actions ?? []).map((action) => action.target);
}

describe("the reassign chooser", () => {
  it("carries the follow's key on every button it offers", () => {
    const targets = buttons("follow|Kyma|tmdb:1");
    expect(targets.length).toBeGreaterThan(0);
    for (const target of targets) expect(target[FOLLOW_KEY]).toBe("tmdb:1");
  });

  it("carries an empty key where its subject names none", () => {
    const targets = buttons("follow|Kyma");
    expect(targets.length).toBeGreaterThan(0);
    for (const target of targets) expect(target[FOLLOW_KEY]).toBe("");
  });
});
