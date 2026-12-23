// The named state of a tunnel a crashed step stopped on a rung no pipeline step names (row 597).
//
// A DERIVATION, SHOWN AS ONE: no seeded tunnel crashed at its Plex check, so one is posed (`poseStepError`) on a
// film of the library's seeds — its poster leads to a filled-in sheet, as every poster must — and the backend
// serves the block, its token and no failed step.
import { applyState, type NamedState } from "../drive";

// The film posed and its identity at TMDB: a film of the seeds, on no card, in no follow and not in the library.
const FILM = "Fast Charlie";
const FILM_TMDB = 945937;
// The rung the check of Plex stands on.
const PLEX_RUNG = "verified";

export function stepErrorStates(): NamedState[] {
  return [
    ["acq-todo-step-error-plex",
      "À traiter — « Fast Charlie », arrêté par une étape qui a planté à la vérification Plex : la carte dit que seule une relance ou un abandon la débloque, et n'offre que cela, jamais « Résoudre → »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseStepError(FILM, FILM_TMDB, PLEX_RUNG);
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      }],
  ];
}
