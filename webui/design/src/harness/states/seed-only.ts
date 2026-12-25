// The named states of row 866: a journey the triage closes, a removed follow's sheet, a torrent kept for seeding.
//
// Each entry is `[id, label, run]`, as every states file writes them. Every medium shown is INVENTED
// (`poseInventedFlight`, `poseSeedOnlyTorrent`): no real title, poster, tracker nor figure.
import { quietWhenCancelled } from "../../lib/query-client";
import { applyState, type NamedState } from "../drive";
import { owed } from "../owed";
import { ladderOf } from "../served-ids";

// The invented films, each with its invented provider number.
const KEPT = "Glass Harbour";
const KEPT_TMDB = 9_866_001;
const NOT_OWN = "Copper Meridian";
const NOT_OWN_TMDB = 9_866_002;
const REMOVED = "Quiet Lantern";
const REMOVED_TMDB = 9_866_003;
// The invented release a refused ingest names.
const RUN_RELEASE = "Glass.Harbour.2031.MULTi.1080p.WEB-DL.H264-NOGRP";
// How long the sheet waits for the list it opens over to be drawn.
const OPEN_AFTER = 300;
// The reads a state drops, so the next draw reads what it just posed.
const READS = ["/api/v1/acquisition/to-handle", "/api/v1/staging/media", "/api/v1/acquisition/downloads"];

/** The reads dropped. */
function dropReads(): void {
  for (const address of READS) window.__queries?.removeQueries({ queryKey: [address] });
}

/**
 * The sheet of one acquisition's journey, opened the way its card's body opens it.
 *
 * @param key The acquisition's key.
 */
function openJourney(key: string): void {
  void ladderOf(key).then((id) => window.__panel.produce("ladder", id)).catch(quietWhenCancelled);
}

/**
 * « À traiter », an invented film's journey closed by the triage — its sheet open, or not.
 *
 * @param title The invented film.
 * @param tmdb Its provider number.
 * @param reason The triage's closure.
 * @param sheet Whether its sheet is open.
 */
function closedByTheTriage(title: string, tmdb: number, reason: "kept_for_seeding" | "not_own", sheet: boolean): void {
  window.__mocks?.reset();
  window.__mocks?.poseInventedFlight(title, tmdb);
  window.__mocks?.poseClosure(title, reason, null, { minutesAgo: 10 });
  dropReads();
  applyState({ page: "acq", acqTab: "todo", scen: "loaded", phase: "ready" });
  if (sheet) owed(() => openJourney(title), OPEN_AFTER);
}

// The seeded follow whose sheet shows one episode kept for seeding only, and that episode. Only its season's squares
// and the legend are captured: numbers and states, no title.
const FOLLOWED = "Silo";
const KEPT_SEASON = 3;
const KEPT_EPISODE = 7;

export function seedOnlyStates(): NamedState[] {
  return [
    ["acq-panel-kept-episode",
      "Suivis — le panneau d'une série suivie dont un épisode a été attrapé sur un torrent gardé pour le partage seul : son carré dit « Gardé pour le partage seul », jamais « en cours d'acquisition » (row 866)",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseKeptEpisode(FOLLOWED, KEPT_SEASON, KEPT_EPISODE);
        applyState({ page: "acq", acqTab: "follows", scen: "loaded", phase: "ready" });
        window.__panel.produce("media", FOLLOWED);
      }],
    ["run-detail-ingest-own-reason",
      "Un passage — l'ingestion d'un film inventé refusée sur sa propre raison, un lien symbolique : la phrase de la raison, jamais le refus générique (row 864)",
      () => {
        window.__mocks?.reset();
        window.__mocks?.setRunRefusedAtIngest(KEPT, RUN_RELEASE);
        applyState({ page: "sys", phase: "ready", fault: false });
        const run = (window.__mocks?.pipelineRuns() ?? []).find((one) => one.kind === "pipeline");
        if (run) window.__screens.run(run.runUid);
      }],
    ["acq-closure-kept-for-seeding",
      "À traiter — un film inventé gardé pour le partage seul : le parcours est clos, il ne sera pas rangé, son torrent reste en partage (row 866)",
      () => closedByTheTriage(KEPT, KEPT_TMDB, "kept_for_seeding", false)],
    ["acq-closure-kept-for-seeding-panel",
      "Le parcours du film gardé pour le partage seul : la phrase de la clôture en première ligne, chaque échelon non atteint « sans objet »",
      () => closedByTheTriage(KEPT, KEPT_TMDB, "kept_for_seeding", true)],
    ["acq-closure-not-own",
      "À traiter — un film inventé dont le torrent n'appartient plus à cette instance : le parcours est clos, il ne sera pas rangé ici",
      () => closedByTheTriage(NOT_OWN, NOT_OWN_TMDB, "not_own", false)],
    ["acq-closure-not-own-panel",
      "Le parcours du film qui n'appartient plus à cette instance : la phrase de la clôture en première ligne, chaque échelon non atteint « sans objet »",
      () => closedByTheTriage(NOT_OWN, NOT_OWN_TMDB, "not_own", true)],
    ["acq-follow-removed-panel",
      "En cours — le parcours d'un film inventé dont le suivi a été retiré : la carte garde « suivi retiré », le panneau dit que le téléchargement sera tout de même rangé",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseInventedFlight(REMOVED, REMOVED_TMDB, { requester: { name: "alex", via: "followRemoved" } });
        dropReads();
        applyState({ page: "acq", acqTab: "now", scen: "loaded", phase: "ready" });
        owed(() => openJourney(REMOVED), OPEN_AFTER);
      }],
    ["trk-torrent-seed-only",
      "Trackers → Torrents — le torrent d'un film inventé gardé pour le partage seul : sa marque le dit, jamais « cross-seed »",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseSeedOnlyTorrent(KEPT, KEPT_TMDB);
        dropReads();
        applyState({ page: "trackers", trackersTab: "torrents", trackersFilter: "", phase: "ready" });
      }],
    ["trk-torrent-seed-only-panel",
      "Le panneau du torrent gardé pour le partage seul : « Origine » dit qu'il ne sera pas rangé dans la médiathèque",
      () => {
        window.__mocks?.reset();
        window.__mocks?.poseSeedOnlyTorrent(KEPT, KEPT_TMDB);
        dropReads();
        applyState({ page: "trackers", trackersTab: "torrents", trackersFilter: "", phase: "ready" });
        owed(() => window.__panel.produce("torrent", `${String(KEPT_TMDB).padStart(40, "0")}:`), OPEN_AFTER);
      }],
  ];
}
