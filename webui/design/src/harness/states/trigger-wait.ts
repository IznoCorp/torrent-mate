// The named states of downloads waiting on the automatic trigger, off (row 403): « En cours »
// draws them apart from « En vol », each card saying why it waits, and « À traiter »'s empty
// text no longer says that what « En cours » holds advances — off by the server's
// configuration, and off by a person in Système.
//
// A DERIVATION, SHOWN AS ONE: two acquisitions of the dense world are posed downloaded and in no
// tunnel (`poseCompleteDownloads`), and the trigger is turned off by one of its two dials.
import { applyState, type NamedState } from "../drive";

// The acquisitions posed downloaded: a season's pack and a series' episode of the dense world.
const COMPLETE = ["Silo|S03", "Furious"];

/**
 * One state: the trigger off by one reason, downloads complete, one of Acquisition's tabs drawn.
 *
 * @param id The state's id.
 * @param label What it shows, in words.
 * @param tab The tab drawn.
 * @param byConfiguration Off by the server's configuration; else by a person.
 * @returns The named state.
 */
function waiting(id: string, label: string, tab: "todo" | "now", byConfiguration: boolean): NamedState {
  return [id, label, () => {
    window.__mocks?.reset();
    // NOTHING ELSE BLOCKED: « À traiter » is empty, and its empty text is what the state shows.
    window.__mocks?.clearBlocked();
    window.__mocks?.poseCompleteDownloads(COMPLETE);
    if (byConfiguration) window.__mocks?.setWatcherConfigured(false);
    else window.__mocks?.setWatcherEnabled(false);
    window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
    window.__queries?.removeQueries({ queryKey: ["/api/v1/pipeline/status"] });
    applyState({ page: "acq", acqTab: tab, scen: "loaded", phase: "ready" });
  }];
}

export function triggerWaitStates(): NamedState[] {
  return [
    waiting("acq-now-trigger-config-off",
      "En cours — deux téléchargements terminés attendent le traitement automatique, coupé par la configuration du serveur",
      "now", true),
    waiting("acq-now-trigger-off",
      "En cours — deux téléchargements terminés attendent le traitement automatique, désactivé dans Système",
      "now", false),
    waiting("acq-todo-trigger-config-off",
      "À traiter — rien de bloqué ; deux téléchargements terminés attendent dans « En cours » le traitement automatique, coupé par la configuration",
      "todo", true),
    waiting("acq-todo-trigger-off",
      "À traiter — rien de bloqué ; deux téléchargements terminés attendent dans « En cours » le traitement automatique, désactivé dans Système",
      "todo", false),
  ];
}
