// The follow panel's own pause and its « Réaffecter… » carry the follow's key, and are not offered without one
// (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. The producer is run as the panel opens, over facts naming a key and over the
// same facts naming none: « Pause » of one's own must carry exactly that key in its target, the reassign
// chooser must be opened on it, and neither act exists where the follow names no provider.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import "./panel-follow";

const facts = vi.hoisted(() => ({ value: null as unknown }));
// THE ACCOUNT'S RIGHTS: every right unless a test narrows them.
const held = vi.hoisted(() => ({ rights: null as string[] | null }));

vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => facts.value,
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({
    known: true, id: "a", forbidden: [],
    holds: (right: string) => held.rights === null || held.rights.includes(right),
    holdsAny: (rights: readonly string[]) => held.rights === null || rights.some((right) => held.rights!.includes(right)),
  }),
}));

/** The facts of a followed series, with the key its card serves (or none). */
function followed(followKey: string | null): FollowFacts {
  return {
    follow: { title: "Kyma", kind: "movie", status: "pending", year: 2026,
      // SOMEONE ELSE ASKED FOR IT TOO: the pause of one's own is another act than the generic one.
      requesters: [{ id: "a", name: "Ada" }, { id: "b", name: "Bea" }], ids: { tmdb: 1 }, poster: null } as never,
    seasons: [], seasonsPending: false, catalogue: null, isFilm: true, incomplete: false, isFollowed: true, inLibrary: false,
    stage: null, toTake: false, toResolve: false, plexMatch: false, tunnelError: false, failures: [], closure: null,
    setAside: false, hasSheet: true, journeyId: null, closureJourneyId: null, followKey, takeAcquisitionId: null,
  } as unknown as FollowFacts;
}

/** Every target the sheet's acts carry. */
function targets(): Record<string, string>[] {
  const descriptor = producerFor("media")?.("follow:kyma", { held: () => undefined } as unknown as PanelCache) as unknown as {
    blocks?: { actions?: { target?: Record<string, string> }[] }[];
  };
  const found: Record<string, string>[] = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const target = (node as { target?: Record<string, string> }).target;
      if (target !== undefined) found.push(target);
      Object.values(node).forEach(walk);
    }
  };
  walk(descriptor);
  return found;
}

describe("the follow panel's pause of one's own and its reassignment", () => {
  beforeEach(() => {
    facts.value = null;
    held.rights = null;
  });

  it("carry the follow's key", () => {
    facts.value = followed("tmdb:1");
    const all = targets();
    expect(all.find((target) => "pause-own" in target)?.["follow-key"]).toBe("tmdb:1");
    expect(all.find((target) => target.panel?.startsWith("reassign:"))?.panel).toBe("reassign:follow:movie:tmdb:1");
  });

  it("are not offered for a follow that names no provider", () => {
    facts.value = followed(null);
    const all = targets();
    expect(all.find((target) => "pause-own" in target)).toBeUndefined();
    expect(all.find((target) => target.panel?.startsWith("reassign:"))).toBeUndefined();
  });
});

describe("a paused follow's own pause beside the generic one (row 836, L4)", () => {
  /** The facts of a follow paused by the generic pause, its requesters as given. */
  function paused(requesters: { id: string; name: string }[]): FollowFacts {
    const base = followed("tmdb:1");
    return { ...base, follow: { ...(base.follow as object), status: "disabled", ownPaused: true, paused: true, requesters } } as unknown as FollowFacts;
  }

  it("is not offered on a follow the account alone asked for: the generic « Reprendre » is that pause", () => {
    facts.value = paused([{ id: "a", name: "A" }]);
    const all = targets();
    expect(all.find((target) => "pause" in target)).toBeDefined();
    expect(all.find((target) => "pause-own" in target)).toBeUndefined();
  });

  it("stays offered on a follow another account asked for too", () => {
    facts.value = paused([{ id: "a", name: "A" }, { id: "b", name: "B" }]);
    expect(targets().find((target) => "pause-own" in target)).toBeDefined();
  });
});

describe("« Compléter » on the panel of a followed incomplete series (row 836, L1)", () => {
  beforeEach(() => {
    facts.value = null;
    held.rights = null;
  });

  /** A followed incomplete series, asked for by the given requesters. */
  function incomplete(requesters: { id: string; name: string }[]): FollowFacts {
    const base = followed("tvdb:1");
    return { ...base, isFilm: false, incomplete: true, follow: { ...(base.follow as object), kind: "show", requesters } } as unknown as FollowFacts;
  }

  it("searches by the follow's key for the account that asked for it and pilots its own", () => {
    held.rights = ["acquisition.request", "acquisition.pilot.own"];
    facts.value = incomplete([{ id: "a", name: "A" }]);
    expect(targets().find((target) => "complete" in target)?.["follow-key"]).toBe("tvdb:1");
  });

  it("carries no key for a reader of another member's follow without pilot.any", () => {
    held.rights = ["acquisition.request", "acquisition.pilot.own"];
    facts.value = incomplete([{ id: "b", name: "B" }]);
    const complete = targets().find((target) => "complete" in target);
    expect(complete).toBeDefined();
    expect(complete?.["follow-key"]).toBeUndefined();
    expect(complete?.["complete-search"]).toBe("not-offered");
  });
});
