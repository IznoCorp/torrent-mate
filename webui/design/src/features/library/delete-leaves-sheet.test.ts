// Row 533 (D14): after a deletion the sheet stayed open and re-read an address its
// medium no longer held — and drew the TV show sharing the film's TMDB number. Once the
// layer says `deleted` for the medium the open sheet shows, the screen leaves for the
// Médiathèque, replacing the entry (a Back must not land on what is gone).
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const left: unknown[] = [];
let pathname = "/media/tmdb/53565";
let search = "";
let kept = false;
// What the open sheet's query holds: the identities the medium is known under.
let sheetIds: Record<string, number> | undefined;
let sheetKind: string | undefined;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    // THE FILES READ is not under test here (`delete-dialog-figures.test.ts` is): it answers nothing.
    fetchQuery: async () => undefined,
    // The open sheet's own entry, by the kind slot of its key (`[addr, provider, id, kind|null]`).
    getQueryData: (key: unknown[]) =>
      key[0] === "/api/v1/media"
        ? (sheetIds === undefined ? undefined : { ids: sheetIds, kind: sheetKind })
        : key[0] === "ref" ? { rows: 1, inLibrary: true } : undefined,
  },
}));
vi.mock("../../lib/membership", () => ({ membershipByRefQuery: () => ({ queryKey: ["ref"] }) }));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("../../lib/navigate", () => ({
  currentPathname: () => pathname,
  currentSearch: () => search,
  go: (target: unknown) => left.push(target),
}));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  deleteLibraryItems: async (doomed: { title: string; ref: MediaRef }[]) =>
    doomed.map((one) => kept
      ? { ref: one.ref, outcome: "kept", reason: "ratio", owedUntil: null, foldersOfAnotherMedium: [] }
      : { ref: one.ref, outcome: "deleted", reason: null, owedUntil: null, foldersOfAnotherMedium: [] }),
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  broughtTitles: undefined,
  followedTitles: () => [], readFollowedTitles: undefined,
  stopFollow: () => undefined,
}));

const { openDeleteDialog } = await import("./delete-dialog");

/** Confirms the dialog the deletion opened. */
async function confirm(): Promise<void> {
  const action = opened.at(-1)?.actions.find((one) => one.run);
  await action?.run?.();
}

/** The medium a row was drawn with. */
function medium(provider: string, providerId: string, kind?: "movie" | "show") {
  return [{ title: "Willie", ref: { provider, providerId } as MediaRef, kind }];
}

describe("the open sheet of a deleted medium", () => {
  beforeEach(() => {
    opened.length = 0;
    said.length = 0;
    left.length = 0;
    pathname = "/media/tmdb/53565";
    kept = false;
    sheetIds = undefined;
    sheetKind = undefined;
    search = "";
  });

  it("leaves for the library, with the toast, replacing its entry", async () => {
    await openDeleteDialog(medium("tmdb", "53565"));
    await confirm();
    expect(said.length).toBeGreaterThan(0);
    expect(left).toEqual([{ to: "/media", replace: true }]);
  });

  it("is recognised by the identity the sheet holds, whichever provider deleted it", async () => {
    sheetIds = { tmdb: 53565, tvdb: 78804 };
    await openDeleteDialog(medium("tvdb", "78804"));
    await confirm();
    expect(left).toEqual([{ to: "/media", replace: true }]);
  });

  it("stays when the layer kept the medium", async () => {
    kept = true;
    await openDeleteDialog(medium("tmdb", "53565"));
    await confirm();
    expect(left).toEqual([]);
  });

  it("stays when what was deleted is another medium than the one it shows", async () => {
    await openDeleteDialog(medium("tmdb", "99"));
    await confirm();
    expect(left).toEqual([]);
  });

  it("goes nowhere when it was not deleted from a sheet", async () => {
    pathname = "/media";
    await openDeleteDialog(medium("tmdb", "53565"));
    await confirm();
    expect(left).toEqual([]);
  });

  it("stays when the film of its number is deleted and the show's sheet is the open one", async () => {
    pathname = "/media/tmdb/53565";
    search = "?kind=show";
    await openDeleteDialog(medium("tmdb", "53565", "movie"));
    await confirm();
    expect(left).toEqual([]);
  });

  it("leaves when the film of its number is deleted and the film's sheet is the open one", async () => {
    search = "?kind=movie";
    await openDeleteDialog(medium("tmdb", "53565", "movie"));
    await confirm();
    expect(left).toEqual([{ to: "/media", replace: true }]);
  });

  it("reads the open sheet's kind from its own entry when the address names none", async () => {
    sheetIds = { tmdb: 53565 };
    sheetKind = "show";
    await openDeleteDialog(medium("tmdb", "53565", "movie"));
    await confirm();
    expect(left).toEqual([]);
  });
});
