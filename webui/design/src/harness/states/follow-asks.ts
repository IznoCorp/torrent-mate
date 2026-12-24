// The named states of a follow with no catalogue whose wanted rows were searched (row 633, row 631 finding 2).
//
// « Unknown Serial Killers of America » has 18 wanted rows, every one searched and nothing found, and no catalogue: its
// card in « Suivis » read « — · Non vérifié · 187 recherches » and no word of what the searches found. The founding
// rule stands (no catalogue ⇒ « Non vérifié »); the card and the panel ADD the count per outcome of the rows, a fact
// about the asks. A DERIVATION, SHOWN AS ONE: posed (`poseAskCounts`), the backend serves it from the rows.
//
// And a held season whose total is unknown (row 628): the held count, in words, never « 5/? ».
import { applyState, type NamedState } from "../drive";

// The follow posed: its rows per outcome, the searches run, and in how many days its own cadence searches again.
const FOLLOWED = "Unknown Serial Killers of America";
const ASKS = { foundNothing: 18, allFiltered: 0, inconclusive: 0, notSearched: 0 };
const SEARCHES = 187;
const NEXT = 2;
// The show the library holds with no catalogue: its seasons are held, their totals unknown.
const UNCATALOGUED = "Les aventures de Tintin";

// Row 895: a series with ten episodes aired and none held, ONE of them asked and found outside the profile. Its tile in
// the grid says the number of asks, « 1 », as the card in the list says « 1 demande » — never the ten the catalogue lacks.
const BADGED_ASKS = { foundNothing: 0, allFiltered: 1, inconclusive: 0, notSearched: 0 };

/** Poses the follow and reads the follows and the scheduler again: the pose moves what each of them serves. */
function pose(): void {
  window.__mocks?.reset();
  window.__mocks?.poseAskCounts(FOLLOWED, ASKS, SEARCHES, NEXT);
  for (const key of ["followed", "status"]) {
    window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
  }
}

export function followAsksStates(): NamedState[] {
  return [
    ["acq-follow-asks",
      "Suivis — « Unknown Serial Killers of America », sans catalogue : « Non vérifié » reste, et la carte dit « 18 demandes · rien trouvé » avec la prochaine recherche",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
      }],
    ["acq-follow-asks-badge",
      "Suivis, en grille — une série dont dix épisodes manquent et une demande attend : la pastille de sa tuile dit 1, comme « 1 demande »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseAskCounts(FOLLOWED, BADGED_ASKS, 3, NEXT, { status: "to_grab", aired: 10, owned: 0 });
        for (const key of ["followed", "status"]) {
          window.__queries?.removeQueries({ queryKey: [`/api/v1/acquisition/${key}`] });
        }
        applyState({ page: "acq", acqTab: "follows", followMode: "grid", scen: "loaded", phase: "ready" });
      }],
    ["acq-panel-follow-asks",
      "Suivis — le panneau d'« Unknown Serial Killers of America » dit les mêmes demandes et la prochaine recherche",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__panel.produce("media", FOLLOWED);
      }],
    ["media-season-unknown-total",
      "Fiche — « Les aventures de Tintin », sans catalogue : chaque saison dit ce que la médiathèque tient en toutes lettres, jamais « n/? »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.seasonRecovery.uncatalogued(UNCATALOGUED);
        window.__queries?.removeQueries({ queryKey: ["/api/v1/media"] });
        applyState({ page: "lib", scen: "loaded", phase: "ready" });
        window.__screens.mediaSheet(UNCATALOGUED, window.__carriedFor(UNCATALOGUED) ?? undefined);
      }],
  ];
}
