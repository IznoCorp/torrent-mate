// THE ACTS OF THE EXPLORATION PAGES: one tap for a film, a confirmation for a show of several seasons, a selection.
//
// WHAT FOLLOWS A TITLE IS NOT THIS FEATURE'S: the follows are acquisition's, and the route hands the act in
// (invariant 7). Here is what is asked before it, and what is said once for several.
//
// ONE ASK PER TITLE AT A TIME: a second tap while one is out sends nothing.
import i18next from "i18next";

import { sizeOf } from "../../lib/byte-size";
import { dialog, toast } from "../../lib/shell-doors";
import { undoable } from "../../lib/undo";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { readEstimate } from "./queries";
import { titleKey } from "./shape";
import type { ExploreTitle, FollowEstimate } from "./types";

/** What came of one follow. */
export type FollowCame = "added" | "held" | "refused" | "already";

/** The acts the route hands in. */
export type FollowPorts = {
  /** Follows a title, and says what came of it; `offerUndo` puts « Annuler » on what is said. */
  follow: (title: ExploreTitle, offerUndo: boolean) => Promise<FollowCame>;
  /** Takes back one of them. */
  unfollow: (title: ExploreTitle) => Promise<unknown>;
  /** Whether a follow may be taken back by this account. */
  mayUnfollow: boolean;
};

const inFlight = new Set<string>();

/**
 * Runs an act unless one of the same name is out.
 *
 * @param key What it is about.
 * @param act The act.
 */
async function once(key: string, act: () => Promise<void>): Promise<void> {
  if (inFlight.has(key)) return;
  inFlight.add(key);
  try {
    await act();
  } finally {
    inFlight.delete(key);
  }
}

/**
 * What the weight of an estimate reads, or nothing where it is unknown.
 *
 * @param estimate The estimate.
 * @returns « environ 180 Go », or an empty string: an unknown weight is never written 0.
 */
export function weightWords(estimate: FollowEstimate["estimate"] | undefined): string {
  if (estimate === undefined || estimate.bytes === 0) return "";
  return i18next.t("screens.explore.weight", { size: sizeOf(estimate.bytes) });
}

/**
 * The confirmation of a follow that asks for more than one season, at its three moments.
 *
 * @param heading Its heading.
 * @param said What it says.
 * @param confirm What « Suivre » does; none while it is not known, or once it could not be.
 * @returns The confirmation.
 */
function confirmation(heading: string, said: string, confirm?: () => unknown): DialogDescriptor {
  return {
    heading,
    body: [{ type: "paragraph", runs: [{ text: said }] }],
    actions: [
      { text: i18next.t("screens.explore.confirm.cancel"), tone: "ghost", dismiss: true },
      ...(confirm === undefined ? [] : [{ text: i18next.t("screens.explore.confirm.go"), tone: "primary" as const, run: confirm }]),
    ],
  };
}

/**
 * What the confirmation says of the seasons already out.
 *
 * @param seasons Their number, null where unknown.
 * @param estimate About what they weigh.
 * @returns The sentence.
 */
export function seasonsWords(seasons: number | null, estimate: FollowEstimate["estimate"] | undefined): string {
  const weight = weightWords(estimate);
  const said = seasons === null ? i18next.t("screens.explore.confirm.unknown")
    : i18next.t("screens.explore.confirm.seasons", { count: seasons });
  return weight === "" || estimate === undefined ? said
    : `${said} ${i18next.t("screens.explore.confirm.weight", { size: sizeOf(estimate.bytes) })}`;
}

/**
 * One tap on « + ». A film is followed at once. A show's seasons already out are read at the tap, for it alone, under a
 * confirmation that says it is reading: one season is followed at once, more of them are confirmed.
 *
 * @param title The title.
 * @param ports The acts.
 */
export function tapFollow(title: ExploreTitle, ports: FollowPorts): Promise<void> {
  const key = titleKey(title);
  return once(key, async () => {
    if (title.kind === "movie") return void (await ports.follow(title, true));
    const heading = i18next.t("screens.explore.confirm.heading", { title: title.title });
    const waiting = confirmation(heading, i18next.t("screens.explore.confirm.reading"));
    dialog?.open(waiting);
    let answer: FollowEstimate;
    try {
      answer = await readEstimate([key]);
    } catch {
      dialog?.replace(waiting, confirmation(heading, i18next.t("screens.explore.confirm.failed")));
      return;
    }
    const seasons = answer.items[0]?.seasons ?? null;
    const go = () => once(key, async () => void (await ports.follow(title, true)));
    const stands = confirmation(heading, seasonsWords(seasons, answer.estimate), go);
    // CLOSED MEANWHILE, nothing is asked: the confirmation is replaced only while it is the one open.
    if (!dialog?.replace(waiting, stands)) return;
    if (seasons !== null && seasons <= 1) {
      dialog.close();
      await ports.follow(title, true);
    }
  });
}

/**
 * Follows several titles one after the other, and says it once, with the undo of all that was taken.
 *
 * @param titles The titles, ten at most.
 * @param ports The acts.
 */
export function followMany(titles: readonly ExploreTitle[], ports: FollowPorts): Promise<void> {
  return once(`many:${titles.map(titleKey).join()}`, async () => {
    const taken: ExploreTitle[] = [];
    let refused = 0;
    let held = 0;
    for (const title of titles) {
      const came = await ports.follow(title, false);
      if (came === "added") taken.push(title);
      else if (came === "refused") refused += 1;
      else if (came === "held") held += 1;
    }
    // A HELD ACT HAS ITS OWN SENTENCE, said at each: nothing is counted as followed over it.
    if (held > 0 && taken.length === 0 && refused === 0) return;
    const said = refused === 0 ? i18next.t("screens.explore.followedMany", { count: taken.length })
      : i18next.t("screens.explore.followedSome", { done: taken.length, failed: refused });
    if (!ports.mayUnfollow || taken.length === 0) return void toast?.show({ message: said });
    toast?.show(undoable({
      said,
      undone: i18next.t("screens.explore.undoneMany", { count: taken.length }),
      undo: async () => {
        const ends = await Promise.all(taken.map((title) => ports.unfollow(title)));
        return ends.every((end) => end === "done" || end === "held") ? "done"
          : { refused: i18next.t("screens.explore.undoRefused") };
      },
    }));
  });
}

/**
 * The selection's « Suivre ». Beyond one season for any show taken, the whole is confirmed with its weight first.
 *
 * @param titles What is taken.
 * @param estimate Its estimate, undefined while unread.
 * @param ports The acts.
 * @returns When it was asked, or confirmed.
 */
export async function followSelection(
  titles: readonly ExploreTitle[], estimate: FollowEstimate | undefined, ports: FollowPorts,
): Promise<void> {
  const shows = titles.filter((title) => title.kind === "show");
  let read = estimate;
  if (shows.length > 0 && read === undefined) {
    read = await readEstimate(titles.map(titleKey)).catch(() => undefined);
  }
  const several = shows.length > 0
    && (read === undefined || read.items.some((item) => item.kind === "show" && (item.seasons === null || item.seasons > 1)));
  if (!several) return followMany(titles, ports);
  const seasons = read === undefined || read.items.some((item) => item.kind === "show" && item.seasons === null) ? null
    : read.items.reduce((sum, item) => sum + (item.seasons ?? 0), 0);
  dialog?.open(confirmation(
    i18next.t("screens.explore.confirm.headingMany", { count: titles.length }),
    seasonsWords(seasons, read?.estimate),
    () => followMany(titles, ports),
  ));
}
