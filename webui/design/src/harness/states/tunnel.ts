// The named states of the acquisition tunnel: what a card is waiting on, and
// the candidates screen it opens.
//
// Each entry is `[id, label, run]`: the id is what `window.__go(id)` takes and
// what the oracle's reference names, the label says the state in words, and
// `run` builds the state. The driver resets the interface before every state,
// so an entry pins only what its state means to show.
import { quietWhenCancelled } from "../../lib/query-client";
import { applyState, onLeave, type NamedState } from "../drive";
import { openAbandonConfirm } from "../../features/acquisition/abandon-verb";
import { openNotMediaChoice } from "../../features/acquisition/not-media-verb";
import { openDeleteConfirm } from "../../features/acquisition/delete-set-aside-verb";
import { forgetOwed, owed } from "../owed";
import { ladderOf, servedCardOf } from "../served-ids";

/**
 * Opens a confirmation the way a tap on a card's act does: with the staged medium that card serves
 * (row 106), read off the served card — the act carries its card's `mediaId`, never a title.
 *
 * @param title The card's title.
 * @param open The confirmation, given the card's `mediaId`.
 */
function confirmOnCard(title: string, open: (title: string, mediaId: string | null) => void): void {
  void servedCardOf(title).then((card) => open(title, card?.mediaId ?? null)).catch(quietWhenCancelled);
}

// How long after « À traiter » is asked for its fold is opened: the read has to
// answer and the tab draw before there is a fold to open.
const OPEN_AFTER = 300;

/**
 * « Corriger » tapped on a journey sheet's decision block, the way a finger taps
 * it: the sheet drawn first, the act once it is there.
 *
 * @param subject The medium whose identification is corrected.
 */
function correctFromJourney(subject: string): void {
  window.__mocks?.placeAtPlexCheck(subject);
  // THE WORLD WHOSE STAGING SERVES ITS FOLDER: the journey is read by the key its card serves (K4b-G1).
  applyState({ page: "acq", scen: "loaded", phase: "ready" });
  void ladderOf(subject).then((id) => window.__panel.produce("ladder", id)).catch(quietWhenCancelled);
  // STOPPED WHEN THE NEXT STATE IS DRIVEN: a tap that fires after it lands on
  // the next state's own « Corriger », which is an act on a decision it never asked for.
  const tap = owed(() => {
    document.querySelector<HTMLElement>('#sheet [data-part="decision/correct"]')?.click();
  }, CORRECT_AFTER);
  onLeave(() => forgetOwed(tap));
}

// How long after its sheet is asked for « Corriger » is tapped: the sheet has to
// enter and its decision block draw.
const CORRECT_AFTER = 700;

// The settled folder « Plex found nothing » is posed on, and the title it held.
const NOTHING_FOUND_FOLDER = "Star Trek: Strange New Worlds (2022)";
const NOTHING_FOUND_TITLE = "Star Trek: Strange New Worlds";

/**
 * Poses Plex showing no item for the settled folder, and drops the answers read before it.
 *
 * A DERIVATION, SHOWN AS ONE: no seeded row waits on a folder Plex never found.
 */
function poseNothingFound(): void {
  window.__mocks?.posePlexNotFound(NOTHING_FOUND_FOLDER, NOTHING_FOUND_TITLE);
  window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
  window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
}

