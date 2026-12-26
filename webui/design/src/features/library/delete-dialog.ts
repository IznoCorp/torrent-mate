// THE LIBRARY'S DELETE DIALOG — what a removal says before anything is removed.
//
// THE DELETE ACTS BY PROVIDER IDENTITY (operator ruling Q5 A): each row the
// reader swiped or ticked hands over the identity it was drawn with, and that is
// what the layer is asked to delete. A title is never taken back to an identity
// here: two media may share one (« RoboCop » 1987 and 2014), and the medium a
// title finds first is not the row's. An identity two library rows hold — a
// DUPLICATE, « Doctor Who » twice under one TVDB id — is not deleted until it is
// settled (O-5 B): the dialog says so before anything is offered, and the server
// refuses it `media.ambiguous` all the same. Every figure counts MEDIA, not titles.
//
// EVERY FIGURE IS A SERVED ANSWER: how many rows an identity names is the exact
// membership read by that identity, and an incomplete show's owned episodes are
// the incomplete shows' read, and the files a removal takes are the ones the server
// measured on the medium's folders (`readMediaFiles`): their number, their size and the
// side files beside them. The dialog asks for all of them before it opens, so it never counts
// from a page of the listing. The removal itself is still the engine's. Whether a title is FOLLOWED is asked of
// the `followedTitles` door, because the library never imports acquisition.
import i18next from "i18next";
import { membershipByRefQuery, type MediaRef, type Membership } from "../../lib/membership";
import { mediaFilesQuery, wholly, type MediaFiles } from "../../lib/media-files";
import { sizeOf } from "../../lib/byte-size";
import { HELD, quietWhenCancelled, read, sharedQueryClient } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { dialog, followedTitles, searchScheduled, stopFollow, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { deleteLibraryItems, libraryIncompleteQuery, type LibraryDeletion } from "./queries";
import { timeOfDay } from "../../lib/clock";
import { currentPathname, currentSearch, go } from "../../lib/navigate";
import { asMediaKind, mediaSearch, type MediaKind } from "../../lib/held-identity";
import type { DialogBlock, DialogDescriptor } from "../../ui/dialog/contract";
import { followedAs } from "../../lib/titles";

/** A medium the reader asked to remove: the title its row reads, and the identity it was drawn with. */
/** A medium to delete: its title, its identity, and what it is when the surface that offered it knows (a film and a show can share a number). */
export type Doomed = { title: string; ref: MediaRef; kind?: MediaKind };

/**
 * Removes media from the library: the layer deletes, the selection ends, the
 * page redraws, and what each medium did is said.
 *
 * WHAT WENT IS SAID, AND WHAT STAYED IS SAID WHY (operator ruling R2,
 * 2026-10-05; § 8 « Rien en silence »). The layer answers medium by medium:
 * when everything went, the caller's sentence says so; when anything was kept
 * — a tracker still owed its seeding, its disk unplugged, a folder that would
 * not go — the dialog that follows names each kept medium and its reason, and
 * the media that went are counted against the ones asked.
 *
 * @param doomed The media removed, each by its identity.
 * @param went Says what went, and does what follows from it (a follow
 *     stopped), for the media that did; called only when every medium went or
 *     before the kept media are drawn.
 */
async function removeMedia(doomed: Doomed[], went: (gone: Doomed[]) => void): Promise<void> {
  const answer = await deleteLibraryItems?.(doomed);
  store.write({ selMode: false, selected: new Map() });
  redraw();
  if (answer === HELD) {
    toast?.show({ message: i18next.t("verbs.library.deleteHeld") });
    return;
  }
  // REFUSED: the layer's refusal is already said, and nothing went.
  if (answer === null || answer === undefined) return;
  const named = (one: Doomed, ref: MediaRef) => one.ref.provider === ref.provider && one.ref.providerId === ref.providerId;
  const gone = doomed.filter((one) => answer.some((medium) => medium.outcome === "deleted" && named(one, medium.ref)));
  const kept = answer.flatMap((medium) => {
    const one = doomed.find((candidate) => named(candidate, medium.ref));
    return medium.outcome === "kept" && one !== undefined ? [{ ...one, medium }] : [];
  });
  if (gone.length > 0) went(gone);
  if (gone.length > 0) leaveTheSheetOf(gone);
  if (kept.length > 0) openKeptDialog(kept, gone.length + kept.length);
}

/* The path of a medium's sheet: `/media/<provider>/<id>`. */
const SHEET_PATH = /^\/media\/([^/]+)\/([^/]+)\/?$/;

/**
 * Leaves the sheet a deleted medium was opened on, for the Médiathèque.
 *
 * AFTER A DELETION THE SCREEN SAYS IT IS DONE AND LEAVES THE SHEET (row 533, D14).
 * It stayed: the sheet re-read an address its medium no longer held and drew
 * whatever the server answered under that number — in the audit, a TV show that
 * shared the film's TMDB number, with a « Suivre » button that would have followed
 * it. A sheet of a medium the library no longer holds is not a sheet to stay on.
 *
 * THE SHEET IS RECOGNISED BY THE MEDIUM IT SHOWS, not by the address alone: a sheet
 * opened at its TMDB number is deleted by the identity the library holds it under,
 * which may be its TVDB one — the sheet's own `ids` hold both.
 *
 * THE KIND IS PART OF THAT IDENTITY: deleting the film at a number while the show of the
 * same number is open leaves the open sheet where it is. The open sheet's kind is the
 * address's `?kind=`, else the sheet's own; the deleted medium's is the one its surface
 * handed over, and a side that does not know it matches either kind.
 *
 * THE ENTRY IS REPLACED, not pushed: a Back from the Médiathèque must not land on
 * the sheet of what is gone.
 *
 * Args:
 *     gone: The media the layer deleted.
 */
function leaveTheSheetOf(gone: Doomed[]): void {
  const open = SHEET_PATH.exec(currentPathname() ?? "");
  if (open === null) return;
  const [provider, id] = [decodeURIComponent(open[1]), decodeURIComponent(open[2])];
  // THE KIND THE ADDRESS NAMES picks the sheet's own cache entry — its key's fourth slot — and
  // says which medium of that number is open: the film's sheet and the show's are two sheets.
  const addressed = mediaSearch(Object.fromEntries(new URLSearchParams(currentSearch() ?? ""))).kind;
  const shown = sharedQueryClient?.getQueryData<{ ids?: Record<string, string | number>; kind?: string } | null>(
    ["/api/v1/media", provider, id, addressed ?? null]);
  const openKind = addressed ?? asMediaKind(shown?.kind) ?? undefined;
  const identities: Record<string, string>[] = [{ [provider]: id }];
  if (shown?.ids) identities.push(Object.fromEntries(Object.entries(shown.ids).map(([name, value]) => [name, String(value)])));
  const deleted = gone.some((one) =>
    identities.some((held) => held[one.ref.provider] === one.ref.providerId)
    && (openKind === undefined || one.kind === undefined || one.kind === openKind));
  if (deleted) go({ to: "/media", replace: true });
}

/**
 * Why one medium was kept, in the interface's words.
 *
 * Args:
 *     medium: The layer's answer for it.
 *
 * Returns:
 *     The reason, with the date the seeding is owed until when the store knows it.
 */
function keptReason(medium: LibraryDeletion): string {
  if (medium.reason === "disk_unreachable") return say("keptDiskUnreachable");
  // Its tracker's seeding rules are not written (rows 832, 862): kept for its seeding, with no date to
  // name, so its own sentence — naming the tracker the server serves, « its tracker » when it serves none —
  // and never the undated « seed owed » of a tracker whose rules are known.
  if (medium.reason === "seed_rules_unwritten") {
    return say("keptRulesUnwritten", { tracker: medium.tracker ?? say("keptRulesTrackerUnnamed") });
  }
  // A torrent filed in it has no recorded seeding state (row 873): what it owes is unknown, and the
  // seed-obligation pass reads it again; never « owed » nor « deleted ».
  if (medium.reason === "seed_state_unrecorded") return say("keptSeedStateUnrecorded");
  // A SANDBOX'S GUARD REFUSED IT (row 718): its own words, never « a folder failed » — nothing was tried.
  if (medium.reason === "outside_sandbox") return say("keptOutsideSandbox");
  if (medium.reason === "seed_owed") {
    if (medium.owedUntil === null) return say("keptSeedOwedUndated");
    const until = new Date(medium.owedUntil * 1000);
    const day = new Intl.DateTimeFormat(i18next.language, { day: "numeric", month: "long" }).format(until);
    return say("keptSeedOwed", { day, time: timeOfDay(medium.owedUntil) });
  }
  return say("keptFailed");
}

/**
 * The dialog a deletion that kept media draws: each kept medium named with its
 * reason, and, for a request of several media, how many of them went.
 *
 * A kept medium is a line of its own — its title in bold, then its reason —
 * and never a `manifest` entry: that block holds a short figure on one line,
 * and a reason is a sentence it ran past the dialog's edge on a phone.
 *
 * Args:
 *     kept: The media kept, each with the layer's answer for it.
 *     asked: How many media the layer answered for.
 */
function openKeptDialog(kept: (Doomed & { medium: LibraryDeletion })[], asked: number): void {
  const heading =
    kept.length < asked
      ? say("partlyHeading", { deleted: asked - kept.length, asked })
      : kept.length > 1
        ? say("keptHeadingMany", { count: kept.length })
        : say("keptHeadingOne", { title: kept[0].title });
  dialog?.open({
    heading,
    body: [
      ...kept.map(
        (one): DialogBlock => ({
          type: "paragraph",
          runs: [{ text: one.title, strong: true }, { text: say("keptSeparator") }, { text: keptReason(one.medium) }],
        }),
      ),
      { type: "paragraph", runs: [{ text: say("keptText") }] },
    ],
    actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
  });
}

/**
 * Reads one sentence of the dialog.
 *
 * Args:
 *     key: The sentence's key under `verbs.library.delete`.
 *     options: The values it interpolates.
 *
 * Returns:
 *     The sentence.
 */
function say(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`verbs.library.delete.${key}`, options);
}

