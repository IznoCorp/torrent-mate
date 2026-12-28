// The named states of the machine's page, « Système ».
//
// Each entry is `[id, label, run]`: the id is what `window.__go(id)` takes and
// what the oracle's reference names, the label says the state in words, and
// `run` builds the state. The driver resets the interface before every state,
// so an entry pins only what its state means to show.
import { applyState, poseTrail, type NamedState } from "../drive";
import type { components } from "../../contract/types";
import { owed } from "../owed";
import { redraw } from "../../lib/shell-doors";

// How long a read is held back to show a section that is still waiting. Long
// enough that the state can be looked at, and it is a latency rather than a
// failure: what is drawn is « not yet », never « it broke ».
const HELD_BACK = 60000;

// How long after its screen is asked for a fold is opened: the read has to
// answer and the screen draw before there is a fold to open.
const OPEN_AFTER = 300;

type RunDetail = components["schemas"]["RunDetail"];

// The medium of a passage whose Plex check settled after it (rows 882, 904): invented, held by no seed.
const LATE_SUBJECT = "Les Grues de Marbre";

// The filed folder whose NFO names no id: invented, held by no seed.
const REFUSED_FOLDER = "Le Phare des Sables (1962)";

/**
 * Opens one passage's screen, over Système.
 *
 * THE RUN IS PICKED FROM THE LAYER'S OWN HISTORY by what the state is about —
 * a failure, a maintenance command — never by an identifier written here,
 * which would name a row the snapshot may not hold tomorrow.
 *
 * @param which Which run; the newest pipeline run when omitted.
 */
function openRun(which: (run: RunDetail) => boolean = (run) => run.kind === "pipeline"): void {
  applyState({ page: "sys", phase: "ready", fault: false });
  const run = (window.__mocks?.pipelineRuns() ?? []).find(which);
  if (run) window.__screens.run(run.runUid);
}

// ONE MACHINE SECTION WHOSE OWN READ FAILED, the others answering: the section
// says so in its place, the page stays drawn (L24 S2).
const UNAVAILABLE_READS = [
  ["services", "readServices", "Services"],
  ["disks", "readDisks", "Disques"],
  ["index", "readIndexHealth", "Index de la médiathèque"],
  ["dependencies", "readDependencies", "Dépendances"],
] as const;

/** One state per machine section, its read alone failing. */
function unavailableStates(): NamedState[] {
  return UNAVAILABLE_READS.map(([section, operation, heading]) => [
    `system-${section}-unavailable`,
    `Système — « ${heading} » n'a pas pu être lu, le reste répond`,
    () => {
      window.__mocks?.reset();
      window.__mocks?.setOperationOutcome(operation, { status: 500 });
      applyState({ page: "sys", phase: "ready", fault: false });
    },
  ]);
}

