// The named states of a search whose releases all failed the quality profile (rows 615, 616).
//
// A follow searched with releases found and every one rejected by his profile is NOT a search that found nothing:
// its Suivis card says the releases exist, its card in « À traiter » stays (only he lifts it) standing on « cherché »
// with the cause in words, and its door opens the quality profile — never the identification
// of a folder that does not exist.
//
// A DERIVATION, SHOWN AS ONE: no search of the layer concluded, so it is posed (`poseSearchFiltered`) and the backend
// serves it from the row's verdict.
import { applyState, type NamedState } from "../drive";

// The follow posed, in how many days its own cadence searches it again, and what it is next to on the list.
const FOLLOWED = "Spider-Man : Brand New Day";
const NEXT = 4;

// A follow whose search found nothing, posed beside it where a state needs the scheduler's next fire served.
const SEARCHED_NOTHING = "L'Odyssée";
const SEARCHED_NOTHING_NEXT = 7;

/**
 * Poses the search and reads the queue, the follows and the scheduler again: the pose moves what each of them serves.
 *
 * @param scheduled Whether a next fire is served too: the layer schedules one where a search found nothing.
 */
function pose(scheduled = false): void {
  window.__mocks?.reset();
  window.__mocks?.poseSearchFiltered(FOLLOWED, NEXT);
  if (scheduled) window.__mocks?.poseSearchedNothing(SEARCHED_NOTHING, SEARCHED_NOTHING_NEXT);
  for (const key of ["to-handle", "followed", "status"]) {
    window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
  }
}

export function searchFilteredStates(): NamedState[] {
  return [
    ["acq-search-filtered-todo",
      "À traiter — « Spider-Man : Brand New Day » : des releases existent, aucune ne passe le profil ; la carte reste sur « cherché », sa porte ouvre le profil de qualité",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
    ["acq-search-filtered-todo-scheduled",
      "À traiter — la même carte quand une recherche est planifiée : elle dit le jour de sa prochaine recherche ; sans planification (`acq-search-filtered-todo`) elle n'en promet aucune",
      () => {
        pose(true);
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
    ["acq-search-filtered-follows",
      "Suivis — « Spider-Man : Brand New Day » dit qu'aucune release ne passe le profil, les autres suivis en attente disent « rien trouvé » ; l'en-tête dit l'arrêt de la recherche automatique ; aucun « 0 recherche »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
      }],
  ];
}