/**
 * Reads the sentence for a count, singular or plural.
 *
 * Args:
 *     count: The figure.
 *     one: The key read when the figure is one or less.
 *     many: The key read otherwise.
 *
 * Returns:
 *     The sentence carrying the figure.
 */
function counted(count: number, one: string, many: string): string {
  return say(count > 1 ? many : one, { count });
}

/** What the library answers about one identity, once it has been read. */
function membershipOf(ref: MediaRef): Membership | undefined {
  return sharedQueryClient?.getQueryData<Membership>(membershipByRefQuery(ref).queryKey);
}

/**
 * How many library rows one identity names — the served membership, never a
 * count of rows that share a title.
 *
 * Args:
 *     ref: The identity a removal names.
 *
 * Returns:
 *     The rows it names, never fewer than one.
 */
export function mediaNamedBy(ref: MediaRef): number {
  return Math.max(1, membershipOf(ref)?.rows ?? 1);
}

/** What the files read answered for each medium, by `provider:providerId`; a medium whose read failed has none. */
type Measured = Map<string, MediaFiles>;

/** The key a medium is held under in what was measured. */
function keyOf(ref: MediaRef): string {
  return `${ref.provider}:${ref.providerId}`;
}

/**
 * Measures every medium a removal names, from the server, fresh.
 *
 * NEVER FROM THE CACHE: the figures say what would go NOW, and a folder gains and loses
 * files between two openings. A read that fails leaves its medium out, and the dialog
 * says it unread rather than guess.
 *
 * Args:
 *     doomed: The media a removal names.
 *
 * Returns:
 *     What each answered.
 */
