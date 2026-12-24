// The named states of a search every tracker answered by refusing the key (row 948).
//
// It was said only on the Trackers screen, and only once the tracker was switched off (two refusals ten minutes
// apart): « À traiter » drew a blocked card with no reason, and « Suivis » said « La dernière recherche n'a rien
// conclu », the words of an outage. The card's « cherché » and the follow now say the refusal in the same sentence,
// the tracker named; the switch-off itself stays on the Trackers screen.
//
// A DERIVATION, SHOWN AS ONE: no tracker of the layer refuses its key, so the refusal is posed
// (`poseTrackerKeyRefused`) and the backend serves it from the row's verdict and the trackers' health.
import { applyState, type NamedState } from "../drive";

// The follow posed, and the tracker that refuses the key.
const FOLLOWED = "Wicker";
const TRACKER = "Northwind";

/** Poses the refusal and reads the queue and the follows again: the pose moves what both serve. */
function pose(): void {
  window.__mocks?.reset();
  window.__mocks?.poseTrackerKeyRefused(FOLLOWED, TRACKER);
  for (const key of ["to-handle", "followed"]) {
    window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
  }
}

export function keyRefusedStates(): NamedState[] {
  return [
    ["acq-key-refused-todo",
      "À traiter — « Wicker » : la carte reste sur « cherché » et dit « Northwind refuse la clé API : remplacez-la, la recherche reprendra. »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
    ["acq-key-refused-follows",
      "Suivis — « Wicker » dit la même phrase que sa carte, jamais « La dernière recherche n'a rien conclu »",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready", filter: FOLLOWED });
      }],
  ];
}
