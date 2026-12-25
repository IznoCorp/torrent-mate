// The named state of a tunnel a crashed step stopped on a rung no pipeline step names (row 597).
//
// A DERIVATION, SHOWN AS ONE: no seeded tunnel crashed at its Plex check, so one is posed (`poseStepError`) on a
// film of the library's seeds — its poster leads to a filled-in sheet, as every poster must — and the backend
// serves the block, its token and no failed step.
import { applyState, type NamedState } from "../drive";

// The film posed and its identity at TMDB: a film of the seeds, on no card, in no follow and not in the library.
const FILM = "Fast Charlie";
const FILM_TMDB = 945937;
// The rung the check of Plex stands on, and the one the filing on the disks stands on.
const PLEX_RUNG = "verified";
const FILING_RUNG = "shelved";

// A filing a guard refused for want of proof of the identity of the folder in place (row 949), for one cause.
const unverified = (cause: string) => ({
  failedStep: "dispatch" as const,
  failedReason: { code: "step.dispatch.identity_unverified" as const, params: { name: FILM, cause } },
});

/**
 * The state of a film whose filing was refused for want of proof of an identity, for one cause.
 *
 * @param cause The cause the server names.
 * @returns The state's action.
 */
const identityUnverified = (cause: string) => () => {
  window.__mocks?.reset();
  window.__mocks?.poseStepError(FILM, FILM_TMDB, FILING_RUNG, unverified(cause));
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
  window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
  applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
};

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
    ["acq-todo-identity-old-style",
      "À traiter — « Fast Charlie », pas rangé parce que le fichier NFO du dossier déjà en place est d'un ancien format : la carte dit l'étape et la cause en quelques mots, et offre « Relancer » et « Abandonner » (la phrase entière et son chemin sont dans les panneaux et sur la page du passage)",
      identityUnverified("old_style_nfo")],
    ["acq-todo-identity-staged-no-id",
      "À traiter — « Fast Charlie », pas rangé parce que le fichier NFO du dossier à ranger n'a pas d'identifiant lisible : la carte dit l'étape et la cause en quelques mots, et offre « Relancer » et « Abandonner » (la phrase entière et « Re-scraper ce passage » sont dans les panneaux)",
      identityUnverified("staged_no_id")],
  ];
}