async function measure(doomed: Doomed[]): Promise<Measured> {
  const answers = await Promise.allSettled(
    doomed.map((one) => sharedQueryClient?.fetchQuery({ ...mediaFilesQuery(one.ref), staleTime: 0 })),
  );
  const measured: Measured = new Map();
  answers.forEach((answer, index) => {
    if (answer.status === "fulfilled" && answer.value !== undefined) measured.set(keyOf(doomed[index].ref), answer.value);
  });
  return measured;
}

/**
 * The video files a medium stands for, when the server measured every folder of it.
 *
 * NEVER A GUESS: a medium whose read failed, or whose folders were not all measured, has
 * no count — not its owned episodes, not the media its identity names, not the videos of
 * a partial answer. The dialog says it « non mesuré ».
 *
 * Args:
 *     one: The medium.
 *     measured: What the files reads answered.
 *
 * Returns:
 *     The video files it holds, or null when they were not measured whole.
 */
function filesOf(one: Doomed, measured: Measured): number | null {
  const files = measured.get(keyOf(one.ref));
  return wholly(files) ? files.videos.length : null;
}

/** The two reads that say what a medium's torrents still owe: the client's entries, and their obligations. */
const DOWNLOADS = "/api/v1/acquisition/downloads";
const OBLIGATIONS = "/api/v1/acquisition/obligations";