export function tunnelStates(): NamedState[] {
  return [
    [
      "acq-resolution-enqueued",
      "« Corriger » — le moteur l'avait identifié seul : la décision créée, ses candidats",
      () => {
        window.__mocks?.reset();
        correctFromJourney("Furious");
      },
    ],
    [
      "acq-resolution-enqueue-failed",
      "« Corriger » — l'envoi en arbitrage refusé, sa raison dite",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setOperationOutcome("enqueueForResolution", { status: 409 });
        correctFromJourney("Furious");
      },
    ],
    [
      "acq-resolution-none",
      "À traiter — résolution, aucun candidat",
      () => {
        applyState({ page: "acq", acqTab: "todo", phase: "ready", pipe: "idle" });
        window.__screens.resolution();
      },
    ],
    [
      "acq-resolution-tie",
      "À traiter — résolution, candidats à égalité",
      () => {
        applyState({
          page: "acq",
          acqTab: "todo",
          scen: "loaded",
          phase: "ready",
          pipe: "idle",
        });
        window.__screens.resolution("Lucky");
      },
    ],
    [
      "acq-card-rungs",
      "Carte — l'échelle de ce qui est en vol (crans atteints par des lignes réelles)",
      () =>
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" }),
    ],
    [
      "acq-card-blocked",
      "Carte — arrêtée sur « identifié », sa raison en entier",
      () =>
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" }),
    ],
    [
      "acq-card-no-identity",
      "Carte — un dossier sans identité",
      () =>
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" }),
    ],
    [
      "acq-card-waiting",
      "Carte — en file derrière une maintenance",
      () =>
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready", pipe: "queued" }),
    ],
    [
      "acq-card-requester",
      "Carte — ajouté par Camille, dans qBittorrent",
      () =>
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" }),
    ],
    [
      "acq-todo-empty",
      "À traiter — rien n'attend votre main",
      () => {
        window.__mocks?.clearBlocked();
        // THE RESET ALREADY ASKED FOR THE QUEUE, before the layer was emptied:
        // the answer it holds is dropped, so the page asks again.
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
      },
    ],
    [
      "acq-todo-loaded",
      "À traiter — chargé",
      () =>
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" }),
    ],
    // THE DENSE WORLD'S « À TRAITER »: the folders the Arrivées page drew in
    // it — Backrooms, S.W.A.T. — whose readers begin here
    // since the page died. The real world's holds only one of the staging's.
    [
      "acq-todo-dense",
      "À traiter — chargé, monde dense",
      () =>
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" }),
    ],
    [
      "acq-todo-loading",
      "À traiter — chargement",
      () => applyState({ page: "acq", acqTab: "todo", phase: "loading" }),
    ],
    [
      "acq-todo-error",
      "À traiter — erreur",
      () => applyState({ page: "acq", acqTab: "todo", phase: "error" }),
    ],
    [
      "acq-card-set-aside",
      "À traiter — une carte mise de côté, « Mis de côté » déplié",
      () => {
        // A REAL BLOCKED ROW, set aside the way « Laisser tel quel » sets it:
        // the tie on « Lucky » is a real pending decision.
        window.__mocks?.setAside("Lucky");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        // THE FOLD OPENED THE WAY A FINGER OPENS IT, once the tab is drawn.
        owed(() => {
          document.querySelector<HTMLElement>('[data-part="section/set-aside"] summary')?.click();
        }, OPEN_AFTER);
      },
    ],
    [
      "acq-resolution-not-media",
      "À traiter — « Ce n'est pas un média », le choix des destinations",
      () => {
        // A FOLDER THE SORT TYPED AS A MEDIUM that no provider identifies, in
        // the dense world's stuck list.
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
        // THE CHOICE ALONE, OPENED AT ONCE and over the tab. ITS BACKDROP IS
        // NOT THE PRODUCT'S: in the product the choice opens over the
        // candidates screen, but that screen arrives through a view transition
        // whose commit closes any panel opened with it, so drawing the two
        // together here is a race whichever comes first. The product's path is
        // walked by finger in R228. Its read is in flight when the state
        // returns, so a measurement waits for the read, then for the panel's
        // own animation.
        confirmOnCard("Backrooms.2026.MULTi.2160p.WEB-DL", (_title, mediaId) =>
          openNotMediaChoice("Backrooms.2026.MULTi.2160p.WEB-DL", mediaId));
      },
    ],
    [
      "acq-follows-film-at-plex-check",
      "Suivis — un film suivi à un événement de « vérifié dans Plex » (dérivé de la ligne réelle de Wicker)",
      () => {
        // A DERIVATION, SHOWN AS ONE (RULINGS 14): Wicker is the one followed
        // film in a live list, « à récupérer »; its ladder is laid here one
        // event away from the last rung, which no real row reaches today.
        window.__mocks?.placeAtPlexCheck("Wicker");
        applyState({ page: "acq", acqTab: "follows", scen: "real", phase: "ready" });
      },
    ],
    [
      "acq-abandon-confirm",
      "À traiter — confirmation avant d'abandonner",
      () => {
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        confirmOnCard("Top Chef Le Concours Parallèle (2026)", openAbandonConfirm);
      },
    ],
    [
      "acq-card-plex-disagrees",
      "À traiter — un match Plex en DÉSACCORD, POSÉ sur Star Trek (le back-end comparera le vrai match de Plex à l'identité tenue — RULINGS 24)",
      () => {
        // A DERIVATION, SHOWN AS ONE (RULINGS 24): Star Trek's real row agrees
        // with Plex, so the disagreement is posed on another real series of
        // the franchise.
        window.__mocks?.poseDisagreement("Star Trek: Strange New Worlds (2022)", {
          title: "Star Trek: Discovery",
          ids: { tvdb: 328711, tmdb: 67198, imdb: "tt5171438" },
        });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
      },
    ],
    [
      "acq-card-plex-not-found",
      "À traiter — Plex ne montre AUCUN élément pour le dossier rangé, POSÉ sur Star Trek (le back-end le servira après l'attente — `PlexMatch.found` faux)",
      () => {
        poseNothingFound();
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
      },
    ],
    [
      "acq-resolution-plex-not-found",
      "Résolution — Plex ne montre aucun élément : le titre cherché, « Corriger », « Revérifier » et « Abandonner », POSÉ sur Star Trek",
      () => {
        poseNothingFound();
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        window.__screens.resolution(NOTHING_FOUND_FOLDER);
      },
    ],
    [
      "acq-card-identity-unknown",
      "En cours — une arrivée en vol dont l'identité n'est pas encore connue, POSÉE sur Conclave (le back-end lira le rung « identifié » en cours)",
      () => {
        // A DERIVATION, SHOWN AS ONE: every seeded arrival in flight is
        // identified, so « not known yet » is posed on a real one.
        window.__mocks?.poseUnknownIdentity("Conclave");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      },
    ],
    [
      "acq-card-dropped-by-hand",
      "En cours — une release déposée à la main, sans identité ni genre, POSÉE sur Conclave (le serveur v1 sert `kind: null` : rien ne le dit)",
      () => {
        // A DERIVATION, SHOWN AS ONE: the real world's folder dropped by hand is a card with no
        // poster, no sub-line and no kind, which no seeded arrival is (row 147).
        window.__mocks?.reset();
        window.__mocks?.poseDroppedByHand("Conclave", "Pluto.FRENCH.DVDRip.XviD-TMDEV");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      },
    ],
    [
      "acq-now-direct-arrived",
      "En cours — un ajout direct ARRIVÉ, une série que personne ne suit, POSÉ sur Les Zinzins de l'Espace (le back-end lira la fin du téléchargement)",
      () => {
        // A DERIVATION, SHOWN AS ONE: the series a direct add is downloading is
        // read in « Torrents » until it arrives, so its arrival is posed on it.
        window.__mocks?.reset();
        window.__mocks?.poseArrived("Les Zinzins de l'Espace");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
      },
    ],
    [
      "acq-card-follow-error",
      "À traiter — une erreur de tunnel sur la carte d'un SUIVI, POSÉE sur Furious (le back-end lira l'étape en échec du suivi — RULINGS 26)",
      () => {
        // A DERIVATION, SHOWN AS ONE (RULINGS 26): no seeded row of a follow
        // stops on an error, so one is posed on a real follow in flight.
        window.__mocks?.poseTunnelError("Furious", "scrape");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        window.__queries?.removeQueries({ queryKey: ["/api/v1/staging/media"] });
        applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
      },
    ],
    [
      "acq-delete-keeps-files",
      "Mis de côté — « Supprimer » : le torrent garde ses fichiers (cas POSÉ sur Lucky, que le back-end lira dans qBittorrent au geste — RULINGS 22)",
      () => {
        // A DERIVATION, SHOWN AS ONE (RULINGS 22): no fixture records a staged
        // folder's torrent, so « keeps its files » is posed on a real row that
        // arrived by torrent.
        window.__mocks?.setAside("Lucky");
        window.__mocks?.poseKeepsItsFiles("Lucky");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        confirmOnCard("Lucky", openDeleteConfirm);
      },
    ],
    [
      "acq-delete-only-copy",
      "Mis de côté — « Supprimer » : le seul exemplaire (un dossier déposé à la main, aucun torrent)",
      () => {
        window.__mocks?.setAside("Top Chef Le Concours Parallèle (2026)");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        confirmOnCard("Top Chef Le Concours Parallèle (2026)", openDeleteConfirm);
      },
    ],
    [
      "acq-delete-unknown",
      "Mis de côté — « Supprimer » : qBittorrent muet, traité comme le seul exemplaire",
      () => {
        window.__mocks?.setAside("Lucky");
        window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        applyState({ page: "acq", acqTab: "todo", scen: "real", phase: "ready" });
        confirmOnCard("Lucky", openDeleteConfirm);
      },
    ],
  ];
}