// THE PIPELINE'S STATES JOIN THIS TABLE ONE SURFACE AT A TIME. The global
// levers, the veille, the locks, the passages and a passage's detail add their
// named states here in the commit that draws the surface behind each id —
// never earlier, because `harness/states.py` fails an id that renders nothing.
export function systemStates(): NamedState[] {
  return [
    [
      "system",
      "Système — la santé de la machine",
      () => applyState({ page: "sys", phase: "ready", fault: false }),
    ],
    [
      "system-client-off",
      "Système — le client de torrents est désactivé ou non configuré : il le dit, il n'est pas « inconnu » (clientOff POSÉ)",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setClientOff(true);
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "system-outage",
      "Système — une panne (simulée)",
      () => applyState({ page: "sys", phase: "ready", fault: true }),
    ],
    [
      "system-loading",
      "Système — chargement",
      () => applyState({ page: "sys", phase: "loading", fault: false }),
    ],
    [
      "system-error",
      "Système — erreur",
      () => applyState({ page: "sys", phase: "error", fault: false }),
    ],
    ...unavailableStates(),
    [
      "levers-running",
      "Leviers — un passage en cours",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setPipelineState("running");
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "levers-queued",
      "Leviers — un levier demandé pendant une maintenance",
      () => {
        // THE LOCK IS HELD BY SOMETHING ELSE, which is the precondition the
        // clause is about: what is asked now WAITS, and is never refused.
        window.__mocks?.reset();
        window.__mocks?.setPipelineState("queued");
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "levers-error",
      "Leviers — erreur",
      () => {
        window.__mocks?.reset();
        applyState({ page: "sys", phase: "error", fault: false });
      },
    ],
    [
      "runs-list",
      "Les passages — la liste",
      () => {
        window.__mocks?.reset();
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "system-runs-late-failure",
      "Les passages — un passage réussi, puis sa vérification Plex en échec : la ligne dit les deux",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunPlexEndedAfter("failed", LATE_SUBJECT);
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "runs-empty",
      "Les passages — aucun",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setHistoryEmpty(true);
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "runs-degraded",
      "Les passages — la liste peut être incomplète",
      () => {
        // THE READ CAME BACK SHORT, which the backend says of its own failure:
        // the rows it did get are drawn, and the sentence above them says the
        // list cannot be trusted to be whole.
        window.__mocks?.reset();
        window.__mocks?.setHistoryDegraded(true);
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "watch-idle",
      "Détection des nouveautés — au repos",
      () => {
        window.__mocks?.reset();
        applyState({ page: "sys", phase: "ready", fault: false });
      },
    ],
    [
      "watch-running",
      "Détection des nouveautés — en cours",
      () => {
        // ASKED, AND STILL GOING. The run is appended `running` and the first
        // read of it finds it so — a run that ended before anyone could read it
        // would make « en cours » a state nobody reaches.
        window.__mocks?.reset();
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__watchNow?.();
      },
    ],
    [
      "watch-figures",
      "Détection des nouveautés — le résultat chiffré",
      () => {
        // AND THE NUMBERS ARRIVE BY THE STREAM, never by a clock of the
        // interface's own: the run ends, the event says so, and the read the
        // event names is the one that answers with the counts.
        window.__mocks?.reset();
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__watchNow?.();
        window.__mocks?.stream.emit("PipelineEnded", {});
      },
    ],
    [
      "watch-nothing",
      "Détection des nouveautés — rien de nouveau",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setAcquisitionQueueEmpty(true);
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__watchNow?.();
        window.__mocks?.stream.emit("PipelineEnded", {});
      },
    ],
    [
      "watch-error",
      "Détection des nouveautés — le run a échoué",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setOperationOutcome("runDetection", { status: 500 });
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__watchNow?.();
      },
    ],
    [
      "run-detail",
      "Un passage — réussi",
      () => openRun(),
    ],
    [
      "run-detail-running",
      "Un passage — encore en cours",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunInProgress(true);
        openRun();
      },
    ],
    [
      "run-detail-failed",
      "Un passage — échoué",
      () => openRun((run) => run.outcome === "error"),
    ],
    [
      "run-detail-timed-out",
      "Un passage — abandonné après l'attente du verrou (un code, des faits)",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunTimedOut(true);
        openRun((run) => run.kind === "maintenance");
      },
    ],
    [
      "run-detail-engine-refusal",
      "Un passage — refusé par la vérification Plex, le NFO du dossier ne nommant aucun identifiant : la cause est dite en français par son code, jamais la ligne anglaise du journal",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunRefusedForNfo(REFUSED_FOLDER);
        openRun((run) => run.kind === "maintenance");
      },
    ],
    [
      "run-detail-dispatch-identity-unverified",
      "Un passage — rangement ignoré faute de preuve de l'identité du dossier en place : la page dit la cause en français (le fichier NFO d'un ancien format et la fiche à re-scraper), jamais la raison anglaise du garde",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunDispatchUnverified(REFUSED_FOLDER, "old_style_nfo");
        openRun((run) => run.kind === "maintenance");
      },
    ],
    [
      "run-detail-dispatch-outside-sandbox",
      "Un passage — rangement refusé par le garde du bac à sable : la phrase claire, jamais la raison anglaise du garde",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunRefusedOutsideSandbox(true);
        openRun((run) => run.kind === "maintenance");
      },
    ],
    [
      "run-detail-ended-after-run",
      "Un passage — sa vérification Plex terminée après lui : l'étape le dit, avec son heure, et rien n'est laissé à traiter",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunPlexEndedAfter("verified", LATE_SUBJECT);
        openRun();
      },
    ],
    [
      "run-detail-late-failure",
      "Un passage réussi, puis sa vérification Plex en échec : l'issue dit les deux, avec l'heure",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunPlexEndedAfter("failed", LATE_SUBJECT);
        openRun();
      },
    ],
    [
      "run-detail-late-blocked",
      "Un passage réussi, puis sa vérification Plex bloquée après lui : l'issue dit les deux, avec l'heure",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunPlexEndedAfter("blocked", LATE_SUBJECT);
        openRun();
      },
    ],
    [
      "run-detail-log",
      "Un passage — le journal brut déplié",
      () => {
        openRun();
        // THE FOLD OPENED THE WAY A FINGER OPENS IT, once the screen is drawn:
        // a state that set `open` in the markup would be a different screen.
        owed(() => {
          document.querySelector<HTMLElement>('[data-part="run/log-toggle"]')?.click();
        }, OPEN_AFTER);
      },
    ],
    [
      "run-detail-no-log",
      "Un passage — sortie non conservée",
      () => openRun((run) => run.kind === "pipeline" && !run.outputTail && run.outcome === "success"),
    ],
    [
      "run-detail-maintenance",
      "Un passage — une commande de maintenance",
      () => openRun((run) => run.kind === "maintenance" && Boolean(run.optionsJson)),
    ],
    [
      "run-not-found",
      "Passage introuvable — un lien vers un passage que le moteur ne connaît plus",
      () => {
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__screens.run("a-run-nobody-knows");
      },
    ],
    /* WHAT WAS ASKED BY HAND and could not be done at once: waiting, running, and every way it ends. */
    [
      "system-queued-acts",
      "Système — demandes en file : en attente, en cours, faites, gardées, interrompues, refusées",
      () => {
        applyState({ page: "sys", phase: "ready", fault: false });
        window.__mocks?.poseQueuedActs([
          { uid: "act-waits", verb: "delete_library", title: "Les Animaniacs", waitReason: "behind_run" },
          { uid: "act-another", verb: "delete_library", title: "Les Animaniacs", waitReason: "behind_run", mine: false },
          { uid: "act-tunnel", verb: "discard_staged", title: LATE_SUBJECT, waitReason: "items_held" },
          { uid: "act-runs", verb: "delete_library", title: "Earl", state: "running" },
          { uid: "act-done", verb: "abandon_journey", title: "RoboCop", state: "settled", outcome: "done" },
          { uid: "act-kept", verb: "delete_library", title: "Ninja Turtles", state: "settled", outcome: "kept", reason: "disk_unreachable" },
          { uid: "act-partly", verb: "delete_library", title: "Le Phare des Sables", state: "settled", outcome: "kept",
            reason: "failed", foldersPartlyDeleted: 1 },
          { uid: "act-broken", verb: "delete_staged", title: "Les Grues de Marbre", state: "settled", outcome: "interrupted",
            reason: "internal" },
          { uid: "act-refused", verb: "delete_library", title: "La cour de récré", state: "settled", outcome: "refused",
            reason: "library.folders_changed" },
        ]);
        redraw();
      },
    ],
    [
      "nav-acquisition-over-system",
      "Navigation — À traiter ouvert par le lien de Système : Retour ramène à Système",
      () => {
        applyState({ page: "acq", acqTab: "todo", phase: "ready" });
        poseTrail(["acq", "sys", "acq"]);
      },
    ],
  ];
}