/** What the torrents of one medium still owe, as the two reads serve it. */
export type Owed = {
  /** The trackers a standing obligation is owed to. */
  trackers: string[];
  /** When the last of them is met by seed time, or null when one of them serves no date. */
  until: number | null;
  /** The tracker whose seeding rules are not written, when one is. */
  unwritten: string | null;
};

/** What the dialog knows of the seeding its media owe: each medium's debt, or that nothing could be read. */
type OwedRead = { read: true; byMedium: Map<string, Owed> } | { read: false };

/**
 * Whether a client entry carries a doomed medium: the same provider identity, and the same kind when both say it.
 *
 * @param entry The client's entry.
 * @param one The medium.
 * @returns True when the entry is a torrent of that medium.
 */
function carries(entry: Schemas["Download"], one: Doomed): boolean {
  const held = entry.ids?.[one.ref.provider];
  if (held === undefined || String(held) !== one.ref.providerId) return false;
  return one.kind === undefined || (one.kind === "movie") === (entry.kind === "movie");
}

/**
 * Reads what the torrents of the doomed media still owe, fresh, before the dialog opens.
 *
 * THE SERVER KEEPS A FOLDER A TRACKER IS STILL OWED (`seed_owed`), and said so only after the press:
 * the dialog announced as destroyed what would stay (journeys 2026-12-25, « Yannick »). A STANDING
 * obligation is one neither met, broken nor released, FILED (its `dispatchedPath` set: the veto reads
 * the folder the dispatch filed, never a download still in the staging area). ONE WHOSE TRACKER'S RULES
 * ARE NOT WRITTEN STANDS WHATEVER ITS « MET » STAMP: the server keeps its folder all the same
 * (`seed_rules_unwritten`). The medium it belongs to is read through the client's entry of the same
 * hash, which carries the provider identity.
 *
 * THIS IS WHAT THE TWO READS KNOW, NEVER THE SERVER'S VERDICT, and the dialog words it so: the server
 * judges the FOLDER, where these reads tie a debt to a medium by its identity. A row whose filed path
 * is gone is inert there and its folder goes; an obligation whose torrent left the client is not found
 * here and its folder stays. The answer after the press says what was kept.
 *
 * @param doomed The media a removal names.
 * @returns Each owing medium's debt by `provider:providerId`, or that the reads failed.
 */
