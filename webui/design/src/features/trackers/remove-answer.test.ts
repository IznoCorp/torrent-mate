// « Retirer de qBittorrent » says what the server answered: the files it kept and
// why, a removal it could not finish, and a refusal (review 1042 r1, findings 3, 4).
import fr from "../../i18n/fr.json";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import type { Download } from "./queries";
import { removeEntry, removedWords, type Removed } from "./remove-verb";

const [entry] = DOWNLOADS as unknown as Download[];

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const LEFT = `« ${entry.title} » a quitté qBittorrent.`; // french-ok: the done sentence the toast must show
const LEFT_TAIL = "a quitté qBittorrent."; // french-ok: the done sentence a partial removal must NOT show
const IN_LIBRARY = "Fichiers conservés : ils sont dans la médiathèque"; // french-ok: the operator's words, O-14 A
const SHARED = "un autre torrent les partage encore"; // french-ok: the shared reason's sentence
const OUTSIDE = "hors des dossiers de cet environnement"; // french-ok: the sandbox reason's sentence
const LIBRARY = "médiathèque"; // french-ok: the library a non-library reason must never name
const PARTIAL = "Retrait incomplet"; // french-ok: the partial removal's sentence
const UNAVAILABLE = "Le retrait n'a pas abouti : qBittorrent ne répond pas."; // french-ok: the 503 refusal's sentence

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  invalidated: [] as unknown[],
  answer: undefined as unknown,
  refusal: undefined as unknown,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || shown.toasts.push(message)),
  },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async () => {
    if (shown.refusal !== undefined) throw shown.refusal;
    return shown.answer;
  },
  sharedQueryClient: { invalidateQueries: (filter: unknown) => shown.invalidated.push(filter) },
}));

/**
 * An answer that removed the entry.
 *
 * @param fields What differs.
 * @returns The answer.
 */
function answer(fields: Partial<Removed>): Removed {
  return { removed: [entry.infoHash], releasedOn: [], filesKept: [], filesKeptBecause: [], ...fields };
}

describe("the removal's answer, said", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    shown.toasts = [];
    shown.invalidated = [];
    shown.answer = undefined;
    shown.refusal = undefined;
  });

  it("says the library kept the files in the operator's words (O-14 A)", () => {
    const words = removedWords(entry, answer({ filesKept: [entry.infoHash], filesKeptBecause: ["library"] }));

    expect(words).toContain(LEFT);
    expect(words).toContain(IN_LIBRARY);
  });

  it("says every reason the files were kept, and no library where none holds them", () => {
    const words = removedWords(
      entry, answer({ filesKept: [entry.infoHash], filesKeptBecause: ["shared", "outsideSandbox"] }),
    );

    expect(words).toContain(SHARED);
    expect(words).toContain(OUTSIDE);
    expect(words).not.toContain(LIBRARY);
  });

  it("says nothing was kept when the files went", () => {
    expect(removedWords(entry, answer({}))).toBe(LEFT);
  });

  it("never says the entry left when the answer does not name it", () => {
    const words = removedWords(entry, answer({ removed: ["f".repeat(40)] }));

    expect(words).toContain(PARTIAL);
    expect(words).not.toContain(LEFT_TAIL);
  });

  it("toasts the server's answer once both reads are asked again", async () => {
    shown.answer = answer({ filesKept: [entry.infoHash], filesKeptBecause: ["library"] });

    await removeEntry(entry, true);

    expect(shown.invalidated).toHaveLength(2);
    expect(shown.toasts).toEqual([removedWords(entry, shown.answer as Removed)]);
  });

  it("says a refusal in its code's words, and asks both reads again", async () => {
    shown.refusal = { status: 503, code: "download.client_unavailable", title: "unavailable" };

    await removeEntry(entry, true);

    expect(shown.toasts).toEqual([UNAVAILABLE]);
    expect(shown.invalidated).toHaveLength(2);
  });

  it("says it was not sent when the network gave no answer, and marks both reads stale (never held)", async () => {
    shown.refusal = new TypeError("Failed to fetch");

    await removeEntry(entry, true);

    expect(shown.toasts).toEqual([fr.verbs.acquisition.failed]);
    // MARKED STALE, NOT ASKED NOW: offline, asking would replace the tab with its failure.
    expect(shown.invalidated).toHaveLength(2);
    expect(shown.invalidated.every((filter) => (filter as { refetchType?: string }).refetchType === "none")).toBe(true);
  });
});
