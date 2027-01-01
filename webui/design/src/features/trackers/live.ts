// The « Trackers » page's live rules: which events refresh which of its reads.
//
// THE RATIO AND THE OBLIGATIONS HAVE A PAGE NOW, so the events that move them
// are claimed here, each refreshing the reads it moves and nothing else — the
// bar's badge moves with them, without the page open, because the frame
// observes the same reads for it. THE CROSS-SEED'S EVENTS TOO (L17): an
// injection, a refusal, a search's outcome and a draft's move a torrent's pairs
// and its tracker's counts, and the media sheet's block that reads the same pairs (L18).
import type { LiveRule } from "../../lib/live-rule";
import { DOWNLOADS_KEY, LEDGER_KEY, MEDIA_CROSS_SEED_KEY, OBLIGATIONS_KEY, RATIO_COSTS_KEY, RATIO_KEEPER_KEY, RATIO_PASS_KEY, TRACKERS_KEY, YIELDS_KEY } from "../../lib/query-keys";

/** Every rule this feature contributes to the relay. */
export const trackersLiveRules: readonly LiveRule[] = [
  {
    types: ["DownloadStarted", "DownloadCompleted", "TorrentRemoved", "ConfigurationChanged"],
    keys: [RATIO_KEEPER_KEY],
    because: "a torrent added or removed moves the room RWK takes, and its ceiling is a setting saved on another screen",
  },
  {
    types: ["RatioPassChanged"],
    keys: [RATIO_PASS_KEY, RATIO_KEEPER_KEY, DOWNLOADS_KEY],
    because: "a pass of RWK, or a take, moves its candidates, what it took today and the torrents it holds",
  },
  {
    types: ["RunQueued", "RunSettled"],
    keys: [RATIO_PASS_KEY],
    when: (data) => data.kind === "acquisition",
    sample: { kind: "acquisition" },
    because: "« look now » and « take » are queued requests: the page says one is pending until it settles",
  },
  {
    types: ["TunnelResumed"],
    keys: [TRACKERS_KEY],
    because:
      "a block lifted because its tracker answers again (maquette-blocked "
      + "§ 1.4, demand BK2): the tracker's panel stops saying it does not answer",
  },
  {
    types: ["ConfigurationChanged"],
    keys: [TRACKERS_KEY],
    because:
      "a tracker's alert threshold, its search and its cross-seed are settings: saved on another screen, or taken up by "
      + "a service that starts, its summary says the new ones",
  },
  {
    types: ["RunSettled"],
    keys: [YIELDS_KEY],
    when: (data) => data.kind === "job",
    sample: { kind: "job" },
    because: "the obligation sweep, a scheduled job, is what reads each torrent's volumes, and it says nothing else",
  },
  {
    types: ["BrokenObligationSeen"],
    keys: [TRACKERS_KEY],
    because:
      "a broken obligation marked seen on another screen: the tracker's summary "
      + "stops counting it new",
  },
  {
    types: ["RatioMeasured"],
    keys: [TRACKERS_KEY, LEDGER_KEY],
    because:
      "a ratio measured anew is the tracker's summary moving: its ratio, its "
      + "volumes, and whether it has crossed its own alert threshold — and its "
      + "ledger, whose last day and rate rest on that reading",
  },
  {
    types: ["SeedObligationRecorded", "SeedObligationSatisfied", "SeedObligationReleased"],
    keys: [OBLIGATIONS_KEY],
    because:
      "an obligation recorded, met or released changes the mark a torrent's row "
      + "wears, and nothing the tracker's summary carries",
  },
  {
    types: ["SeedObligationBreached", "LostSeedMoved"],
    keys: [OBLIGATIONS_KEY, TRACKERS_KEY],
    because:
      "a broken obligation is marked on its row while the torrent is still "
      + "active, and kept on its tracker's summary once the torrent is gone — "
      + "both are the alert, so both are refreshed; a breach withdrawn once the "
      + "lost files are seeded again leaves both",
  },
  {
    types: ["DownloadStarted", "DownloadProgressed", "DownloadCompleted"],
    keys: [DOWNLOADS_KEY],
    because:
      "an entry added, advanced or finished is the download client's list "
      + "moving — the « Torrents » tab's rows, and which breach is still on an "
      + "active entry",
  },
  {
    types: ["DownloadsMoved"],
    keys: [DOWNLOADS_KEY],
    because:
      "the client holds a torrent it did not, whoever added it: « Trackers » said « Rien en cours » for a minute over "
      + "torrents added by hand. Said within ten seconds",
  },
  {
    types: ["GrabSucceeded"],
    keys: [RATIO_COSTS_KEY],
    because: "a release taken adds its cost to its tracker's counted downloads",
  },
  {
    types: ["TorrentRemoved"],
    keys: [DOWNLOADS_KEY, OBLIGATIONS_KEY, TRACKERS_KEY, MEDIA_CROSS_SEED_KEY],
    because:
      "an entry that left the client, by this application's gesture or outside "
      + "it, leaves the list and its medium's cross-seed block, releases what it "
      + "owed, and moves its tracker's counts and broken obligations",
  },
  {
    types: ["DownloadRates"],
    keys: [DOWNLOADS_KEY],
    because: "the rates of the entries moving bytes are read on their rows; the event that names none says they stopped",
  },
  {
    types: ["TrackerDisabled", "TrackerReenabled"],
    keys: [TRACKERS_KEY],
    because: "a tracker the engine switched off, or back on, says so on its own entry",
  },
  {
    types: ["CrossSeedExclusionChanged"],
    keys: [TRACKERS_KEY, DOWNLOADS_KEY, MEDIA_CROSS_SEED_KEY],
    because:
      "a cut, an exclusion or its undo made on another screen: the pair says "
      + "so on its origin's row and on its medium's sheet, and a cut of an "
      + "entry already gone moves its tracker's count with no removal to say it",
  },
  {
    types: ["CrossSeedInjected"],
    keys: [TRACKERS_KEY, DOWNLOADS_KEY, OBLIGATIONS_KEY, MEDIA_CROSS_SEED_KEY],
    because:
      "an injection is a pair turning « actif » on its origin's row and on its "
      + "medium's sheet, a new entry in the client, its tracker's count, and "
      + "the obligation the engine persists before it emits",
  },
  {
    types: ["CrossSeedRejected", "CrossSeedSearched", "CrossSeedDraftChanged"],
    keys: [TRACKERS_KEY, DOWNLOADS_KEY, MEDIA_CROSS_SEED_KEY],
    because:
      "a refusal, a search's outcome, or a draft saved, missing or deleted, is a pair moving on its "
      + "origin's row and on its medium's sheet — and a failure is its "
      + "tracker's count and the badge's term; a queued search is seen to end "
      + "in the same visit",
  },
];
