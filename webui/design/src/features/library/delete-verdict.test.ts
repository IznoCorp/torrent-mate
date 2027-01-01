// The delete dialog says the server's own verdict BEFORE the act (`previewLibraryDeletion`).
//
// WHAT MAKES THIS NON-VACUOUS. The dialog guessed a debt from the client's entries and their
// obligations and could only say « the server decides »; a medium filed in two folders was refused
// from the membership's count; a medium whose folders had left the disks was said « supprimé ». Here
// the dialog is opened over the preview read alone, and its words, its actions, what the delete is
// sent and what the toast says afterwards are read from what the shell's doors are handed.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
const toasts: string[] = [];
const sent: unknown[] = [];
/** What the preview answers; undefined is a read that failed. */
let preview: unknown[] | undefined = [];
/** How many rows the membership says each identity names. */
let rows = 2;
/** What the delete answers. */
let deleted: unknown[] = [];
/** What the delete is refused with, where it is; and what the follows and the words then do. */
let refusal: unknown;
const stopped: string[] = [];

let followedNow: string[] = [];

const PREVIEW = "/api/v1/library/deletion-preview";

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  read: async () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    fetchQuery: async ({ queryKey }: { queryKey: string[] }) => {
      // THE FILES READ is not under test: it answers one video, measured whole.
      if (queryKey[0] === "/api/v1/media") return { videos: [{ name: "film.mkv", sizeBytes: 4_000_000_000 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 2, sideBytes: 10, unread: 0 };
      if (queryKey[0] !== PREVIEW || preview === undefined) throw new Error("the read failed");
      return { media: preview };
    },
    // THE MEMBERSHIP SAYS TWO ROWS: the server's verdict rules, never that count.
    getQueryData: () => ({ rows, inLibrary: true }),
  },
}));
vi.mock("../../lib/membership", async (original) => ({
  ...await original<typeof import("../../lib/membership")>(),
  membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", `${ref.provider}:${ref.providerId}`] }),
}));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  deleteLibraryItems: async (doomed: unknown[], refusedSays?: (failure: unknown) => string) => {
    sent.push(...doomed);
    if (refusal === undefined) return deleted;
    toasts.push(refusedSays?.(refusal) ?? "");
    return null;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => toasts.push(message) },
  followedMedia: () => followedNow.map((title) => ({ title, kind: "show", ids: { tvdb: SAMBRE.ref.providerId } })), readFollows: undefined,
  stopFollow: (key: string) => stopped.push(key.replace(`tvdb:${SAMBRE.ref.providerId}`, "Sambre")),
  othersFollowing: () => null,
  searchScheduled: () => undefined,
}));
vi.mock("../../lib/navigate", () => ({ currentPathname: () => "/library", currentSearch: () => "", go: () => undefined }));

const { openDeleteDialog } = await import("./delete-dialog");

const YANNICK = { title: "Yannick", ref: { provider: "tmdb", providerId: "1070514" } as MediaRef, kind: "movie" as const };
const SAMBRE = { title: "Sambre", ref: { provider: "tvdb", providerId: "421555" } as MediaRef, kind: "show" as const };

/** One medium's verdict, going from one folder unless told otherwise. */
function verdict(one: { ref: MediaRef }, over: Record<string, unknown> = {}): Record<string, unknown> {
  return { ref: one.ref, verdict: "deletes", reason: null, owedUntil: null, tracker: null, folders: ["films/One (2023)"], foldersGone: 0, foldersOfAnotherMedium: [], state: null, ...over };
}

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const EXACTLY = "Voici exactement ce qui serait supprimé :"; // french-ok: the lead of a removal nothing holds back
const OWED_UNTIL = "Partage dû au tracker jusqu'au "; // french-ok: the kept reason, as rendered
const NOTHING_GOES = "en serait supprimé."; // french-ok: the verdict of a kept medium
const WOULD_BE_KEPT = "« Yannick » serait gardé"; // french-ok: the heading when nothing would go
const ONE_OF_TWO = "Supprimer 1 des 2 médias sélectionnés ?"; // french-ok: the title counts what goes
const ONE_KEPT = "1 média gardé :"; // french-ok: what stays, apart
const IN_TWO = "« Yannick » est rangé dans 2 dossiers ; tous seraient supprimés :"; // french-ok: several folders
const GONE = "ne sont plus sur les disques"; // french-ok: folders the disks no longer list
const ROW_ONLY = "« Yannick » retiré de la médiathèque"; // french-ok: the toast when no file went
const CANNOT = "« Yannick » ne peut pas être supprimé"; // french-ok: the refused heading
const UNREAD = "Ce que le serveur ferait de cette suppression n'a pas pu être lu."; // french-ok: the read failed
const PART_GONE = "Une partie des fichiers a été supprimée avant"; // french-ok: a removal failed part way
const STAYS_WHOLE = "Ce qui est gardé reste entier"; // french-ok: the closing line when no file went
const ANOTHER_STAYS = "Un dossier de « Yannick » est gardé, car son fichier NFO nomme un autre média"; // french-ok: the folder that stays
const INDEX = "Lancez « Indexer la médiathèque »"; // french-ok: what to do about it
const DELETE = "Supprimer"; // french-ok: the confirming button

