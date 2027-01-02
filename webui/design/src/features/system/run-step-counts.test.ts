// A step's counters are said in words, never by the engine's own key (« unverified : 3 », « skipped : 2 »).
//
// WHAT MAKES THIS NON-VACUOUS. The list below is what the engine records, read from its code: the acquisition
// passes (`app/supervisor/acquisition_execution.py`), the jobs (`app/jobs/*`), the rescrape and the requeue. Each
// key is drawn through the run's page in both languages, and the raw key must not be what comes out.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import "../../i18n";
import { speak } from "../../i18n";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import type { Schemas } from "../../lib/contract-schemas";
import { StepRow } from "./run-screen";

/** Every counter a step records, by what records it. */
const RECORDED = {
  detect: ["detected", "enqueued", "skipped_owned", "skipped_dup", "skipped_covered", "resurrected", "closed_owned",
    "ownership_unknown", "skipped_partial", "skipped_set_aside", "follows_ended"],
  search: ["available", "waiting", "waiting_tried", "waiting_removed", "unverified", "abandoned", "skipped", "absorbed", "closed_owned", "fell_back_to_episodes",
    "unverified_no_seeders", "unverified_key_refused", "unverified_not_asked", "unverified_silent", "unverified_partly",
    "unverified_failed"],
  grab: ["grabbed", "retried", "abandoned", "skipped", "absorbed", "closed_owned", "requeued_missing", "confirmed_grabbed",
    "fell_back_to_episodes"],
  "health-check": ["anomalies"],
  "backfill-ids": ["items_scanned", "items_updated", "items_skipped", "items_failed", "ids_added_count", "ratings_added_count"],
  "seed-sweep": ["open", "satisfied", "marked_absent", "released", "backfilled", "written_absent", "backfill_skipped",
    "backfill_error", "files_unknown"],
  "seed-purge": ["kept", "purged"],
  catalogue: ["refreshed", "failed", "skipped", "remaining"],
  suggestions: ["asked", "failed", "stored", "remaining", "fresh", "details_remaining",
    "synopses_stored", "synopses_remaining"],
  "cross-seed-sweep": ["asked"],
  "owed-retry": ["found", "tried", "obtained", "still_owed", "plex_told_again", "plex_still_lists", "plex_disks_unread",
    "posters_for_plex", "episode_images_for_plex", "episode_images_not_kept",
    "episode_images_production_only"],
  "plex-watchlist-refresh": ["accounts", "refused", "unreachable", "titles", "unidentified"],
  "old-traces": ["texts_removed", "copies_removed", "copies_not_removed"],
  rescrape: ["artwork_downloaded", "fixed", "skipped", "errors", "artwork_recovered", "rescraped", "failed"],
  requeue: ["requeued"],
  engine: ["rc"],
};

const KEYS = [...new Set(Object.values(RECORDED).flat())].sort();

/** One step that counted three of something, as the run's page draws its counts. */
function drawn(name: string): string {
  const step: Schemas["StepTiming"] = {
    name: "search", status: "success", startedAt: null, endedAt: null, counts: { [name]: 3 }, reasons: [],
  };
  return renderToStaticMarkup(createElement(StepRow, { step }))
    .match(/data-part="run\/step-counts">(.*?)<\/span>/)?.[1] ?? "";
}

afterEach(() => speak("fr"));

describe.each([["fr", FR], ["en", EN]] as const)("a step's counters, read in %s", (language, catalogue) => {
  it.each(KEYS)("says %s in words", (name) => {
    speak(language);
    const words = (catalogue.screens.run.count as Record<string, string>)[name];
    expect(words, `${language} words of ${name}`).toBeTruthy();
    expect(drawn(name)).toBe(catalogue.screens.run.counted.replace("{{name}}", words).replace("{{count}}", "3"));
  });
});

describe("the words of the counters the search records", () => {
  it("never draw the engine's key", () => {
    speak("fr");
    for (const name of ["unverified", "skipped", "retried", "abandoned", "absorbed", "fell_back_to_episodes"]) {
      expect(drawn(name), name).not.toContain(name);
    }
  });
});

// Journeys of 2026-12-25: a maintenance command's step was titled by its id (« library-index ») and, recording
// its exit code alone, was said to have counted « aucun élément » over a pass that walked the whole library.
describe("the step of a maintenance or scheduled command", () => {
  /** One step's markup. */
  const row = (name: string, counts: Record<string, number>) => renderToStaticMarkup(createElement(StepRow, {
    step: { name, status: "success", startedAt: null, endedAt: null, counts, reasons: [] } as Schemas["StepTiming"],
  }));

  it("is named as its command is, never by the command's id", () => {
    speak("fr");
    const html = row("health-check", { rc: 0 });
    expect(html).toContain(FR.screens.system.job["health-check"]);
    expect(html).not.toContain(">health-check<");
  });

  it("says nothing was counted of no step that recorded its exit code alone", () => {
    speak("fr");
    expect(row("health-check", { rc: 0 })).not.toContain(FR.screens.run.nothingCounted);
  });

  it("still says a step that counted nothing counted nothing", () => {
    speak("fr");
    expect(row("search", { available: 0 })).toContain(FR.screens.run.nothingCounted);
  });
});
