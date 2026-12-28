// The named states of a copy onto a disk, read while it runs: on its card in « En cours », on its journey sheet, on
// the run's page and in Système's list of runs.
//
// A DERIVATION, SHOWN AS ONE: the seeds are a snapshot in which nothing is being copied, so INVENTED films are posed
// (`poseFiling`, `poseRunFiling`), one per thing a copy can be doing.
import { quietWhenCancelled } from "../../lib/query-client";
import type { components } from "../../contract/types";
import { applyState, type NamedState } from "../drive";
import { ladderOf } from "../served-ids";

type Filing = components["schemas"]["FilingProgress"];

const GIB = 1024 ** 3;
const MINUTE = 60;
// The film whose copy moves on, and the run that files it with others: both invented, held by no seed.
const COPYING = "The Salt Orchard";
const RUN = "run-filing";

/** A copy that moves on, its time left founded. */
function copying(): Filing {
  const now = Math.floor(Date.now() / 1000);
  return {
    item: `${COPYING} (2024)`, disk: "Disk1", folder: `movies/${COPYING} (2024)`, state: "copying",
    since: now - 6 * MINUTE, bytesDone: 5.2 * GIB, bytesTotal: 12.4 * GIB, etaSeconds: 8 * MINUTE,
  };
}

/** Poses the five things a copy can be doing, one film each, and the queue read again. */
function pose(): void {
  const now = Math.floor(Date.now() / 1000);
  window.__mocks?.reset();
  const elsewhere = { disk: "Disk2", folder: "movies" };
  window.__mocks?.poseFiling("The Glass Ferry", {
    ...copying(), ...elsewhere, state: "finishing", bytesDone: 8.1 * GIB, bytesTotal: 8.1 * GIB, etaSeconds: null });
  window.__mocks?.poseFiling("A Quiet Quarry", {
    ...copying(), state: "waiting", bytesDone: 0, bytesTotal: 6.3 * GIB, etaSeconds: null, position: 2, queueLength: 2 });
  window.__mocks?.poseFiling("Winter Ledger", {
    ...copying(), ...elsewhere, state: "stalled", since: now - 4 * MINUTE, bytesDone: 2.7 * GIB, etaSeconds: null });
  window.__mocks?.poseFiling("Paper Lighthouse", {
    ...copying(), ...elsewhere, bytesDone: 0.4 * GIB, bytesTotal: 9.6 * GIB, etaSeconds: null });
  window.__mocks?.poseFiling(COPYING, copying());
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
}

/** Poses the run that is copying the third of its twelve media, and the history read again. */
function poseRun(): void {
  window.__mocks?.reset();
  window.__mocks?.poseRunFiling(RUN, new Date(Date.now() - 14 * MINUTE * 1000).toISOString(),
    { ...copying(), position: 3, queueLength: 12 });
  window.__queries?.removeQueries({ queryKey: ["/api/v1/pipeline/history"] });
}

/** The states, in the order they are listed. */
export function filingStates(): NamedState[] {
  return [
    ["acq-filing-now",
      "En cours — des films INVENTÉS pendant leur copie sur un disque : elle avance, commence, n'avance plus, attend son tour, se termine",
      () => {
        pose();
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      }],
    ["sheet-journey-filing",
      "Feuille de parcours — « rangé » dit les octets copiés, le temps restant et le dossier de destination pendant la copie",
      () => {
        pose();
        applyState({ page: "acq", scen: "loaded", phase: "ready" });
        void ladderOf(COPYING).then((id) => window.__panel.produce("ladder", id)).catch(quietWhenCancelled);
      }],
    ["system-runs-filing",
      "Système — le passage en cours dit ce qu'il copie, vers quel disque et où il en est",
      () => {
        poseRun();
        applyState({ page: "sys", phase: "ready", fault: false });
      }],
    ["run-detail-filing",
      "Un passage en cours — l'étape de rangement montre la copie : sa barre, ses octets, son rang et sa destination",
      () => {
        poseRun();
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__screens.run(RUN);
      }],
  ];
}
