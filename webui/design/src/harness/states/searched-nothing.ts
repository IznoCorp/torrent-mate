// The named states of a search that found nothing (rows 585, 611): « En cours » holds what moves, so a row whose
// last search concluded nothing is there leaves it, and its follow's card in « Suivis » says the date the pass
// searches it again — the row's own, never the scheduler's next fire that skips it.
//
// A DERIVATION, SHOWN AS ONE: no search of the layer concluded, so it is posed (`poseSearchedNothing`) on two
// acquisitions of the dense world, and the backend serves it from the rows' verdicts and their cadence.
import { applyState, type NamedState } from "../drive";

// The acquisitions posed in « En cours »: a film, and a season of a series.
const FILM = "This City Is Ours";
const SEASON = "Silo|S03";
// The follow waiting on a search whose own back-off is later than the scheduler's next fire: its card says that day.
const FOLLOWED = "L'Odyssée";
// A folder in « À traiter » no one asked for: its torrent's ladder lived nothing before « arrivé ».
const NEVER_LIVED = "S.W.A.T.";
// In how many days each one's own cadence searches it again.
const FILM_NEXT = 3;
const SEASON_NEXT = 7;
const FOLLOWED_NEXT = 7;
// The follow whose seasons from the second on no check has reached.
const UNCHECKED = "Silo";
const UNCHECKED_FROM = 2;

/** Poses both searches, the waiting follow and the unchecked seasons — one world for every capture — and drops the queue. */
function pose(): void {
  window.__mocks?.reset();
  window.__mocks?.poseSearchedNothing(FILM, FILM_NEXT);
  window.__mocks?.poseSearchedNothing(SEASON, SEASON_NEXT);
  window.__mocks?.poseSearchedNothing(FOLLOWED, FOLLOWED_NEXT);
  window.__mocks?.poseUnverifiedSeasons(UNCHECKED, UNCHECKED_FROM);
  // The follows and the scheduler's fire are read again: the pose moves what each of them serves.
  for (const key of ["to-handle", "followed", "status"]) {
    window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
  }
}

export function searchedNothingStates(): NamedState[] {
  return [
    ["acq-searched-nothing-now",
      "En cours — deux recherches n'ont rien trouvé : ni l'une ni l'autre n'est « en vol », le décompte de l'onglet est celui de la liste",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      }],
    ["acq-closed-never-lived",
      "À traiter — S.W.A.T., clos avant d'avoir vécu ses quatre premiers échelons : « clos » seul, sans position sur l'échelle",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseClosedNeverLived(NEVER_LIVED, "files_absent");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
    ["acq-searched-nothing-follows",
      "Suivis — « L'Odyssée » dit le jour de sa prochaine recherche, jamais l'heure du prochain passage qui la saute ; « Kyma » dit l'heure du passage, sa ligne étant due à ce passage",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
      }],
    ["acq-panel-unverified-seasons",
      "Suivis — le panneau de « Silo », dont les saisons 2 et suivantes n'ont pas été vérifiées : leurs carrés sont peints et nommés « non vérifié », jamais « en attente de torrent »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__panel.produce("media", "Silo");
      }],
  ];
}
