// The named states of the rehearsal's second reading (row 786): each a screen that said two things about one fact.
//
// 1. A followed show the library holds nothing of, whose seasons read lists no season while its sheet lists the
//    provider's catalogue: the follow panel said « le catalogue n'a pas encore été récupéré » beside a sheet that
//    said how many seasons the catalogue holds. Both now say the catalogue the sheet serves, in the same words.
// 2. A quality page whose search stored no candidate: « 0 sur 0 » read as a count of something.
// 3. « Incomplets » under a search that matches nothing: the count above the list said the lens' total.
// 4. The « ⋮ » sheet of a detection that is off: it said « se fait automatiquement » above « désactivée ».
// 5. Découvrir with no recommendation source: each cause in the words Réglages uses.
// 6. A sheet whose cast is longer than one row: on a desktop the row was cut at the column's edge.
//
// EACH IS A DERIVATION, SHOWN AS ONE: the layer's seeds hold none of these, so each is posed and the backend serves
// the fact it stands for.
import { schedulersQuery, suggestionsQuery } from "../../features/acquisition/queries";
import { quietWhenCancelled } from "../../lib/query-client";
import { applyState, type NamedState } from "../drive";

// The followed show the library holds nothing of: its sheet lists four seasons, its seasons read is posed empty.
const NOT_HELD = "Ted Lasso";
// The follow whose search stored no candidate, and in how many days its own cadence searches it again.
const NO_CANDIDATE = "Spider-Man : Brand New Day";
const NEXT = 4;
// A search no incomplete show answers.
const MATCHES_NOTHING = "zzzz";
// The held show whose sheet is posed with a long cast.
const LONG_CAST = "Silo (2023)";
// The scheduled job that runs the detection, as the contract names it.
const DETECTION_JOB = "follow-detect";

/** Poses the show's seasons read with no catalogue, and drops what was read of it and of the follows. */
function poseNotHeld(): void {
  window.__mocks?.reset();
  window.__mocks?.seasonRecovery.uncatalogued(NOT_HELD);
  for (const key of ["/api/v1/media", "/api/v1/acquisition/followed"]) window.__queries?.removeQueries({ queryKey: [key] });
}

export function secondReadingStates(): NamedState[] {
  return [
    ["acq-panel-catalogue-known",
      "Suivis — le panneau de « Ted Lasso », non possédée et sans saison lue : il dit le catalogue que sa fiche connaît, jamais « pas encore été récupéré »",
      () => {
        poseNotHeld();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__panel.produce("media", NOT_HELD);
      }],
    ["mediasheet-catalogue-not-held",
      "Fiche — « Ted Lasso », non possédée : « Catalogue connu » sans les épisodes spéciaux, et chaque saison dit ses épisodes listés, jamais « ? ép. »",
      () => {
        poseNotHeld();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__screens.mediaSheet(NOT_HELD, window.__carriedFor(NOT_HELD) ?? undefined);
      }],
    ["screen-profile-no-candidate",
      "Écran — profil de qualité d'un suivi dont la recherche n'a retenu aucun candidat : « aucun candidat listé », jamais « 0 sur 0 »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseSearchFiltered(NO_CANDIDATE, NEXT);
        for (const key of ["to-handle", "followed", "status", "releases"]) {
          window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
        }
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__screens.profile(NO_CANDIDATE);
      }],
    ["lib-incomplete-search-empty",
      "Médiathèque · Incomplets — une recherche sans résultat : le compte au-dessus de la liste dit ce qu'elle montre, zéro",
      () => applyState({ page: "lib", libLens: "inc", q: MATCHES_NOTHING, phase: "ready" })],
    ["sheet-more-detection-off",
      "Feuille « ⋮ » — détection désactivée : elle ne dit plus qu'elle se fait automatiquement",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseSchedulerJobOff(DETECTION_JOB);
        applyState({ page: "acq", phase: "ready" });
        // THE SHEET IS OPENED ONCE THE POSED READ IS HELD, as it is on a page that has loaded: the sheet draws what the
        // cache holds when it opens, and the read held from the seed says the detection on.
        window.__queries?.removeQueries({ queryKey: schedulersQuery.queryKey });
        void window.__queries?.fetchQuery(schedulersQuery).then(() => window.__panel.produce("more")).catch(quietWhenCancelled);
      }],
    ["mediasheet-long-cast",
      "Fiche — une distribution plus longue qu'une ligne : sur un bureau elle passe à la ligne, sur un téléphone elle défile",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseLongCast(LONG_CAST);
        window.__queries?.removeQueries({ queryKey: ["/api/v1/media"] });
        applyState({ page: "lib", phase: "ready" });
        window.__screens.mediaSheet(LONG_CAST, window.__carriedFor(LONG_CAST) ?? undefined);
      }],
    ["discover-no-source",
      "Découvrir — aucune source de recommandations : chaque fournisseur et ce qui lui manque",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseNoSuggestionSource();
        window.__queries?.removeQueries({ queryKey: suggestionsQuery.queryKey });
        applyState({ page: "discover", phase: "ready" });
      }],
  ];
}
