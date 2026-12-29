// The figures of the delete confirmation are the ones the server measured (row 532, D13).
//
// WHAT MAKES THIS NON-VACUOUS. « Voici exactement ce qui serait supprimé » printed
// `files * 0.41` Go and `files * 3` metadata files — a film of 8,9 Gio with five side files
// read « 0,4 Go » and « 3 fichiers ». The words are read from the descriptor the dialog is
// handed, over what the files read answers for each medium: its videos and sizes, its side
// files, a folder it could not measure, a read that failed.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { MediaRef } from "../../lib/membership";

const opened: DialogDescriptor[] = [];
/** What the files read answers, by `provider:providerId`; a missing key is a read that fails. */
let answers: Record<string, unknown> = {};
/** The incomplete shows the index knows, whose owned count the old fallback printed. */
let incomplete: unknown[] = [];

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  quietWhenCancelled: () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    getQueryData: (key: string[]) =>
      key[0] === "ref" ? { rows: 1, inLibrary: true } : key[0] === "incomplete" ? incomplete : undefined,
    fetchQuery: async (query: { queryKey: string[] }) => {
      const answer = answers[`${query.queryKey[1]}:${query.queryKey[2]}`];
      if (answer === undefined) throw new Error("the files read failed");
      return answer;
    },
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
  broughtTitles: undefined,
  followedTitles: () => [], readFollowedTitles: undefined,
  stopFollow: () => undefined,
}));

const { openDeleteDialog } = await import("./delete-dialog");

/** The medium a row was drawn with. */
const NOSFERATU = { title: "Nosferatu", ref: { provider: "tmdb", providerId: "653" } as MediaRef };
const WILLIE = { title: "Willie", ref: { provider: "tmdb", providerId: "53565" } as MediaRef };

/**
 * The value of one manifest row of the opened dialog.
 *
 * @param label The row's label.
 * @returns Its value.
 */
function valueOf(label: string): string {
  const manifests = opened[0].body.flatMap((block) => (block.type === "manifest" ? block.entries : []));
  const entry = manifests.find((one) => one.text === label);
  expect(entry, `a row « ${label} »`).toBeDefined();
  return entry?.value ?? "";
}

const say = (key: string, options?: Record<string, string | number>) =>
  i18next.t(`verbs.library.delete.${key}`, options);

