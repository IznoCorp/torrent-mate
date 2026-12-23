// The named states of a medium whose files lie outside its count (row 754, auditor [c753c4]; § 13).
//
// « Les Histoires du Père Castor » read 1/2 in Incomplets, « 129 épisodes » on its panel and « Possédés 129 · Complétude
// 6450 % » on its sheet: the client added every held file of a season with no aired count to « Possédés ». One medium,
// one figure: what is held among what aired is the figure, and the files outside that count are said apart.
//
// « Les aventures de Tintin » is posed that way: its first season dates its first ten episodes (6 held among the 10 aired,
// and the 12th held beyond them), every other season is catalogued and dated nowhere (7 held each), and one file is
// held in a season the catalogue does not list.
import { applyState, type NamedState } from "../drive";

// The show posed: three seasons of 13 episodes, 7 held in each (the first season: 6 of the 10 aired).
const SHOW = "Les aventures de Tintin";

/** Poses the seasons read of the show, and drops what an earlier read of it cached. */
function pose(): void {
  window.__mocks?.reset();
  window.__mocks?.seasonRecovery.heldBeyondCount(SHOW);
  window.__queries?.removeQueries({ queryKey: ["/api/v1/media"] });
  applyState({ page: "lib", scen: "loaded", phase: "ready" });
}

export function oneFigureStates(): NamedState[] {
  return [
    ["media-held-beyond-count",
      "Fiche — « Les aventures de Tintin », fichiers hors décompte : Possédés 6 sur 10 diffusés (60 %), une ligne « Hors catalogue ou sans date » à 16, « non comptés (1) » sous la saison 1, « sans date de diffusion (7) » sous les saisons 2 et 3, « hors catalogue (1) » sous la saison 1988",
      () => {
        pose();
        window.__screens.mediaSheet(SHOW, window.__carriedFor(SHOW) ?? undefined);
      }],
    ["panel-held-beyond-count",
      "Panneau — « Les aventures de Tintin », fichiers hors décompte : la fraction 6/10, le même décompte à part en note, les mêmes lignes sous les saisons",
      () => {
        pose();
        window.__panel.produce("media", SHOW);
      }],
  ];
}
