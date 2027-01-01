// What the filed media still miss, said in one sentence each, in Maintenance and on the medium's own sheet.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { owedWords } from "../../lib/owed-words";
import { MediaHero } from "../media/media-hero";
import { OwedSection } from "./owed";

vi.mock("../../lib/shell-doors", () => ({ icons: {}, redraw: () => undefined, bridge: { back: () => undefined } }));

type Thing = Schemas["OwedThing"];
const NOW = new Date(2027, 0, 3, 9, 0);
const at = (hours: number) => NOW.getTime() / 1000 + hours * 3600;
const trailer = (over: Partial<Thing> = {}): Thing => ({ kind: "trailer", cause: "failed", nextTryAt: at(72), ...over });

beforeEach(async () => {
  vi.useFakeTimers({ now: NOW });
  await i18next.changeLanguage("fr");
});
afterEach(() => vi.useRealTimers());

/** The visible text of some markup. */
const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

describe("what is said of one thing missing", () => {
  it.each([
    [{}, "Fichier de la bande-annonce à venir, prochain essai le 6 janvier."], // french-ok: the sentence the reader must see
    [{ cause: null, nextTryAt: at(-1) }, "Fichier de la bande-annonce à venir, prochain essai dans l'heure."], // french-ok: idem
    [{ cause: "none_found" }, "Aucun fichier de bande-annonce trouvé, nouvel essai le 6 janvier."], // french-ok: idem
    [{ cause: "none_found", nextTryAt: null }, "Aucun fichier de bande-annonce trouvé."], // french-ok: idem
    [{ nextTryAt: null }, "Le fichier de la bande-annonce n'a pas pu être récupéré."], // french-ok: idem
    [{ kind: "episode_images_untold" }, "Image d'épisode que Plex ne montre pas encore, prochain essai le 6 janvier."], // french-ok: idem
    [{ kind: "poster_language" }, "Affiche dans la langue d'origine à venir, prochain essai le 6 janvier."], // french-ok: idem
  ] as [Partial<Thing>, string][])("%j", (over, said) => {
    expect(owedWords(trailer(over))).toBe(said);
  });

  it("has words for every kind and every state, in both languages", async () => {
    for (const language of ["fr", "en"]) {
      await i18next.changeLanguage(language);
      for (const kind of ["trailer", "episode_titles", "poster_language", "poster", "landscape", "season_poster", "episode_image", "episode_nfo",
        "poster_untold", "episode_images_untold"] as const) {
        for (const cause of [null, "none_found", "failed", "asked", "unanswered", "blocked"] as const) {
          for (const nextTryAt of [null, at(1)]) expect(owedWords({ kind, cause, nextTryAt })).not.toContain("owed.");
        }
      }
    }
  });
});

describe("the maintenance section", () => {
  const drawn = (media: Schemas["OwedMedium"][], stillInPlex: Schemas["StillInPlex"][] = []) => {
    const client = new QueryClient();
    client.setQueryData(["/api/v1/maintenance/owed"], { media, stillInPlex });
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(OwedSection)));
  };

  it("lists each medium with what it waits for, and the way to its sheet", () => {
    const html = drawn([{
      ref: { provider: "tmdb", providerId: "603" }, kind: "movie", title: "Demo", year: 1999, things: [trailer()],
    }]);
    expect(text(html)).toContain("Demo (1999) Fichier de la bande-annonce à venir, prochain essai le 6 janvier."); // french-ok: idem
    expect(html).toContain('data-mediasheet="Demo" data-provider="tmdb" data-provider-id="603" data-kind="movie"');
  });

  it("says which deleted medium Plex still shows, why, and when it is told again, with nothing else missing", () => {
    const html = drawn([], [{ name: "Gone (2012)", goneAt: at(-24), cause: "location_missing", nextTryAt: at(-1), medium: null }]);
    expect(text(html)).toContain("1 média supprimé que Plex affiche encore"); // french-ok: the sentence the reader must see
    expect(text(html).replace(/\u00a0/g, " ")).toContain("Gone (2012) Supprimé le 2 janvier. Un dossier de sa section Plex est introuvable : Plex garde sa corbeille. Prochain essai dans l'heure."); // french-ok: idem
  });

  it("opens the sheet of a deleted medium by its provider's id, and offers none without an id", () => {
    const gone = { name: "Gone (2012)", goneAt: at(-24), cause: "still_listed", nextTryAt: at(1) } as const;
    const medium = { ref: { provider: "tvdb", providerId: "259972" }, kind: "show" } as const;
    expect(drawn([], [{ ...gone, medium }]))
      .toContain('data-mediasheet="Gone" data-provider="tvdb" data-provider-id="259972" data-kind="show"');
    expect(drawn([], [{ ...gone, medium: null }])).not.toContain("data-mediasheet");
  });

  it("has words for every cause Plex keeps a deleted medium for, in both languages", async () => {
    for (const language of ["fr", "en"]) {
      await i18next.changeLanguage(language);
      for (const cause of ["location_missing", "disk_unmounted", "not_own_section", "unanswered", "still_listed"] as const) {
        expect(drawn([], [{ name: "Gone", goneAt: at(-24), cause, nextTryAt: at(1), medium: null }]), cause).not.toContain("stillInPlex.");
      }
    }
  });

  it("says nothing while no medium misses anything", () => {
    expect(drawn([])).toBe("");
  });
});

describe("the medium's sheet", () => {
  const drawn = (over: object, played: { key: string; name: string } | null = null) => text(renderToStaticMarkup(createElement(MediaHero, {
    title: "Demo", sheet: over as never, isFilm: true, backdrop: null, poster: null, trailer: played as never, inFlight: false, failed: false,
  })));
  const NONE = "Aucune bande-annonce fournie par le fournisseur."; // french-ok: idem

  it("says when the trailer is tried again, in place of « none »", () => {
    const said = drawn({ owed: [trailer()] });
    expect(said).toContain("Fichier de la bande-annonce à venir"); // french-ok: idem
    expect(said).not.toContain(NONE);
  });

  it("says it over a provider's trailer too: the file is what is missing", () => {
    expect(drawn({ owed: [trailer()] }, { key: "abcdef", name: "Trailer" })).toContain("Fichier de la bande-annonce à venir"); // french-ok: idem
  });

  it("leaves the images to the library block, which names them", () => {
    expect(drawn({ owed: [{ kind: "poster", cause: "failed", nextTryAt: at(72) }] })).not.toContain("Affiche"); // french-ok: idem
  });

  it("says what it said where nothing is owed", () => {
    expect(drawn({})).toContain(NONE);
  });
});
