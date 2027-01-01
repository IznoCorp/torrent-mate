// What a live rule IS — the type, and nothing that uses it.
//
// IT LIVES HERE BECAUSE OF INVARIANT 8, and the cycle was real rather than
// theoretical. The type was declared in `app/live-updates.ts`, which imports
// each feature's table; each feature's table imported the type back, and
// `check-frontend-boundaries.py` printed the loop:
//
//     app/live-updates.ts → features/system/live.ts → app/live-updates.ts
//
// A cycle makes every OTHER dependency rule unenforceable, because the cycle IS
// the violation. A type has no reason to sit with its consumer: `lib/` is where
// the application's shape lives, and « what a rule looks like » is shape.
//
// A TYPE IMPORT IS AN IMPORT. `import type` erases at build time and the module
// graph is unchanged as far as the guard — and a reader — is concerned.

/**
 * One rule: the events that refresh a set of query keys.
 *
 * A KEY IS A PREFIX into the cache, and its width is a decision. One element
 * too short covers siblings nobody listed — it compiles, its types agree, and
 * nothing but a measurement against the cache tells the difference. The unit
 * tests of `app/live-updates.test.ts` read what each event refreshes.
 */
export type LiveRule = {
  /** The event types, spelled as the backend's own class names. */
  types: readonly string[];
  /** What to invalidate, each a prefix. */
  readonly keys: readonly (readonly unknown[])[];
  /**
   * Which of those events this rule is about, when the type is not enough.
   *
   * A RULE WITHOUT ONE FIRES ON EVERY EVENT OF ITS TYPE, and some types are
   * not a state change at all — `ItemProgressed` fires once per item per step
   * across nine steps, which for a sixty-item run is some five hundred and
   * forty. Pointed at a list with no predicate, that is a refetch every
   * round-trip for the length of a run: a poll wearing an event's clothes, and
   * the third clause of this lot read backwards, since a `setInterval` any grep
   * can find would at least be visible.
   *
   * The payload is the event's own `data`, as the server serialised it.
   */
  when?: (data: Record<string, unknown>) => boolean;
  /**
   * What an event this rule IS about looks like.
   *
   * REQUIRED WHEREVER `when` IS, and declared beside it so the two cannot
   * drift. A predicate with no example is untestable: a rule is driven by
   * emitting an event of its type, and against an empty payload a predicate
   * refuses — so the rule would read as « declared and nothing moved » and the
   * measurement would be about the test rather than the map. The example is
   * the smallest payload the predicate accepts.
   */
  sample?: Record<string, string | boolean>;
  /** The least time between two reads of each of these keys, the last event always read; `LIVE_EVERY_MS` by default. */
  everyMs?: number;
  /**
   * What was read before the event may no longer be drawn: a right moved, and the answers held name what it hid. The
   * reads no surface draws are forgotten, the drawn ones asked again, and the open panel is asked whether it stands.
   */
  forgets?: true;
  /** Why these events refresh these keys, in one line, for the next reader. */
  because: string;
};

/**
 * The least time between two reads of what costs more than a queue: a scrolled listing reads every page it holds again,
 * and a sheet its medium's folders. A filing tells the index in three steps, each with its event. TWO SECONDS, what two
 * screens may differ by at most: at ten, a film filed after another was missing from an open library (dev, 2026-12-31).
 */
export const LIBRARY_EVERY_MS = 2_000;

/**
 * The least time between two reads of the disks' room and of the index's own counts, drawn on « Système » alone: each
 * reading asks every disk.
 */
export const DISKS_EVERY_MS = 10_000;

/**
 * The least time between two reads of a show's figures: several media filed at once say it several times a second. The
 * first event is read at once, and the last one always.
 */
export const FIGURES_EVERY_MS = 2_000;

/**
 * The least time between two reads of any key: a medium being filed says a dozen things a second, and each one asked the
 * queue, the follows and the dependencies again. The first event is read at once, and the last one always.
 */
export const LIVE_EVERY_MS = 1_000;

/**
 * WHAT MOVES A SHOW'S FIGURES, held, on its way, missing (`lib/season-standing.ts`), said once: the follows,
 * « Incomplets » and the seasons read of a sheet each say them, and three lists of events written apart had them say
 * two counts of one season.
 *
 * Not `ItemDispatched`, which comes 0.3 to 0.6 s BEFORE the index holds the episodes: the list was read then, and kept
 * the former count (preprod, 2026-12-30). Nor `ItemProgressed`, one per item and step.
 *
 * @param key The read that says the figures, a prefix.
 * @returns Its rules.
 */
export function showFiguresRules(key: readonly unknown[]): readonly LiveRule[] {
  return [
    {
      types: ["GrabSucceeded", "GrabFailed", "GrabReswitched", "TorrentRemoved",
              "TunnelQueued", "TunnelProgressed", "TunnelClosed", "TunnelDone",
              "WantedEnqueued", "SeasonAbsorbedEpisodes",
              "SeasonEscalatedAfterEpisodeFailures", "SeasonFellBackToEpisodes",
              "FilmAcquired",
              "LibraryScanCompleted", "LibraryEpisodesCorrected", "BackfillCompleted", "LibraryItemsDeleted"],
      keys: [key],
      everyMs: FIGURES_EVERY_MS,
      because:
        "a season asked, a release taken or a journey opened puts episodes on their way, its sort says which, its end, "
        + "a torrent removed takes them off, and the index told is the moment the library counts them",
    },
    {
      // A PERSON'S GESTURE COMES ALONE, and the other screens open show it at once: behind the filing's 2 s a follow
      // reached them 2.8 to 3 s late. At `LIVE_EVERY_MS`, which a search pass saying each season keeps under too.
      types: ["SeriesFollowed", "SeriesUnfollowed", "AcquisitionChanged", "WantedAbandoned"],
      keys: [key],
      because:
        "a follow taken or left, paused or resumed, an ask given up: a figure moves, or the follow itself, and the "
        + "list is not held behind the filing's spacing",
    },
    {
      types: ["RunSettled"],
      keys: [key],
      everyMs: FIGURES_EVERY_MS,
      when: (data) => data.kind === "acquisition" || data.kind === "rescrape" || data.kind === "maintenance",
      sample: { kind: "acquisition" },
      because:
        "a search that found nothing gives the season back as missing, a detection says what is wanted, and a rescrape "
        + "or a maintenance command wrote the index: the run that ends says it, and nothing else does",
    },
    {
      types: ["RunQueued", "RunAdmitted"],
      keys: [key],
      everyMs: FIGURES_EVERY_MS,
      when: (data) => data.kind === "acquisition",
      sample: { kind: "acquisition" },
      because:
        "a search asked again puts the episodes it looks for back among those asked, and withdraws « Récupérer la saison » " // french-ok: the act's name
        + "on every screen left open, another account's included",
    },
    {
      types: ["DownloadsMoved"],
      keys: [key],
      everyMs: FIGURES_EVERY_MS,
      // A DOWNLOAD MOVES EVERY TEN SECONDS, and its percents change no figure.
      when: (data) => data.coming === true,
      sample: { coming: true },
      because:
        "a torrent removed from the client brings its episodes no more, and one back in it brings them again: the "
        + "engine's own word (`TorrentRemoved`) comes half an hour later",
    },
  ];
}
