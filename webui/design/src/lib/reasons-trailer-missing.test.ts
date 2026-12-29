// A run whose trailer did not come says why, and when it is asked for again: « sautée, 1 ignoré » said neither.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "./unit-words";
import { reasonInWords } from "./reasons";

const NOW = new Date(2027, 0, 3, 9, 0);
const at = (hours: number) => NOW.getTime() / 1000 + hours * 3600;
const said = (params: Record<string, string | number>) =>
  reasonInWords({ code: "step.trailers.missing", params: { name: "Demo", ...params } }).replace(/\u00a0/g, " ");

beforeEach(async () => {
  vi.useFakeTimers({ now: NOW });
  await i18next.changeLanguage("fr");
});
afterEach(() => vi.useRealTimers());

describe("a trailer that did not come", () => {
  it("says YouTube refused, and at what hour it is asked again", () => {
    expect(said({ cause: "refused", at: at(6) })).toBe(
      "Demo : bande-annonce pas encore là. YouTube refuse les demandes de ce serveur pour l'instant. Prochain essai aujourd'hui vers 15 h 00.", // french-ok: the sentence the reader must see
    );
  });

  it("promises no hour once it is asked for no more", () => {
    expect(said({ cause: "none", ended: 1 })).toBe("Demo : pas de bande-annonce. Aucune n'a été trouvée."); // french-ok: idem
  });

  it("has words for every cause, in both languages, and for one it does not know", async () => {
    for (const language of ["fr", "en"]) {
      await i18next.changeLanguage(language);
      for (const cause of ["refused", "none", "unanswered", "waiting", "disk", "failed", "newer"]) {
        expect(said({ cause, at: at(72) }), cause).not.toMatch(/reasons\.|\{\{/);
      }
    }
  });
});