async function readOwed(doomed: Doomed[]): Promise<OwedRead> {
  const fresh = <Answer>(address: string) =>
    sharedQueryClient?.fetchQuery({ queryKey: [address], queryFn: async () => read<Answer>(address), staleTime: 0 });
  let downloads: Schemas["Downloads"] | undefined;
  let obligations: Schemas["Obligations"] | undefined;
  try {
    [downloads, obligations] = await Promise.all([
      fresh<Schemas["Downloads"]>(DOWNLOADS), fresh<Schemas["Obligations"]>(OBLIGATIONS),
    ]);
  } catch {
    return { read: false };
  }
  if (downloads === undefined || obligations === undefined) return { read: false };
  const standing = obligations.items.filter((one) =>
    one.dispatchedPath !== null && one.breachedAt === null && one.releasedAt === null
    && (one.satisfiedAt === null || one.seedRule === "unknown"));
  const byMedium = new Map<string, Owed>();
  for (const one of doomed) {
    const entries = downloads.downloads.filter((entry) => carries(entry, one));
    const owed = standing.flatMap((obligation) => {
      const entry = entries.find((candidate) =>
        candidate.infoHash === obligation.infoHash
        && (candidate.tracker === null || candidate.tracker === obligation.sourceTracker));
      return entry === undefined ? [] : [{ obligation, entry }];
    });
    if (owed.length === 0) continue;
    const dates = owed.map(({ entry }) => (entry.deadlineState === "dated" ? entry.deadline : null));
    byMedium.set(keyOf(one.ref), {
      trackers: [...new Set(owed.map(({ obligation }) => obligation.sourceTracker))],
      until: dates.every((date): date is number => date !== null) ? Math.max(...dates) : null,
      unwritten: owed.find(({ obligation }) => obligation.seedRule === "unknown")?.obligation.sourceTracker ?? null,
    });
  }
  return { read: true, byMedium };
}

/**
 * What the dialog says of the seeding still owed, before anything is offered.
 *
 * WHAT IS KNOWN, THEN WHO RULES: the debt, its tracker and the date the reads serve, then that the
 * server decides at the deletion whether it keeps the folder. Never « this one stays » nor « this one
 * goes »: the permit is the server's, and it may answer either.
 *
 * @param doomed The media a removal names.
 * @param owed What the reads answered.
 * @returns One paragraph per owing medium, or one saying the obligations were not read; none when nothing is owed.
 */
function owedBlocks(doomed: Doomed[], owed: OwedRead): DialogBlock[] {
  if (!owed.read) return [{ type: "paragraph", runs: [{ text: say("owedUnread") }] }];
  return doomed.flatMap((one): DialogBlock[] => {
    const debt = owed.byMedium.get(keyOf(one.ref));
    if (debt === undefined) return [];
    const lead = { text: say("owedLead", { title: one.title, trackers: debt.trackers.join(", ") }), strong: true };
    const rules = { text: say("owedServerRules") };
    if (debt.unwritten !== null) {
      const known = { text: say("owedRulesUnwritten", { tracker: debt.unwritten }) };
      return [{ type: "paragraph", runs: [lead, known, rules] }];
    }
    if (debt.until === null) return [{ type: "paragraph", runs: [lead, { text: say("owedUndated") }, rules] }];
    const day = new Intl.DateTimeFormat(i18next.language, { day: "numeric", month: "long" })
      .format(new Date(debt.until * 1000));
    const known = { text: say("owedUntil", { day, time: timeOfDay(debt.until) }) };
    return [{ type: "paragraph", runs: [lead, known, rules] }];
  });
}

/** How many media a removal names. */
function mediaOf(one: Doomed): number {
  return mediaNamedBy(one.ref);
}

/** The total of one figure over several media. */
function totalOf(doomed: Doomed[], figure: (one: Doomed) => number): number {
  return doomed.reduce((total, one) => total + figure(one), 0);
}

/**
 * Opens the delete dialog for one medium or for a selection.
 *
 * Args:
 *     doomed: The media removed, each with the title its row reads and the
 *         identity it was drawn with — one for a swipe, several for a selection.
 */
