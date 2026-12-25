// The named states of a dead download whose replacement the reswitch holds back (row 954), on the acquisition side:
// the card in « En vol » says since when, and the journey sheet says why.
//
// A DERIVATION, SHOWN AS ONE: no seeded download is dead, so one is posed (`poseReplacementWithheld`) on the running
// « téléchargement » rung of an INVENTED episode in flight, and the backend serves the reswitch's record on that rung.
import { quietWhenCancelled } from "../../lib/query-client";
import { applyState, type NamedState } from "../drive";
import { ladderOf } from "../served-ids";

// The invented show whose episode's download is posed dead; its journey is asked by the title.
const TITLE = "Harbor Lights";
// The record the server serves: every incomplete download stalled together, the run begun two days ago, the cause last read ten minutes ago.
const DAY = 86400;
const MINUTE = 60;

/** Poses the download dead and the in-flight read again. */
function pose(): void {
  const now = Math.floor(Date.now() / 1000);
  window.__mocks?.reset();
  window.__mocks?.poseReplacementWithheld(TITLE, { reason: "all_stalled", since: now - 2 * DAY, readAt: now - 10 * MINUTE });
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
}

export function replacementWithheldStates(): NamedState[] {
  return [
    ["acq-replacement-withheld-now",
      "En cours — un épisode INVENTÉ (Harbor Lights) dont le téléchargement est mort, son remplacement suspendu : sa carte dit depuis quand",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      }],
    ["sheet-journey-replacement-withheld",
      "Feuille de parcours — « téléchargement » dit que le remplacement est suspendu depuis quand, puis la cause constatée et sa date",
      () => {
        pose();
        applyState({ page: "acq", scen: "loaded", phase: "ready" });
        void ladderOf(TITLE).then((id) => window.__panel.produce("ladder", id)).catch(quietWhenCancelled);
      }],
  ];
}