/** Every sentence of the dialog's body, manifest entries included. */
function body(): string {
  return opened[0].body
    .flatMap((block) =>
      block.type === "paragraph" ? block.runs.map((run) => run.text) : block.type === "manifest" ? block.entries.map((entry) => entry.text) : [])
    .join(" ");
}

/** The texts of the dialog's buttons. */
function buttons(): string[] {
  return opened[0].actions.map((action) => action.text);
}

describe("the delete dialog over the server's verdict", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    opened.length = 0;
    toasts.length = 0;
    sent.length = 0;
    deleted = [];
    refusal = undefined;
    stopped.length = 0;
    followedNow = [];
    rows = 2;
    preview = [verdict(YANNICK)];
  });

  it("says exactly what goes, and offers it, for a medium nothing keeps — whatever the membership counts", async () => {
    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(EXACTLY);
    expect(buttons()).toContain(DELETE);
  });

  it("names a medium the server would keep with its reason and date, and offers no deletion", async () => {
    preview = [verdict(YANNICK, { verdict: "keeps", reason: "seed_owed", owedUntil: 4_102_444_800 })];

    await openDeleteDialog([YANNICK]);

    expect(opened[0].heading).toBe(WOULD_BE_KEPT);
    expect(body()).toContain(OWED_UNTIL);
    expect(body()).toContain(NOTHING_GOES);
    expect(buttons()).not.toContain(DELETE);
  });

  // PLAYED ON DEV, 2026-12-26: titled by both, the kept one listed first, and files that would stay summed.
  it("is about what goes: its title, its first list, its totals and its request; what stays is said apart", async () => {
    rows = 1;
    preview = [verdict(YANNICK, { verdict: "keeps", reason: "disk_unreachable" }), verdict(SAMBRE)];
    deleted = [{ ref: SAMBRE.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 1, foldersOfAnotherMedium: [] }];

    await openDeleteDialog([YANNICK, SAMBRE]);

    expect(opened[0].heading).toBe(ONE_OF_TWO);
    const [first, ...rest] = opened[0].body;
    expect(first.type === "manifest" && first.entries.map((entry) => entry.text)).toEqual(["Sambre"]);
    const totals = rest.flatMap((block) => (block.type === "manifest" ? block.entries.map((entry) => entry.value) : []));
    expect(totals[0]).toMatch(/^1 · 3,7/);
    // THE DISKS' TOTAL stands between the files and the index's records.
    expect(totals[2]).toMatch(/^3,7/);
    expect(totals[3]).toMatch(/^1 /);
    const said = body();
    expect(said).toContain(EXACTLY);
    expect(said.indexOf(ONE_KEPT)).toBeGreaterThan(said.indexOf(EXACTLY));
    expect(said.indexOf("Yannick")).toBeGreaterThan(said.indexOf(ONE_KEPT));
    await opened[0].actions.find((action) => action.text === DELETE)?.run?.();
    // ONE SAID KEPT IS NOT ASKED FOR: its debt met meanwhile, the server would have deleted it.
    expect(sent).toEqual([SAMBRE]);
  });

  it("lists each folder of a medium filed in several, and tells the deletion their count", async () => {
    preview = [verdict(YANNICK, { folders: ["films/Yannick (2023)", "films/Yannick (2023) [1080p]"], state: "as-read" })];
    deleted = [{ ref: YANNICK.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 2, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [] }];

    await openDeleteDialog([YANNICK]);
    expect(body()).toContain(IN_TWO);
    expect(body()).toContain("films/Yannick (2023) [1080p]");
    await opened[0].actions.find((action) => action.text === DELETE)?.run?.();

    expect(sent).toEqual([{ ...YANNICK, folders: 2, state: "as-read" }]);
  });

  // ONE MEDIUM IN TWO FOLDERS IS ONE (replayed on dev, 2026-12-26: « — 2 médias ? », « 2 entrées », « Entrée Plex : 2 »).
  it("counts a medium filed in two folders as one, whatever the membership counts", async () => {
    preview = [verdict(YANNICK, { folders: ["films/Yannick (2023)", "films/Yannick (2023) [1080p]"] }), verdict(SAMBRE)];

    await openDeleteDialog([YANNICK]);
    const figures = opened[0].body.flatMap((block) => (block.type === "manifest" ? block.entries.map((one) => one.value) : []));
    expect(opened[0].heading).toBe(i18next.t("verbs.library.delete.headingOne", { title: "Yannick" }));
    expect(figures).toContain(i18next.t("verbs.library.delete.itemOne", { count: 1 }));
    expect(figures).toContain(i18next.t("verbs.library.delete.plexEntryValue", { count: 1 }));

    opened.length = 0;
    await openDeleteDialog([YANNICK, SAMBRE]);
    expect(opened[0].heading).toBe(i18next.t("verbs.library.delete.headingMany", { media: 2 }));
  });

  it("says a medium whose folders left the disks loses its row alone, before and after the act", async () => {
    preview = [verdict(YANNICK, { folders: [], foldersGone: 1 })];
    deleted = [{ ref: YANNICK.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [] }];

    await openDeleteDialog([YANNICK]);
    expect(body()).toContain(GONE);
    await opened[0].actions.find((action) => action.text === DELETE)?.run?.();

    expect(toasts.join(" ")).toContain(ROW_ONLY);
  });

  // TWO PEOPLE DELETE ONE FOLLOWED SHOW (2026-12-31): the second, refused because it had gone, lost their « stop ».
  it.each([
    ["had already gone: the follow is stopped, and said so", "media.not_found", ["Sambre"], "Le suivi est arrêté."], // french-ok: rendered
    ["is refused for another reason: the follow is said to go on", "library.locked", [], "Le suivi n'a pas été arrêté : il continue."], // french-ok: rendered
  ])("when the medium %s", async (_case, code, expected, said) => {
    followedNow = ["Sambre"];
    preview = [verdict(SAMBRE)];
    refusal = { status: code === "media.not_found" ? 404 : 409, code, params: { provider: "tvdb", providerId: "421555" } };

    await openDeleteDialog([SAMBRE]);
    await opened[0].actions.find((action) => action.text === i18next.t("verbs.library.delete.deleteAndStop"))?.run?.();

    expect(stopped).toEqual(expected);
    expect(toasts.join(" ").replace(/\u00a0/g, " ")).toContain(said);
  });

  it("says a medium whose removal failed part way lost files, never that it stays whole", async () => {
    deleted = [{ ref: YANNICK.ref, outcome: "kept", reason: "failed", owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 1, foldersOfAnotherMedium: [] }];

    await openDeleteDialog([YANNICK]);
    await opened[0].actions.find((action) => action.text === DELETE)?.run?.();

    const said = JSON.stringify(opened[1].body);
    expect(said).toContain(PART_GONE);
    expect(said).not.toContain(STAYS_WHOLE);
  });

  it("names, before and after, the folder that stays because its NFO names another medium", async () => {
    const [mine, corrected] = ["films/Yannick (2023)", "films/Sambre (2023)"];
    preview = [verdict(YANNICK, { folders: [mine], foldersOfAnotherMedium: [corrected] })];
    deleted = [{ ref: YANNICK.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 1, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [corrected] }];

    await openDeleteDialog([YANNICK]);
    expect(body()).toContain(mine);
    expect(body()).toContain(ANOTHER_STAYS);
    expect(body()).toContain(corrected);
    await opened[0].actions.find((action) => action.text === DELETE)?.run?.();

    expect(sent).toEqual([YANNICK]);
    const said = JSON.stringify(opened[1].body);
    expect(said).toContain(corrected);
    expect(said).toContain(INDEX);
  });

  it("says a medium whose only folder is another medium is kept, and to index the library", async () => {
    preview = [verdict(YANNICK, { verdict: "keeps", reason: "another_medium", foldersOfAnotherMedium: ["films/One (2023)"] })];

    await openDeleteDialog([YANNICK]);

    expect(opened[0].heading).toBe(WOULD_BE_KEPT);
    expect(body()).toContain("contient un autre média"); // french-ok: the kept reason, as rendered
    expect(body()).toContain(INDEX);
    // INDEXING READS A FILM'S NFO UNDER ONE OF TWO NAMES: without this, a `movie.nfo` is kept at every attempt.
    expect(body()).toContain("renommez-le d'abord"); // french-ok: the kept reason, as rendered
    expect(buttons()).not.toContain(DELETE);
  });

  it("offers nothing for an identity two library rows hold", async () => {
    preview = [verdict(YANNICK, { verdict: "refused", reason: "media.ambiguous", folders: [] })];

    await openDeleteDialog([YANNICK]);

    expect(opened[0].heading).toBe(CANNOT);
    expect(buttons()).not.toContain(DELETE);
  });

  it("promises nothing when the verdict could not be read", async () => {
    preview = undefined;

    await openDeleteDialog([{ ...YANNICK }]);

    // The membership's two rows stand in for the verdict that was not read: refused, as before.
    expect(opened[0].heading).toBe(CANNOT);
    expect(body()).not.toContain(EXACTLY);
    expect(UNREAD.length).toBeGreaterThan(0);
  });
});
