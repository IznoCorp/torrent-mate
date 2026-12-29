// « Supprimer » is said taken from the tap to the server's answer, and cannot be fired twice.
//
// WHAT MAKES THIS NON-VACUOUS. The operator's words (preprod, 2026-12-26): « ça prend du temps pendant lequel on
// voit encore le bouton […] comme si c'était rien passé ». The layer's deletion is a promise the test holds open:
// while it is out the toast is read (nothing was said before the answer), a second confirmation is run (it sent a
// second deletion), and a second tap on « Supprimer » is made (it opened a second confirmation). The reads the
// confirmation waits for are held open the same way.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

type Said = { message: string; standing?: boolean };

const world = vi.hoisted(() => ({
  opened: [] as unknown[],
  said: [] as { message: string; standing?: boolean }[],
  asked: 0,
  answer: null as null | ((value: unknown) => void),
  measured: [] as ((value: unknown) => void)[],
  holdReads: false,
}));

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  read: async () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    invalidateQueries: async () => undefined,
    // THE FILES READ, held open when the test says so: what the confirmation waits for.
    fetchQuery: () => (world.holdReads ? new Promise((resolve) => void world.measured.push(resolve)) : Promise.resolve(undefined)),
    getQueryData: () => ({ rows: 1, inLibrary: true }),
  },
}));
vi.mock("../../lib/membership", () => ({
  membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", `${ref.provider}:${ref.providerId}`] }),
}));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  // THE LAYER'S DELETION, held open until the test answers it.
  deleteLibraryItems: (doomed: { ref: MediaRef }[]) => {
    world.asked += 1;
    return new Promise((resolve) => {
      world.answer = (more) => resolve(doomed.map((one) => ({ ref: one.ref, outcome: "deleted", foldersDeleted: 1, foldersOfAnotherMedium: [], ...(more as object) })));
    });
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: unknown) => world.opened.push(descriptor) },
  toast: {
    show: (said: Said) => void world.said.push(said),
    hide: () => undefined,
    read: () => ({ message: world.said.at(-1) ?? null, shown: true, edge: "bottom" }),
  },
  broughtTitles: undefined,
  followedTitles: () => [], readFollowedTitles: undefined,
  stopFollow: () => undefined,
  searchScheduled: () => undefined,
}));
vi.mock("../../lib/navigate", () => ({ currentPathname: () => "/media", currentSearch: () => "", go: () => undefined }));

const { openDeleteDialog } = await import("./delete-dialog");

const FILM = { title: "Invented Film (2031)", ref: { provider: "tmdb", providerId: "9101" } as MediaRef };

/** Lets the promises already resolved run. */
async function settle(): Promise<void> {
  await new Promise((done) => setTimeout(done, 0));
}

/** The confirming action of the dialog opened last. */
function confirm(): () => void {
  const descriptor = world.opened.at(-1) as DialogDescriptor;
  return descriptor.actions.find((action) => action.run)!.run!;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  world.opened.length = 0;
  world.said.length = 0;
  world.asked = 0;
  world.answer = null;
  world.measured.length = 0;
  world.holdReads = false;
});

describe("« Supprimer », from the tap to the answer", () => {
  it("says the deletion in progress, standing, until the server answers — then says it done", async () => {
    await openDeleteDialog([FILM]);
    world.said.length = 0;

    confirm()();
    await settle();

    expect(world.said).toEqual([
      { message: i18next.t("verbs.library.deleteGoing", { title: FILM.title }), standing: true },
    ]);

    world.answer?.(undefined);
    await settle();

    expect(world.said.at(-1)).toEqual({ message: i18next.t("verbs.library.delete.done", { title: FILM.title }) });
  });

  it("says that the deletion waits its turn when a run holds the medium, never that it is done", async () => {
    await openDeleteDialog([FILM]);
    confirm()();
    await settle();
    world.answer?.({ outcome: "queued", act: "act-1", foldersDeleted: 0 });
    await settle();
    expect(world.said.at(-1)?.message).toBe(
      i18next.t("acts.taken", { what: i18next.t("acts.what.delete_library"), title: FILM.title }));
  });

  it("keeps the control it was asked from busy until the answer, then gives it back", async () => {
    const worn = new Map<string, string>();
    const control = {
      disabled: false,
      setAttribute: (name: string, value: string) => void worn.set(name, value),
      removeAttribute: (name: string) => void worn.delete(name),
    };
    await openDeleteDialog([FILM], control as unknown as Element);
    expect(worn.size).toBe(0);

    confirm()();
    await settle();
    expect(worn.get("aria-busy")).toBe("true");
    expect(control.disabled).toBe(true);

    world.answer?.(undefined);
    await settle();
    expect(worn.size).toBe(0);
    expect(control.disabled).toBe(false);
  });

  it("sends one deletion for two confirmations", async () => {
    await openDeleteDialog([FILM]);
    const run = confirm();

    run();
    run();
    await settle();

    expect(world.asked).toBe(1);
    world.answer?.(undefined);
    await settle();
  });

  it("opens no second confirmation while a deletion is in progress", async () => {
    await openDeleteDialog([FILM]);
    confirm()();
    await settle();

    await openDeleteDialog([FILM]);

    expect(world.opened).toHaveLength(1);
    world.answer?.(undefined);
    await settle();
  });

  it("says the tap taken while what would go is read, and opens one confirmation for two taps", async () => {
    world.holdReads = true;

    const first = openDeleteDialog([FILM]);
    const second = openDeleteDialog([FILM]);
    await settle();

    expect(world.said).toEqual([{ message: i18next.t("verbs.library.deleteReading"), standing: true }]);
    expect(world.opened).toHaveLength(0);

    for (const answer of world.measured) answer(undefined);
    await Promise.all([first, second]);

    expect(world.opened).toHaveLength(1);
  });
});