export async function openDeleteDialog(doomed: Doomed[]): Promise<void> {
  if (doomed.length === 0) return;
  const titles = doomed.map((one) => one.title);
  // THE ANSWERS FIRST: a dialog whose whole purpose is to say exactly what
  // would go does not open on figures it has not read — nor at all when the
  // cache's reset cancels a read.
  let measured: Measured;
  let owed: OwedRead;
  try {
    [, measured, owed] = await Promise.all([
      Promise.all([
        sharedQueryClient?.ensureQueryData(libraryIncompleteQuery),
        ...doomed.map((one) => sharedQueryClient?.ensureQueryData(membershipByRefQuery(one.ref))),
      ]),
      measure(doomed),
      readOwed(doomed),
    ]);
  } catch (failure) {
    quietWhenCancelled(failure);
    return;
  }
  // EVERY LIBRARY ENTRY IS IDENTIFIED (the operator, 2026-10-03): an identity
  // the library answers it does not hold is one it no longer holds — said as
  // the layer would refuse it, and nothing is offered.
  if (doomed.some((one) => membershipOf(one.ref)?.inLibrary === false)) {
    toast?.show({ message: i18next.t("refusals.media.not_found") });
    return;
  }
  // AN IDENTITY TWO LIBRARY ROWS HOLD IS SAID BEFORE ANYTHING IS OFFERED (O-5 B).
  const blocked = doomed.map((one) => ({ ...one, rows: mediaOf(one) })).filter((one) => one.rows > 1);
  if (blocked.length > 0) {
    openRefusedDialog(blocked);
    return;
  }
  const followingNow = followedTitles?.() ?? [];
  // THE ONE READING of « is it followed » (`followedAs`, B-676), the sheet's own.
  // An incomplete show is NOT followed: counting it as one made the dialog say
  // « est suivi » and offer « garder le suivi » of a follow that never existed.
  // The follow is the acquisition's, named by title — it is stopped, never deleted.
  const followedDoomed = doomed.filter((one) => followedAs(followingNow, one.title) !== undefined);
  const followed = followedDoomed.map((one) => one.title);
  const counts = doomed.map((one) => filesOf(one, measured));
  const files = counts.reduce<number>((total, count) => total + (count ?? 0), 0);
  const media = totalOf(doomed, mediaOf);
  // THE FIGURES ARE TOTALS ONLY WHEN EVERY MEDIUM WAS MEASURED WHOLE. One whose read failed,
  // or whose folder could not be read, makes any sum a lower bound, and a destructive
  // confirmation states no figure it cannot stand behind: it says « non mesuré ».
  const answered = doomed.map((one) => measured.get(keyOf(one.ref)));
  const wholeRead = counts.every((count) => count !== null);
  const measuredFiles = answered.filter((answer): answer is MediaFiles => answer !== undefined);
  const videoBytes = measuredFiles.reduce((sum, one) => sum + one.videos.reduce((bytes, video) => bytes + video.sizeBytes, 0), 0);
  const sideFiles = measuredFiles.reduce((sum, one) => sum + one.sideFiles, 0);
  // What the four rows above the fold account for, so « et N autres » names
  // media like every other figure in this dialog.
  const shown = totalOf(doomed.slice(0, 4), mediaOf);
  // A followed medium that names two rows is two media coming back at the next
  // search.
  const followedMedia = totalOf(followedDoomed, mediaOf);
  const heading =
    titles.length > 1
      ? say("headingMany", { media })
      : media > 1
        ? say("headingOneTitleMany", { title: titles[0], media })
        : say("headingOne", { title: titles[0] });

  const body: DialogDescriptor["body"] = [];
  if (titles.length > 1) {
    const entries = doomed.slice(0, 4).map((one, index) => ({
      text: one.title,
      value: counts[index] === null ? say("unread") : counted(counts[index], "fileOne", "fileMany"),
    }));
    if (titles.length > 4)
      entries.push({ text: counted(media - shown, "otherOne", "otherMany"), value: "" });
    body.push({ type: "manifest", entries });
  }
  // WHAT IS STILL OWED TO A TRACKER IS SAID BEFORE THE ACT, and the figures under it are then what the
  // folders hold, no longer « exactly what goes »: the server may keep an owed folder whole.
  const owedSaid = owedBlocks(doomed, owed);
  body.push(...owedSaid);
  body.push({ type: "paragraph", runs: [{ text: say(owedSaid.length > 0 ? "exactlyUnlessOwed" : "exactly") }] });
  body.push({
    type: "manifest",
    entries: [
      {
        text: say("videoFiles"),
        value: wholeRead ? say("videoFilesValue", { files, size: sizeOf(videoBytes) }) : say("unread"),
      },
      { text: say("metadata"), value: wholeRead ? counted(sideFiles, "metadataValueOne", "metadataValue") : say("unread") },
      { text: say("libraryRows"), value: counted(media, "itemOne", "itemMany") },
      { text: say("plexEntry"), value: say("plexEntryValue", { count: media }) },
    ],
  });
  if (followed.length > 0)
    body.push({
      type: "warning",
      strong:
        followed.length === 1
          ? say("followedOne", { title: followed[0] })
          : say("followedMany", { count: followedMedia }),
      // NO « PROCHAINE RECHERCHE » IS PROMISED WHERE NONE IS SCHEDULED: the sentence says the search is stopped.
      text: say(searchScheduled?.() === false ? "followedTextStopped" : "followedText"),
    });

  /* THE CONFIRMATION SAYS WHAT WAS DONE ITSELF, and carries no `data-toast`:
     the tap registry answers a verb in the CAPTURE phase and stops the click
     there, so a button carrying one never reached its own `onClick` and the
     removal it confirms never ran. */
  const removeSaying = (follow?: string, stop = false) => () =>
    removeMedia(doomed, (gone) => {
      // THE FOLLOW IS STOPPED, NOT ONLY SAID STOPPED (B-689): both confirmations
      // removed the same titles and differed only in their sentence, so the
      // follow lived on everywhere. It is stopped under ITS title (« Silo »), the
      // one `followedAs` reads, never the row's (« Silo (2023) »). Only for a
      // medium that WENT: a kept one is still there to follow.
      if (stop) for (const one of gone) {
        const followTitle = followedAs(followingNow, one.title);
        if (followTitle !== undefined) stopFollow?.(followTitle);
      }
      if (gone.length < doomed.length) return;
      const removed = titles.length > 1 ? say("doneMany", { count: titles.length }) : say("done", { title: titles[0] });
      toast?.show({ message: follow ? `${removed} ${follow}` : removed });
    });
  const actions: DialogDescriptor["actions"] = [];
  if (followed.length > 0) {
    actions.push({
      text: say("deleteAndStop"),
      tone: "danger",
      run: removeSaying(say("followStopped"), true),
    });
    actions.push({ text: say("deleteAndKeep"), run: removeSaying(say("followKept")) });
  } else {
    actions.push({ text: say("delete"), tone: "danger", run: removeSaying() });
  }
  actions.push({ text: say("cancel"), tone: "ghost", dismiss: true });
  dialog?.open({ heading, body, actions });
}

/**
 * The dialog a removal that cannot go draws — the ambiguous identity named, and
 * nothing offered but to close (operator ruling O-5 B, 2026-10-03).
 *
 * Args:
 *     blocked: The titles that cannot go, each with its identity and how many
 *         library rows hold it.
 */
function openRefusedDialog(blocked: { title: string; ref: MediaRef; rows: number }[]): void {
  dialog?.open({
    heading:
      blocked.length > 1 ? say("blockedHeadingMany", { count: blocked.length }) : say("blockedHeadingOne", { title: blocked[0].title }),
    body: [
      {
        type: "manifest",
        entries: blocked.map((one) => ({
          text: one.title,
          value: say("heldByRows", { count: one.rows }),
        })),
      },
      { type: "paragraph", runs: [{ text: say("ambiguousText") }] },
    ],
    actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
  });
}
