// « Remplacer » says a lower version may come where the film's own profile puts something else first.
//
// WHAT MAKES THIS NON-VACUOUS. The confirmation said « seule une version que votre classement note au-dessus » while a
// film told « 720p d'abord » had its 2160p replaced by a 720p.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { SearchResult } from "./types";

const opened: DialogDescriptor[] = [];
const reads = vi.hoisted(() => ({ follows: [] as unknown[] }));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async () => undefined,
  sharedQueryClient: { getQueriesData: () => [[["followed"], reads.follows]], invalidateQueries: async () => undefined },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) }, toast: undefined, panel: undefined, icons: {},
}));

const { askBeforeReplace } = await import("./replace-film");
const FILM = {
  title: "Dune", kind: "movie", ids: { tmdb: 438631 }, owned: true,
  ownedCopy: { quality: "2160p", folders: ["movies/Dune"], replacing: false, seedDuty: "none", seedOwedUntil: null, diskReadable: true },
} as unknown as SearchResult;

/** The confirmation's text. */
function asked(override: Record<string, unknown> | undefined): string {
  opened.length = 0;
  reads.follows = [{ title: "Dune", kind: "movie", ids: { tmdb: 438631 }, profileOverride: override }];
  askBeforeReplace(FILM);
  return JSON.stringify(opened[0].body);
}

describe("the replacement of a film whose profile puts something first", () => {
  beforeEach(async () => void (await i18next.changeLanguage("fr")));

  it("warns with the version held, before the tap", () => {
    const text = i18next.t("verbs.replacement.mayLower.text", { held: "2160p" });
    expect(asked({ prefers: { resolution: "720p" } })).toContain(text);
    expect(asked(undefined)).not.toContain(text);
    expect(asked({ prefers: { resolution: "2160p" } })).not.toContain(text);
  });
});
