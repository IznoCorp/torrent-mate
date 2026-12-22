// The named states of a search that found nothing (row 585, I-01, I-02, I-03, I-08): the card in « En cours »
// stands on « cherché » and says « rien trouvé » with the row's own next search, and the follow panel's season
// row says the same instead of a grab it has not reached.
//
// A DERIVATION, SHOWN AS ONE: no search of the layer concluded, so it is posed (`poseSearchedNothing`) on two
// acquisitions of the dense world, and the backend serves it from the rows' verdicts and their cadence.
import { applyState, type NamedState } from "../drive";

// The acquisitions posed: a film, and a season of the series whose panel is drawn.
const FILM = "This City Is Ours";
const SEASON = "Silo|S03";
const SERIES = "Silo";
// A folder in « À traiter » no one asked for: its torrent's ladder lived nothing before « arrivé ».
const NEVER_LIVED = "S.W.A.T.";
// In how many days each one's own cadence searches it again.
const FILM_NEXT = 3;
const SEASON_NEXT = 7;

/** Poses both searches, and drops the queue the reset already asked for. */
function pose(): void {
  window.__mocks?.reset();
  window.__mocks?.poseSearchedNothing(FILM, FILM_NEXT);
  window.__mocks?.poseSearchedNothing(SEASON, SEASON_NEXT);
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
}

export function searchedNothingStates(): NamedState[] {
  return [
    ["acq-searched-nothing-now",
      "En cours — deux recherches n'ont rien trouvé : « 2 sur 8 · rien trouvé » et la prochaine recherche de chaque ligne, jamais « attrape »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      }],
    ["acq-closed-never-lived",
      "À traiter — S.W.A.T., clos avant d'avoir vécu ses quatre premiers échelons : « 5 sur 8 · clos », jamais « 1 sur 8 »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseClosedNeverLived(NEVER_LIVED, "files_absent");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
    ["acq-searched-nothing-panel",
      "Fiche de suivi de Silo — la ligne de la saison 3 dit « rien trouvé », jamais « attrapé »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__panel.produce("follow", SERIES);
      }],
  ];
}
