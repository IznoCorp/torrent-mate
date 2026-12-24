// The named states of a follow whose last search kept nothing, one per sentence it says (row 857).
//
// A release with no French audio is never taken, unless the quality profile accepts another language. A search that
// found releases and kept none says how many and which set of audio the search accepted; a search the trackers
// answered with nothing says so. « Suivis » and the releases screen of the same follow say it in the same words, from
// the follow's `searchRefusals`. A release that names another film is counted apart (row 970): the sentence says it
// where every release is of another film, and counts what remains where the rest were refused for their audio. On a show the sentence names the row searched and its hour. Every title is invented.
import { applyState, type NamedState } from "../drive";
import { REFUSED_FOLLOWS, type RefusedFollow } from "../../mocks/handlers/posed-refusals";

/** Poses one follow and reads the follows again: the pose moves what they serve. */
function pose(which: RefusedFollow): void {
  window.__mocks?.reset();
  window.__mocks?.poseSearchRefusals(which);
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/followed"] });
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/releases"] });
}

/** « Suivis », filtered on the posed follow so its card is the one in view. */
function follows(which: RefusedFollow): void {
  pose(which);
  applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready", filter: REFUSED_FOLLOWS[which].title });
}

/** The releases screen of the posed follow. */
function releases(which: RefusedFollow): void {
  pose(which);
  applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready", filter: "" });
  window.__screens.releases(REFUSED_FOLLOWS[which].title);
}

export function searchRefusalsStates(): NamedState[] {
  return [
    ["acq-refused-french-only",
      "Suivis — « Quiet Harbour » : « 3 trouvées, aucune en français »",
      () => follows("frenchOnly")],
    ["acq-refused-french-or-subtitles",
      "Suivis — « Pale Orchard » : « 1 trouvée, aucune en français ni en VOSTFR »",
      () => follows("frenchOrSubtitles")],
    ["acq-refused-profile-languages",
      "Suivis — « Northern Relay » : « 2 trouvées, aucune dans les langues acceptées par le profil »",
      () => follows("profileSet")],
    ["acq-nothing-on-trackers",
      "Suivis — « Empty Lantern » : « Aucune release trouvée sur les trackers »",
      () => follows("nothingOnTrackers")],
    ["acq-refused-other-film",
      "Suivis — « Cobalt Meadow » : « 3 trouvées, toutes d'un autre film », sans lien vers le profil",
      () => follows("otherFilm")],
    ["acq-refused-other-film-and-language",
      "Suivis — « Amber Quay » : cinq trouvées dont trois d'un autre film, « 2 trouvées, aucune en français »",
      () => follows("otherFilmAndLanguage")],
    ["acq-refused-show-row",
      "Suivis — « Invented Lighthouse » : la dernière recherche refusée nomme sa ligne et son heure, « Dernière recherche, S02E03, … »",
      () => follows("showRow")],
    ["releases-refused-french-only",
      "Releases — « Quiet Harbour » : la même phrase que Suivis, jamais « 0 candidat retenu »",
      () => releases("frenchOnly")],
    ["releases-nothing-on-trackers",
      "Releases — « Empty Lantern » : « Aucune release trouvée sur les trackers », comme Suivis",
      () => releases("nothingOnTrackers")],
  ];
}
