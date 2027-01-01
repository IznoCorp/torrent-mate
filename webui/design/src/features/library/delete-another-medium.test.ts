// A deletion stops the follow of the medium deleted, never that of another medium of its title.
//
// WHAT MAKES THIS NON-VACUOUS. Every follow below bears the deleted row's title and is another medium: another year,
// another kind, a remake numbered apart, or one of two the row cannot be told from. A reading by the title stops it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const removed: string[][] = [];
const removedRefs: string[][] = [];
// THE ROWS EACH IDENTITY NAMES, as the membership read by ref would answer: two
// for the seed's duplicate, none for an identity the library no longer holds.
const ROWS: Record<string, number> = { "tvdb:78804": 2, "tvdb:gone": 0 };
const stopped: string[] = [];
let followed: string[] = [];
let sharing: Record<string, { others: string; mine: boolean }> = {};
/** Whether they were read, and how many times the dialog had them read. */
let followsRead = true;
let asked = 0;
// Those of them that are films filed since they were asked.
let brought: string[] = [];
// Whether the scheduler says a search is scheduled; undefined while its answer is unread.
let scheduled: boolean | undefined;
// WHAT THE LAYER KEEPS, by `provider:providerId`, and why — every other medium goes.
let kept: Record<string, { reason: string; owedUntil: number | null; tracker?: string | null }> = {};
// Whether the network holds the request back rather than sending it.
let held = false;
const HELD = Symbol("held");

vi.mock("../../lib/query-client", () => ({
  HELD,
  quietWhenCancelled: () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    // THE FILES READ is not under test here (`delete-dialog-figures.test.ts` is): it answers nothing.
    fetchQuery: async () => undefined,
    getQueryData: (key: string[]) =>
      key[0] === "ref" ? { rows: ROWS[key[1]] ?? 1, inLibrary: (ROWS[key[1]] ?? 1) > 0 } : undefined,
  },
}));
vi.mock("../../lib/membership", async (original) => ({
  ...await original<typeof import("../../lib/membership")>(),
  membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", `${ref.provider}:${ref.providerId}`] }),
}));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  // The media the layer was asked to delete, each by the identity its row carried.
  // Each answered as the layer would: deleted, or kept with its reason.
  deleteLibraryItems: async (doomed: { title: string; ref: MediaRef }[]) => {
    removed.push(doomed.map((one) => one.title));
    removedRefs.push(doomed.map((one) => `${one.ref.provider}:${one.ref.providerId}`));
    if (held) return HELD;
    return doomed.map((one) => {
      const why = kept[`${one.ref.provider}:${one.ref.providerId}`];
      return why
        ? { ref: one.ref, outcome: "kept", reason: why.reason, owedUntil: why.owedUntil, tracker: why.tracker ?? null, foldersOfAnotherMedium: [] }
        : { ref: one.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersOfAnotherMedium: [] };
    });
  },
}));
type Followed = { title: string; kind: string; year: number; ids: Record<string, number> };
let follows: Followed[] = [];
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: () => undefined },
  followedMedia: () => follows,
  readFollows: async () => undefined,
  stopFollow: (key: string) => stopped.push(key),
  othersFollowing: () => null,
  searchScheduled: undefined,
}));

const { openDeleteDialog } = await import("./delete-dialog");

/** The film of 2026 the library holds, numbered by TVDB alone. */
const ROW = { title: "Invented Twin (2026)", kind: "movie" as const, ref: { provider: "tvdb", providerId: "7" } as MediaRef };

/** A follow bearing its title. */
const follow = (year: number, ids: Record<string, number>, kind = "movie"): Followed =>
  ({ title: "Invented Twin", kind, year, ids });

describe("deleting a medium whose title another medium bears", () => {
  beforeEach(() => { stopped.length = 0; opened.length = 0; removed.length = 0; });

  it.each<[string, Followed[]]>([
    ["of another year, at another provider", [follow(2019, { tmdb: 1 })]],
    ["of another kind", [follow(2026, { tmdb: 1 }, "show")]],
    ["a remake, numbered apart by the provider both name", [follow(2026, { tvdb: 8 })]],
    ["one of two the row cannot be told from", [follow(2026, { tmdb: 1 }), follow(2026, { tmdb: 2 })]],
  ])("stops no follow %s, and says nothing of one", async (_case, followed) => {
    follows = followed;
    await openDeleteDialog([ROW]);
    for (const action of opened[0].actions.filter((one) => one.run)) await action.run?.();
    expect(stopped).toEqual([]);
    expect(JSON.stringify(opened[0].body)).not.toContain(i18next.t("verbs.library.delete.followedText"));
  });

  it("stops the one numbered as the row is, beside its namesake", async () => {
    follows = [follow(2019, { tmdb: 1 }), follow(2026, { tvdb: 7 })];
    await openDeleteDialog([ROW]);
    await opened[0].actions.find((one) => one.run)?.run?.();
    expect(stopped).toEqual(["tvdb:7"]);
  });
});
