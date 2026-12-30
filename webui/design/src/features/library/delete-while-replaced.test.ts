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
const reread: string[] = [];
let queue: unknown;
/** What each write carried. */
const bodies: unknown[] = [];
/** What the new copy's folder holds, or null for a read that fails. */
let staged: unknown = null;
const STAGED = { label: "Yannick (2023)", case: "only_copy", videos: [{ name: "Yannick.2160p.mkv", sizeBytes: 9_000 }], holdsOthers: false, staying: null, journeys: ["journey-7"] };
let refusal: unknown = null;
let discarded: unknown = {};
let plexFollows = false;
let mayAct = true;
/** What the deletion answers, when it is not a medium gone. */
let ending: null | "held" | Record<string, unknown> | undefined;
/** The setting aside that is refused, counted from one. */
let refusalAt = 0;

const YANNICK = { title: "Yannick", ref: { provider: "tmdb", providerId: "1070514" } as MediaRef, kind: "movie" as const };

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  isRequestFailure: () => true,
  read: async (address: string) => {
    if (!address.endsWith("/copies") || staged === null) throw { status: 503, code: "library.unavailable" };
    return staged;
  },
  send: async (method: string, address: string, body: unknown) => {
    bodies.push(body);
    sent.push(`${method} ${address}`);
    if (refusal !== null) throw refusal;
    if (sent.length === refusalAt) throw { status: 409, code: "nothing.known" };
    return discarded;
  },
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    invalidateQueries: async ({ queryKey }: { queryKey?: string[] } = {}) => void reread.push(queryKey?.[0] ?? ""),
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
    if (ending === null) return null;
    if (ending === "held") return (await import("../../lib/query-client")).HELD;
    return doomed.map((one) => ({ ref: one.ref, outcome: "deleted", reason: null, foldersDeleted: 1, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [], plexFollows, act: null, ...(ending as Record<string, unknown> | undefined) }));
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined, icons: {},
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => toasts.push(message.replace(/\u00a0/g, " ")) },
  broughtTitles: undefined,
  followedTitles: () => [], readFollowedTitles: undefined, stopFollow: () => undefined, searchScheduled: () => undefined,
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
  for (const held of [opened, toasts, sent, reread, bodies]) held.length = 0;
  staged = STAGED;
  [queue, refusal, discarded, plexFollows, mayAct, ending, refusalAt] = [holding(), null, {}, false, true, undefined, 0];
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
    expect(toasts.at(-1)).toContain("La nouvelle version est en quarantaine, dans Maintenance.");
  });

  it("lists the videos it would set aside, and asks for those very ones", async () => {
    await openDeleteDialog([YANNICK]);
    expect(JSON.stringify(opened[0].body)).toContain("Yannick.2160p.mkv");
    await confirm(true);

    expect(bodies).toEqual([{ videos: STAGED.videos, journeys: ["journey-7"] }]);
  });

  it("sets a folder two journeys share aside once, both named: neither card alone would take it whole", async () => {
    const [card] = holding().inFlight;
    // THE EARLIER JOURNEY'S CARD names the folder for its removal alone.
    queue = { ...holding(), blocked: [{ ...card, journeyId: "journey-6", mediaId: null, removalMediaId: "medium-7", ladder: [] }] };
    staged = { ...STAGED, journeys: ["journey-7", "journey-6"] };
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(sent).toEqual(["POST /api/v1/staging/media/medium-7/discard", "delete"]);
    expect(bodies).toEqual([{ videos: STAGED.videos, journeys: ["journey-7", "journey-6"] }]);
  });

  it("offers nothing on a shared folder one of whose journeys is being copied", async () => {
    const [copying] = holding({}, "copying").inFlight;
    queue = { ...holding(), blocked: [{ ...copying, journeyId: "journey-6" }] };
    await openDeleteDialog([YANNICK]);
    expect(choice()).toBeUndefined();
  });

  it.each([
    ["cannot be read", null],
    ["holds a video that cannot be read", { ...STAGED, videos: null }],
    ["holds files another account asked for", { ...STAGED, holdsOthers: true }],
  ])("offers no setting aside of a folder that %s, and says the new copy all the same", async (_what, folder) => {
    staged = folder;
    await openDeleteDialog([YANNICK]);
    expect(warning()?.strong).toContain("est en route");
    expect(choice()).toBeUndefined();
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
    expect(toasts.at(-1)).toMatch(/rien n.a été supprimé de la médiathèque/); // french-ok: the words of the catalogue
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
    expect(warning()?.strong).toContain("On ne sait pas"); // french-ok: the words of the catalogue
    expect(warning()?.text).toContain("remettra le média"); // french-ok: the words of the catalogue
    expect(choice()).toBeUndefined();
  });
});

describe("a copy that is filed already", () => {
  it("is not said on its way while Plex has yet to show it", async () => {
    const filed = holding();
    filed.inFlight[0].ladder = [{ rung: "shelved", state: "done" }, { rung: "verified", state: "waiting" }];
    queue = filed;
    await openDeleteDialog([YANNICK]);

    expect(warning()).toBeUndefined();
    expect(choice()).toBeUndefined();
  });
});

describe("a setting aside whose end is not known", () => {
  it.each([
    ["the answer was lost", new TypeError("network down")],
    ["the move failed after the copy", { status: 500, code: "internal" }],
  ])("says it is not known, and reads the quarantine again: %s", async (_what, failure) => {
    refusal = failure;
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(sent).not.toContain("delete");
    expect(toasts.at(-1)).toMatch(/On ne sait pas si la nouvelle version de « Yannick » est en quarantaine/); // french-ok: the words of the catalogue
    expect(toasts.at(-1)).toMatch(/ien n.a été supprimé de la médiathèque/); // french-ok: the words of the catalogue
    expect(toasts.at(-1)).not.toMatch(/n.a pas pu être mise/); // french-ok: the words of the catalogue
    expect(reread).toContain("/api/v1/staging/quarantine");
  });
});

describe("a new copy set aside before a deletion that did not follow", () => {
  /** What the last dialog says, whole. */
  const last = () => JSON.stringify(opened.at(-1)).replace(/\u00a0/g, " ");
  const ASIDE = "La nouvelle version de « Yannick » est en quarantaine, dans Maintenance."; // french-ok: the words of the catalogue

  it.each([
    ["refused", null, /pas confirmée/],
    ["held by the outbox", "held", /partira dès que le serveur/], // french-ok: the words of the catalogue
    ["kept", { outcome: "kept", reason: "seed_obligation" }, /Yannick/],
    ["queued", { outcome: "queued", act: "act-3" }, /elle est en file/],
  ] as const)("names it and where it is when the deletion is %s", async (_what, end, then) => {
    ending = end;
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(opened).toHaveLength(2);
    expect(last()).toContain(ASIDE);
    expect(last()).toMatch(then);
  });

  it("names the first when the second is refused, and that nothing was deleted", async () => {
    const both = holding();
    both.inFlight.push({ ...both.inFlight[0], mediaId: "medium-8", journeyId: "journey-8" });
    queue = both;
    refusalAt = 2;
    await openDeleteDialog([YANNICK]);
    await confirm(true);

    expect(sent).not.toContain("delete");
    expect(last()).toContain(ASIDE);
    expect(last()).toMatch(/rien n.a été supprimé de la médiathèque/); // french-ok: the words of the catalogue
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
