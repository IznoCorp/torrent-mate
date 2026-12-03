// « Retirer de qBittorrent » says what the server answered: the files it kept and
// why, a removal it could not finish, and a refusal (review 1042 r1, findings 3, 4).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import type { Download } from "./queries";
import { removeEntry, removedWords, type Removed } from "./remove-verb";

const [entry] = DOWNLOADS as unknown as Download[];

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  invalidated: [] as unknown[],
  answer: undefined as unknown,
  refusal: undefined as unknown,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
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

    expect(words).toContain(`« ${entry.title} » a quitté qBittorrent.`);
    expect(words).toContain("Fichiers conservés : ils sont dans la bibliothèque");
  });

  it("says every reason the files were kept, and no library where none holds them", () => {
    const words = removedWords(
      entry, answer({ filesKept: [entry.infoHash], filesKeptBecause: ["shared", "outsideSandbox"] }),
    );

    expect(words).toContain("un autre torrent les partage encore");
    expect(words).toContain("hors des dossiers de cet environnement");
    expect(words).not.toContain("bibliothèque");
  });

  it("says nothing was kept when the files went", () => {
    expect(removedWords(entry, answer({}))).toBe(`« ${entry.title} » a quitté qBittorrent.`);
  });

  it("never says the entry left when the answer does not name it", () => {
    const words = removedWords(entry, answer({ removed: ["f".repeat(40)] }));

    expect(words).toContain("Retrait incomplet");
    expect(words).not.toContain("a quitté qBittorrent.");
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

    expect(shown.toasts).toEqual(["Le retrait n'a pas abouti : qBittorrent ne répond pas."]);
    expect(shown.invalidated).toHaveLength(2);
  });
});
