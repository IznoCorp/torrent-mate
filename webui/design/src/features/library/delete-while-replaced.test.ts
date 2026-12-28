// A medium deleted while its new copy is on its way: said before the act, and that copy set aside on request.
//
// WHAT MAKES THIS NON-VACUOUS. The dialog is opened over a served queue and its confirming action is run: on dev
// (2026-12-28) a film deleted while its replacement waited for its disk came back, and nothing had said it would.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogBlock, DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
const toasts: string[] = [];
const sent: string[] = [];
let queue: unknown;
let refusal: unknown = null;
let discarded: unknown = {};
let plexFollows = false;
let mayAct = true;

const YANNICK = { title: "Yannick", ref: { provider: "tmdb", providerId: "1070514" } as MediaRef, kind: "movie" as const };

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  isRequestFailure: () => true,
  read: async () => undefined,
  send: async (method: string, address: string) => {
    sent.push(`${method} ${address}`);
    if (refusal !== null) throw refusal;
    return discarded;
  },
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    invalidateQueries: async () => undefined,
    fetchQuery: async ({ queryKey }: { queryKey: string[] }) => {
      if (queryKey[0] === "/api/v1/media") return { videos: [{ name: "film.mkv", sizeBytes: 4_000 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 };
      if (queryKey[0] === "/api/v1/acquisition/to-handle" && queue !== undefined) return queue;
      if (queryKey[0] === "/api/v1/library/deletion-preview")
        return { media: [{ ref: YANNICK.ref, verdict: "deletes", reason: null, owedUntil: null, tracker: null, folders: ["films/Yannick"], foldersGone: 0, foldersOfAnotherMedium: [] }] };
      throw new Error("the read failed");
    },
    getQueryData: () => ({ rows: 1, inLibrary: true }),
  },
}));
vi.mock("../../lib/membership", () => ({ membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", ref.providerId] }) }));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined, read: () => ({ state: {} }) } }));
vi.mock("../../lib/account", () => ({ heldRights: () => ({ holds: () => mayAct }) }));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  deleteLibraryItems: async (doomed: { ref: MediaRef }[]) => {
    sent.push("delete");
    return doomed.map((one) => ({ ref: one.ref, outcome: "deleted", reason: null, foldersDeleted: 1, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [], plexFollows, act: null }));
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined, icons: {},
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => toasts.push(message.replace(/\u00a0/g, " ")) },
  followedTitles: () => [], stopFollow: () => undefined, searchScheduled: () => undefined,
}));
vi.mock("../../lib/navigate", () => ({ currentPathname: () => "/library", currentSearch: () => "", go: () => undefined }));

const { openDeleteDialog } = await import("./delete-dialog");

/** A queue holding one card of the film. */
const holding = (over: Record<string, unknown> = {}, filing: string | null = "waiting") => ({
  arrivals: [], blocked: [], takeable: [],
  inFlight: [{
    title: "Yannick", kind: "movie", ids: { tmdb: 1070514 }, mediaId: "medium-7", journeyId: "journey-7",
    ladder: [{ rung: "shelved", state: "now", ...(filing === null ? {} : { filing: { state: filing } }) }], ...over,
  }],
});

type Check = Extract<DialogBlock, { type: "check" }>;
const warning = () => opened[0].body.find((block) => block.type === "warning") as { strong: string; text: string } | undefined;
const choice = () => opened[0].body.find((block): block is Check => block.type === "check");
/** Confirms the deletion, the new copy set aside too when asked. */
async function confirm(aside: boolean): Promise<void> {
  if (aside) choice()!.toggle(true);
  await opened[0].actions[0].run!();
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  for (const held of [opened, toasts, sent]) held.length = 0;
  [queue, refusal, discarded, plexFollows, mayAct] = [holding(), null, {}, false, true];
});

describe("deleting a medium whose new copy is on its way", () => {
  it("says it will be back, and deletes the library's copy alone unless told otherwise", async () => {
    await openDeleteDialog([YANNICK]);

    expect(warning()?.strong).toContain("est en route");
    expect(choice()?.checked).toBe(false);
    await confirm(false);
    expect(sent).toEqual(["delete"]);
  });

  it("sets the new copy aside before it deletes, and says both", async () => {
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(sent).toEqual(["POST /api/v1/staging/media/medium-7/discard", "delete"]);
    expect(toasts.at(-1)).toContain("La nouvelle version est en quarantaine.");
  });

  it("says it waits its turn when the filing holds it", async () => {
    discarded = { act: "act-9" };
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(toasts.at(-1)).toContain("la demande est en file"); // french-ok: the words of the catalogue
  });

  it("deletes nothing when the new copy cannot be set aside", async () => {
    refusal = { status: 409, code: "nothing.known" };
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(sent).not.toContain("delete");
    expect(toasts.at(-1)).toContain("rien n'a été supprimé de la médiathèque"); // french-ok: the words of the catalogue
  });

  it("offers nothing on a copy that has begun, nor to an account that may not act: it says it", async () => {
    queue = holding({}, "copying");
    await openDeleteDialog([YANNICK]);
    expect(warning()?.text).toContain("ira à son terme"); // french-ok: the words of the catalogue
    expect(choice()).toBeUndefined();

    opened.length = 0;
    [queue, mayAct] = [holding(), false];
    await openDeleteDialog([YANNICK]);
    expect(warning()).toBeDefined();
    expect(choice()).toBeUndefined();
  });

  it.each([
    ["another film", { ids: { tmdb: 12 } }],
    ["the show of the same number", { kind: "show" }],
    ["a journey that ended", { closure: { reason: "files_absent" } }],
    ["a request nothing was taken for", { mediaId: null, ladder: [{ rung: "searched", state: "now" }] }],
  ])("says nothing of %s", async (_what, over) => {
    queue = holding(over);
    await openDeleteDialog([YANNICK]);
    expect(warning()).toBeUndefined();
  });

  it("opens all the same when the queue cannot be read", async () => {
    queue = undefined;
    await openDeleteDialog([YANNICK]);
    expect(opened).toHaveLength(1);
    expect(warning()).toBeUndefined();
  });
});

describe("the deletion's end while Plex is told apart", () => {
  it("says the film deleted, and that Plex follows; nothing of Plex when it was told", async () => {
    queue = undefined;
    plexFollows = true;
    await openDeleteDialog([YANNICK]);
    await confirm(false);
    expect(toasts.at(-1)).toMatch(/supprimé.*Plex se met à jour à part/);

    plexFollows = false;
    opened.length = 0;
    await openDeleteDialog([YANNICK]);
    await confirm(false);
    expect(toasts.at(-1)).not.toContain("Plex");
  });
});
