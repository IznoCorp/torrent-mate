// A passage opened from a panel is drawn alone: the panel leaves with the navigation, its entry kept for Retour.
//
// WHAT MAKES THIS NON-VACUOUS. The verb navigated and left the panel open: « Voir le passage » drew the run's page
// under the command's panel (read in a browser on 2026-12-26). The close is asserted INSIDE the navigation's commit.
import { expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ verbs: new Map<string, (value: string) => void>(), did: [] as unknown[] }));
vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, act: never) => void seen.verbs.set(name, act) }));
vi.mock("../../lib/shell-doors", () => ({ panel: { close: (pop?: boolean) => void seen.did.push(["close", pop]) } }));
vi.mock("../../lib/navigate", () => ({
  go: (target: { params: { runUid: string } }, during?: () => void) => {
    seen.did.push("commit");
    during?.();
    seen.did.push(target.params.runUid);
  },
}));
await import("./run-verbs");

it("closes the panel inside the commit, without popping its entry", () => {
  seen.verbs.get("run")!("run-42");
  expect(seen.did).toEqual(["commit", ["close", true], "run-42"]);
});
