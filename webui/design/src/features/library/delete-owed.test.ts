// The delete dialog says what is still owed to a tracker BEFORE the act (journeys 2026-12-25).
//
// WHAT MAKES THIS NON-VACUOUS. « Supprimer « Yannick » ? » printed « Voici exactement ce qui serait
// supprimé » over a film whose torrent still owed 19 hours of seeding: the server keeps such a folder
// (`seed_owed`) and the interface said so only after the press. The dialog is opened over the two reads
// the Trackers page draws from — the client's entries and their obligations — and its words are read
// from what `dialog.open` is handed.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
/** What the two reads answer, by address; a missing one is a read that failed. */
let answers: Record<string, unknown> = {};

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  read: async () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    fetchQuery: async ({ queryKey }: { queryKey: string[] }) => {
      // THE FILES READ (`/api/v1/media/…/files`) is not under test: it answers one video, measured whole.
      if (queryKey[0] === "/api/v1/media") return { videos: [{ name: "film.mkv", sizeBytes: 4_000_000_000 }], sideFiles: 2, sideBytes: 10, unread: 0 };
      if (!(queryKey[0] in answers)) throw new Error("the read failed");
      return answers[queryKey[0]];
    },
    getQueryData: () => ({ rows: 1, inLibrary: true }),
  },
}));
vi.mock("../../lib/membership", () => ({
  membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", `${ref.provider}:${ref.providerId}`] }),
}));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("./queries", () => ({ libraryIncompleteQuery: { queryKey: ["incomplete"] }, deleteLibraryItems: async () => [] }));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: () => undefined },
  followedTitles: () => [],
  stopFollow: () => undefined,
  searchScheduled: () => undefined,
}));

const { openDeleteDialog } = await import("./delete-dialog");

const DOWNLOADS = "/api/v1/acquisition/downloads";
const OBLIGATIONS = "/api/v1/acquisition/obligations";
const HASH = "a".repeat(40);
const YANNICK = { title: "Yannick", ref: { provider: "tmdb", providerId: "1070514" } as MediaRef, kind: "movie" as const };
const SAMBRE = { title: "Sambre", ref: { provider: "tvdb", providerId: "421555" } as MediaRef, kind: "show" as const };

/** A client entry of Yannick on c411, its obligation dated. */
const entry = {
  infoHash: HASH, kind: "movie", ids: { tmdb: 1070514 }, tracker: "c411",
  deadline: 1_798_300_000, deadlineState: "dated",
};
/** Its obligation: filed, neither met, broken nor released. */
const obligation = {
  infoHash: HASH, sourceTracker: "c411", dispatchedPath: "/disk/films/Yannick (2023)", seedRule: "time_or_ratio",
  satisfiedAt: null, breachedAt: null, releasedAt: null,
};

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const EXACTLY = "Voici exactement ce qui serait supprimé :"; // french-ok: the lead of a removal nothing holds back
const OWED = "« Yannick » doit encore être partagé sur c411."; // french-ok: the debt's sentence, as rendered
const KEPT_UNTIL = "celui-ci ne part pas avant le"; // french-ok: the dated consequence, as rendered
const KEPT_WHILE = "celui-ci ne part pas tant que l'obligation court"; // french-ok: the undated consequence
const UNWRITTEN = "Les règles de partage de c411 ne sont pas renseignées"; // french-ok: rules not written
const UNREAD = "Les obligations de partage n'ont pas pu être lues."; // french-ok: the reads failed

/** Every sentence of the dialog's body. */
function body(): string {
  return opened[0].body
    .flatMap((block) => (block.type === "paragraph" ? block.runs.map((run) => run.text) : []))
    .join("");
}

describe("the delete dialog over a medium a tracker is still owed", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    opened.length = 0;
    answers = { [DOWNLOADS]: { downloads: [entry] }, [OBLIGATIONS]: { items: [obligation] } };
  });

  it("names the debt, its tracker and its date, and no longer says « exactly what goes »", async () => {
    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(OWED);
    expect(body()).toContain(KEPT_UNTIL);
    expect(body()).not.toContain(EXACTLY);
  });

  it("says nothing of a debt for a medium whose obligation is met, broken or released", async () => {
    for (const closed of [{ satisfiedAt: 1 }, { breachedAt: 1 }, { releasedAt: 1 }]) {
      opened.length = 0;
      answers[OBLIGATIONS] = { items: [{ ...obligation, ...closed }] };

      await openDeleteDialog([YANNICK]);

      expect(body()).toContain(EXACTLY);
      expect(body()).not.toContain(OWED);
    }
  });

  it("says nothing of a download not filed yet: the veto reads the folder the dispatch filed", async () => {
    answers[OBLIGATIONS] = { items: [{ ...obligation, dispatchedPath: null }] };

    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(EXACTLY);
  });

  it("holds a debt against the medium that carries it alone, by identity and kind", async () => {
    await openDeleteDialog([SAMBRE, { ...YANNICK, kind: "show" as const }]);

    expect(body()).toContain(EXACTLY);
    expect(body()).not.toContain("c411");
  });

  it("says a debt with no date runs while the obligation does", async () => {
    answers[DOWNLOADS] = { downloads: [{ ...entry, deadline: null, deadlineState: "seedTimeUnknown" }] };

    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(OWED);
    expect(body()).toContain(KEPT_WHILE);
  });

  it("says rules that are not written in their own sentence", async () => {
    answers[OBLIGATIONS] = { items: [{ ...obligation, seedRule: "unknown" }] };

    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(UNWRITTEN);
  });

  it("says the obligations were not read when a read fails, never « exactly »", async () => {
    answers = { [DOWNLOADS]: { downloads: [entry] } };

    await openDeleteDialog([YANNICK]);

    expect(body()).toContain(UNREAD);
    expect(body()).not.toContain(EXACTLY);
  });
});
