// What a follow's card says when its last search kept nothing, one test per sentence, each from the follow its named
// state poses (`harness/states/search-refusals.ts`, row 857).
//
// WHAT MAKES THIS NON-VACUOUS. Before row 857 a search whose releases all lacked French audio, and a search the
// trackers answered with nothing, both read « Cherché, rien trouvé. » or « Aucune release conforme au profil. »: the
// card never said how many were found nor what refused them. The sentences are written out here, never read back
// from fr.json, so a key that drifts from the ruled words fails.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { REFUSED_SHOW_SEARCHED_AT, refusedFollow, type RefusedFollow } from "../../mocks/handlers/posed-refusals";
import { momentOf } from "../../lib/clock";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: "40 3,15 * * *" }),
  useGrabNextSearch: () => ({ data: null }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", async (importOriginal) => {
  const rights = { known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true };
  return { ...(await importOriginal<typeof import("../../lib/account")>()), useRights: () => rights, heldRights: () => rights };
});

/** The tab's markup with the follow a named state poses, alone. */
async function markupOf(which: RefusedFollow): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = [refusedFollow(which)] satisfies Follow[];
  return renderToStaticMarkup(createElement(FollowsTab));
}

/** The tab's visible text with the follow a named state poses, whitespace folded. */
async function textOf(which: RefusedFollow): Promise<string> {
  return (await markupOf(which)).replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a follow's card whose last search kept nothing", () => {
  it("acq-refused-french-only: says how many were found and that none is in French", async () => {
    const text = await textOf("frenchOnly");
    // french-ok: the ruled sentence, refused.language.vf_other, ended as a sentence before the next one
    expect(text).toContain("3 trouvées, aucune en français.");
    expect(text).not.toContain("Aucune release conforme au profil."); // french-ok: the sentence it replaces
  });

  it("acq-refused-french-or-subtitles: says one was found, in the singular, neither French nor VOSTFR", async () => {
    // french-ok: the ruled sentence, refused.language.vfVostfr_one
    expect(await textOf("frenchOrSubtitles")).toContain("1 trouvée, aucune en français ni en VOSTFR");
  });

  it("acq-refused-profile-languages: says none is in the languages the profile accepts", async () => {
    // french-ok: the ruled sentence, refused.language.profile_other
    expect(await textOf("profileSet")).toContain("2 trouvées, aucune dans les langues acceptées par le profil");
  });

  it("acq-nothing-on-trackers: says the trackers returned nothing, never « rien trouvé »", async () => {
    const text = await textOf("nothingOnTrackers");
    expect(text).toContain("Aucune release trouvée sur les trackers"); // french-ok: the ruled sentence
    expect(text).not.toContain("Cherché, rien trouvé."); // french-ok: the bare sentence it replaces
  });

  it("acq-refused-show-row: on a show, names the row searched and its hour", async () => {
    const moment = momentOf(REFUSED_SHOW_SEARCHED_AT);
    // french-ok: the ruled prefix and sentence, lastRefusedSearch and refused.language.vf_other
    expect(await textOf("showRow")).toContain(`Dernière recherche, S02E03, ${moment} : 4 trouvées, aucune en français`);
  });

  it("offers the quality profile where every release found was refused for its audio", async () => {
    expect(await markupOf("frenchOnly")).toContain('data-profile="Quiet Harbour"');
  });

  it("offers no profile where the trackers returned nothing: the profile is not the way out", async () => {
    expect(await markupOf("nothingOnTrackers")).not.toContain("data-profile=");
  });
});
