// The end of a release picked by hand, said to who picked it when the release was not taken.
//
// TWO PEOPLE MAY PICK FOR ONE TITLE AT ONCE, each on a phone: where both were accepted, one alone is downloaded, and the
// other followed a download nobody had started. The run's own page says it to an account that reads the runs alone, so
// the cause is read where any account reads its ask.
import i18next from "i18next";
import { keepAsked, neverRead, sayAsked, takeAsked } from "./asked-outcomes";
import type { Schemas } from "./contract-schemas";
import { read, sharedQueryClient } from "./query-client";
import { runSettled } from "./run-settled";
import { baseTitle } from "./titles";

type AskedRun = { runError: Schemas["RunErrorCode"] | null };

/** The causes that are the release's own; any other is an outage, said as « not taken » and told whole on the run's page. */
const OF_THE_RELEASE: ReadonlySet<string> = new Set(["release_gone", "release_not_taken", "release_already_chosen"]);

/** What a pick that took nothing gives back: the card that left the queue, and the releases it was picked from. */
const GIVEN_BACK = [
  "/api/v1/acquisition/to-handle", "/api/v1/staging/media", "/api/v1/acquisition/followed", "/api/v1/acquisition/releases",
];

/**
 * Follows a pick until its run has settled, and says why where nothing was taken: a pick that was taken shows in the queue.
 *
 * STILL GOING, OR NOT READ FOR WANT OF AN ANSWER, it stays owed: the next arrival takes it up.
 *
 * @param runUid The run the pick was answered with.
 * @param title The medium's title.
 */
export async function followPick(runUid: string, title: string): Promise<void> {
  if (!(await runSettled(runUid))) return;
  try {
    const { runError } = await read<AskedRun>("/api/v1/acquisition/status", new URLSearchParams({ runUid }));
    if (runError === null) return void takeAsked(runUid);
    for (const address of GIVEN_BACK) void sharedQueryClient?.invalidateQueries({ queryKey: [address] });
    const code = OF_THE_RELEASE.has(runError) ? runError : "release_not_taken";
    sayAsked(runUid, () => i18next.t("verbs.releases.notTaken", { title: baseTitle(title), why: i18next.t(`screens.run.errors.${code}`) }));
  } catch (failure) {
    if (neverRead(failure)) takeAsked(runUid);
  }
}

/**
 * Keeps a pick just accepted until its end is known, and follows it.
 *
 * @param runUid The run the pick was answered with.
 * @param title The medium's title.
 */
export function watchPick(runUid: string, title: string): void {
  keepAsked(runUid, { kind: "pick", title });
  void followPick(runUid, title);
}