describe("the delete confirmation's figures", () => {
  beforeEach(() => {
    opened.length = 0;
    answers = {};
    incomplete = [];
  });

  it("states the size and the side files the server measured, not a multiple of the count", async () => {
    answers["tmdb:653"] = {
      videos: [{ name: "Nosferatu.mkv", sizeBytes: 9_523_537_062 }],
      trailerFiles: 0, trailerBytes: 0, sideFiles: 5,
      sideBytes: 12_345_678,
      unread: 0,
    };
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf(say("videoFiles"))).toContain("8,9 Gio");
    expect(valueOf(say("videoFiles"))).not.toContain("0,4");
    expect(valueOf(say("metadata"))).toBe("5 fichiers · 12 Mio"); // french-ok: the rendered figure
  });

  // The preprod reading of 2026-12-27: « 5 fichiers » hid a trailer of 160 Mio, and no figure said the whole.
  it("names the trailer, gives every group its size, and says what they weigh together", async () => {
    answers["tmdb:653"] = {
      videos: [{ name: "Nosferatu.mkv", sizeBytes: 2 * 1024 ** 3 }],
      trailerFiles: 1, trailerBytes: 1024 ** 3, sideFiles: 4, sideBytes: 1024 ** 3, unread: 0,
    };
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf("Bande-annonce")).toBe("1 fichier · 1,0 Gio"); // french-ok: the rendered row
    expect(valueOf(say("metadata"))).toBe("4 fichiers · 1,0 Gio"); // french-ok: the rendered row
    expect(valueOf("Total supprimé des disques")).toBe("4,0 Gio"); // french-ok: the rendered row
  });

  it("draws no trailer where there is none", async () => {
    answers["tmdb:653"] = { videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 1, sideBytes: 1, unread: 0 };
    await openDeleteDialog([NOSFERATU]);
    expect(JSON.stringify(opened[0].body)).not.toContain(say("trailer"));
  });

  it("states one side file in the singular", async () => {
    answers["tmdb:653"] = { videos: [{ name: "N.mkv", sizeBytes: 100 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 1, sideBytes: 1, unread: 0 };
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf(say("metadata"))).toMatch(/^1 fichier · /);
  });

  it("adds the media of a selection together", async () => {
    answers["tmdb:653"] = { videos: [{ name: "N.mkv", sizeBytes: 9_000_000_000 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 5, sideBytes: 1, unread: 0 };
    answers["tmdb:53565"] = { videos: [{ name: "W.mkv", sizeBytes: 336_000_000 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 5, sideBytes: 1, unread: 0 };
    await openDeleteDialog([NOSFERATU, WILLIE]);
    expect(valueOf(say("videoFiles"))).toContain("8,7 Gio");
    expect(valueOf(say("metadata"))).toMatch(/^10 fichiers · /);
  });

  it("counts an episode a video each", async () => {
    answers["tmdb:653"] = {
      videos: [{ name: "a.mkv", sizeBytes: 100 }, { name: "b.mkv", sizeBytes: 100 }, { name: "c.mkv", sizeBytes: 100 }],
      trailerFiles: 0, trailerBytes: 0, sideFiles: 0,
      sideBytes: 0,
      unread: 0,
    };
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf(say("videoFiles"))).toMatch(/^3 · /);
  });

  it("says unread — no figure — when a folder could not be measured", async () => {
    answers["tmdb:653"] = { videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 1 };
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf(say("videoFiles"))).toBe(say("unread"));
    expect(valueOf(say("metadata"))).toBe(say("unread"));
  });

  it("says unread — no figure — when the read failed", async () => {
    await openDeleteDialog([NOSFERATU]);
    expect(valueOf(say("videoFiles"))).toBe(say("unread"));
    expect(valueOf(say("metadata"))).toBe(say("unread"));
  });

  describe("the per-medium list of a selection", () => {
    /** The value of each row of the list above « Voici exactement… », by title. */
    function listed(): Record<string, string> {
      const first = opened[0].body.find((block) => block.type === "manifest");
      return Object.fromEntries((first?.type === "manifest" ? first.entries : []).map((entry) => [entry.text, entry.value ?? ""]));
    }

    const WHOLE = { videos: [{ name: "N.mkv", sizeBytes: 9 }, { name: "M.mkv", sizeBytes: 9 }], trailerFiles: 0, trailerBytes: 0, sideFiles: 1, sideBytes: 1, unread: 0 };

    // Two videos of 9 bytes and one side file of 1: everything the removal takes, never the videos alone.
    const ALL_THAT_GOES = "3 fichiers · 19 o"; // french-ok: the rendered figure

    it("counts every file that goes with a medium, side files and trailers included", async () => {
      answers["tmdb:653"] = WHOLE;
      answers["tmdb:53565"] = WHOLE;
      await openDeleteDialog([NOSFERATU, WILLIE]);
      expect(listed()[NOSFERATU.title]).toBe(ALL_THAT_GOES);
    });

    it("says « non mesuré » for a medium whose read failed, never a guessed count", async () => {
      answers["tmdb:653"] = WHOLE;
      await openDeleteDialog([NOSFERATU, WILLIE]);
      expect(listed()[NOSFERATU.title]).toBe(ALL_THAT_GOES);
      expect(listed()[WILLIE.title]).toBe(say("unread"));
    });

    it("says « non mesuré » rather than the owned episodes of an incomplete show whose read failed", async () => {
      incomplete = [{ ids: { tmdb: "53565" }, owned: 7 }];
      answers["tmdb:653"] = WHOLE;
      await openDeleteDialog([NOSFERATU, WILLIE]);
      expect(listed()[WILLIE.title]).toBe(say("unread"));
    });

    it("says « non mesuré » rather than the partial videos of a medium with an unmeasured folder", async () => {
      answers["tmdb:653"] = { ...WHOLE, unread: 1 };
      answers["tmdb:53565"] = WHOLE;
      await openDeleteDialog([NOSFERATU, WILLIE]);
      expect(listed()[NOSFERATU.title]).toBe(say("unread"));
      expect(listed()[WILLIE.title]).toBe(ALL_THAT_GOES);
    });
  });
});
