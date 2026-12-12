// The named states of a tracker's outage (ruling A of 2026-12-10): ONE card in
// « À traiter » — « C411 injoignable — 3 recherches en attente », its cause,
// where it is settled and the auto-resume — and the media it holds in
// « En cours », the reason on their card.
//
// A DERIVATION, SHOWN AS ONE: no tracker of the layer is down, so the outage is
// posed (`poseTrackerOutage`) on three acquisitions of the dense world, and the
// backend serves it from `tracker_health` and the searches' verdicts.
import { applyState, type NamedState } from "../drive";
import { owed } from "../owed";

// The tracker, and the searches its outage holds: the dense world's cards in flight.
const TRACKER = "c411";
const HELD = ["This City Is Ours", "President Curtis", "Silo|S03"];
// How long ago it stopped answering.
const DOWN_FOR = 90;
// How long after the tab is asked for the engine sees the tracker back.
const LIFT_AFTER = 400;
// The cause the engine lifts once the tracker answers.
const CAUSE = "tracker_unreachable";

/**
 * One state: the outage posed, one of Acquisition's tabs drawn.
 *
 * @param id The state's id.
 * @param label What it shows, in words.
 * @param tab The tab drawn.
 * @param after What happens once it is drawn.
 * @returns The named state.
 */
function outage(id: string, label: string, tab: "todo" | "now", after?: () => void): NamedState {
  return [id, label, () => {
    window.__mocks?.reset();
    window.__mocks?.poseTrackerOutage(TRACKER, HELD, DOWN_FOR);
    window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
    applyState({ page: "acq", acqTab: tab, scen: "loaded", phase: "ready" });
    if (after !== undefined) owed(after, LIFT_AFTER);
  }];
}

export function outageStates(): NamedState[] {
  return [
    outage("acq-tracker-outage",
      "À traiter — C411 ne répond pas depuis 1 h 30 : UNE carte « C411 injoignable — 3 recherches en attente », sa cause, « Voir le tracker », la reprise seule",
      "todo"),
    outage("acq-tracker-outage-now",
      "En cours — les trois recherches que la panne de c411 tient restent ici, la raison sur leur carte",
      "now"),
    outage("acq-tracker-outage-lifted",
      "À traiter — c411 répond de nouveau : la carte de la panne est partie, les recherches sont reparties",
      "todo", () => window.__mocks?.liftCause(CAUSE)),
  ];
}
