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
// the `followedMedia` door, because the library never imports acquisition.
import i18next from "i18next";
import { membershipByRefQuery, type MediaRef, type Membership } from "../../lib/membership";
import { mediaFilesQuery, wholly, type MediaFiles } from "../../lib/media-files";
import { sizeOf } from "../../lib/byte-size";
import { HELD, quietWhenCancelled, read, sharedQueryClient } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { keptReason } from "../../lib/kept-reason";
import { refusalCode } from "../../lib/refusal";
import { sayQueued, sayQueuedMany } from "../../lib/queued-acts";
import { dialog, followedMedia, othersFollowing, readFollows, searchScheduled, stopFollow, toast, redraw, type FollowedMedium } from "../../lib/shell-doors";
import { followKeyOf } from "../../lib/follow-key";
import { heldMedium } from "../../lib/held-identity";
import { ofTheSameMedium, type Medium } from "../../lib/same-medium";
import { store } from "../../lib/store-access";
import { deleteLibraryItems, libraryIncompleteQuery, type LibraryDeletion } from "./queries";
import { currentPathname, currentSearch, go } from "../../lib/navigate";
import { asMediaKind, mediaSearch, type MediaKind } from "../../lib/held-identity";
import { onTheirWayBlocks, readOnTheirWay, sayAsideAlone, setAsideFirst, settable, type OnItsWay, type SetAside } from "./replacement-on-its-way";
import type { DialogBlock, DialogDescriptor } from "../../ui/dialog/contract";
import { actIsTaken, takeAct } from "../../lib/act-taken";
import { SHEETS_KEY } from "../../lib/query-keys";

/** The act of deleting, one at a time for the whole library. */
const DELETING = "library-delete";

/** The reads a deletion's confirmation waits for. */
const READING = "library-delete-read";

/** A medium the reader asked to remove: the title its row reads, and the identity it was drawn with. */
/** A medium to delete: its title, its identity, and what it is when the surface that offered it knows (a film and a show can share a number). */
export type Doomed = {
  title: string;
  ref: MediaRef;
  kind?: MediaKind;
  /** How many media folders the preview listed for it, when more than one: the deletion is told. */
  folders?: number;
  /** What the preview said its folders hold: the deletion goes only while they hold exactly that. */
  state?: string;
};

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
 *     before the kept media are drawn. Its second value counts the media whose
 *     folders the disks no longer listed: their library row went, no file did. Its third is what is said after it:
 *     what was set aside with it, and that Plex is told apart.
 * @param control The control the removal was asked from, held busy until the answer: the dialog that
 *     confirmed it has closed, and « Supprimer » under it stood ready to be tapped again.
 * @param aside The new copies to set aside first; when one cannot be, it is said and nothing is deleted.
 */
async function removeMedia(
  doomed: Doomed[], went: (gone: Doomed[], rowsOnly: number, then: string) => void, control?: Element | null,
  aside: OnItsWay[] = [], refusedSays?: (refusal: unknown) => string,
): Promise<void> {
  // TAKEN AT THE CONFIRMATION (the operator, 2026-12-26): the dialog has closed and the server may take long
  // seconds over the folders; the deletion is said in progress until its answer is, and a second one asks nothing.
  const end = takeAct(
    DELETING,
    doomed.length > 1
      ? i18next.t("verbs.library.deleteGoingMany", { count: doomed.length })
      : i18next.t("verbs.library.deleteGoing", { title: doomed[0]?.title ?? "" }),
    control,
  );
  if (end === null) return;
  let answer: Awaited<ReturnType<NonNullable<typeof deleteLibraryItems>>> | undefined;
  let set: SetAside = { then: "", said: [], whole: true };
  try {
    if (aside.length > 0) set = await setAsideFirst(aside);
    if (!set.whole) return;
    answer = await deleteLibraryItems?.(doomed, refusedSays);
  } finally {
    end();
  }
  store.write({ selMode: false, selected: new Map() });
  redraw();
  if (answer === HELD) {
    const held = i18next.t("verbs.library.deleteHeld");
    if (set.said.length > 0) sayAsideAlone(set.said, held);
    else toast?.show({ message: held });
    return;
  }
  // REFUSED: the layer's refusal is already said, and nothing went — but the new copy was moved before it.
  if (answer === null || answer === undefined) {
    if (set.said.length > 0) sayAsideAlone(set.said, say("onItsWay.notDeleted"));
    return;
  }
  const named = (one: Doomed, ref: MediaRef) => one.ref.provider === ref.provider && one.ref.providerId === ref.providerId;
  const gone = doomed.filter((one) => answer.some((medium) => medium.outcome === "deleted" && named(one, medium.ref)));
  const kept = answer.flatMap((medium) => {
    const one = doomed.find((candidate) => named(candidate, medium.ref));
    return medium.outcome === "kept" && one !== undefined ? [{ ...one, medium }] : [];
  });
  const rowsOnly = answer.filter((medium) => medium.outcome === "deleted" && medium.foldersDeleted === 0).length;
  // PLEX IS SAID APART: the folders are gone, and its own scan may outlast a large copy.
  const follows = answer.some((medium) => medium.plexFollows) ? i18next.t("acts.end.plexFollows") : "";
  if (gone.length > 0) went(gone, rowsOnly, `${set.then}${follows}`);
  if (gone.length > 0) leaveTheSheetOf(gone);
  // A FOLDER THAT IS ANOTHER MEDIUM STAYED while the medium went: said, with what to do, never left to a toast.
  const left = answer.flatMap((medium) => {
    const one = doomed.find((candidate) => named(candidate, medium.ref));
    return one !== undefined && medium.reason !== "another_medium" && medium.foldersOfAnotherMedium.length > 0
      ? [anotherStays(one.title, medium.foldersOfAnotherMedium)] : [];
  });
  // WHAT WAITS ITS TURN IS SAID (§ 6): a run or a dispatch holds it, its deletion is in the queue and runs by itself.
  const waiting = answer.filter((medium) => medium.outcome === "queued");
  const first = waiting.length === 1 ? doomed.find((one) => named(one, waiting[0].ref)) : undefined;
  if (first !== undefined) sayQueued("delete_library", first.title, waiting[0].act);
  else if (waiting.length > 0) sayQueuedMany(waiting.map((medium) => medium.act));
  // WHAT WAS SET ASIDE IS SAID WITH WHAT STAYED: the sentence of a deletion that went whole carries it, and none did.
  const aloneSaid = gone.length < doomed.length ? set.said : [];
  if (kept.length > 0) openKeptDialog(kept, gone.length + kept.length, [...left, ...aloneSaid]);
  else if (aloneSaid.length > 0 && waiting.length > 0) sayAsideAlone([...aloneSaid, ...left], say("onItsWay.deletionWaits", { count: waiting.length }));
  else if (left.length > 0) openLeftDialog(left);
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
    [...SHEETS_KEY, provider, id, addressed ?? null]);
  const openKind = addressed ?? asMediaKind(shown?.kind) ?? undefined;
  const identities: Record<string, string>[] = [{ [provider]: id }];
  if (shown?.ids) identities.push(Object.fromEntries(Object.entries(shown.ids).map(([name, value]) => [name, String(value)])));
  const deleted = gone.some((one) =>
    identities.some((held) => held[one.ref.provider] === one.ref.providerId)
    && (openKind === undefined || one.kind === undefined || one.kind === openKind));
  if (deleted) go({ to: "/media", replace: true });
}

/**
 * The sentence naming the folders left in place because they are another medium.
 *
 * @param title The medium that was asked.
 * @param folders The folders that stay.
 * @returns The sentence, with what to do for them to take their own title.
 */
export function anotherStays(title: string, folders: readonly string[]): string {
  return say(folders.length > 1 ? "anotherStaysMany" : "anotherStaysOne", { title, count: folders.length, folders: folders.join(", ") });
}

/**
 * The dialog of a deletion that went, but for folders that are another medium.
 *
 * Args:
 *     sentences: One per medium that left some.
 */
function openLeftDialog(sentences: string[]): void {
  dialog?.open({
    heading: say("leftHeading"),
    body: sentences.map((text): DialogBlock => ({ type: "paragraph", runs: [{ text }] })),
    actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
  });
}

/**
 * Says what « keep this folder » left in place because it is another medium.
 *
 * @param title The medium.
 * @param folders The folders that stay.
 */
export function sayAnotherStays(title: string, folders: readonly string[]): void {
  openLeftDialog([anotherStays(title, folders)]);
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
 *     left: What is said of the folders that are another medium.
 */
function openKeptDialog(kept: (Doomed & { medium: LibraryDeletion })[], asked: number, left: string[]): void {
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
          runs: [
            { text: one.title, strong: true },
            { text: say("keptSeparator") },
            { text: keptReason(one.medium) },
            // A FOLDER THAT WENT BEFORE ANOTHER FAILED IS SAID: this medium is no longer whole.
            ...(one.medium.foldersDeleted > 0
              ? [{ text: counted(one.medium.foldersDeleted, "keptAfterSomeOne", "keptAfterSomeMany") }]
              : []),
            // A FOLDER HALF GONE IS SAID TOO: its removal failed after some of its files went.
            ...(one.medium.foldersPartlyDeleted > 0 ? [{ text: ` ${i18next.t("screens.library.sameId.keptPartly")}` }] : []),
          ],
        }),
      ),
      { type: "paragraph", runs: [{ text: say(kept.some((one) => one.medium.foldersDeleted + one.medium.foldersPartlyDeleted > 0) ? "keptPartlyText" : "keptText") }] },
      ...left.map((text): DialogBlock => ({ type: "paragraph", runs: [{ text }] })),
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
 * How many times the library holds one identity — the served membership: its entries, and the folders of one entry
 * held in several. NOT A COUNT OF MEDIA: it tells an identity that may have to be settled first, and nothing else.
 *
 * Args:
 *     ref: The identity a removal names.
 *
 * Returns:
 *     The holdings, never fewer than one.
 */
function holdingsOf(ref: MediaRef): number {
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

/**
 * What one medium gives back, in one figure: every file that goes with it — videos, trailers, side files — and their size.
 *
 * ALL OF THEM, as the figures under the list add up to: a film read « 1 fichier » beside its title while its
 * trailer, its artwork and its sheet went with it (preprod reading, 2026-12-27).
 *
 * @param files The medium's files, measured whole.
 * @returns The figure.
 */
function goesWith(files: MediaFiles): string {
  const count = files.videos.length + files.trailerFiles + files.sideFiles;
  const bytes = files.videos.reduce((total, video) => total + video.sizeBytes, files.trailerBytes + files.sideBytes);
  return filesAndSize(count, bytes);
}

/**
 * A number of files and what they weigh: « 5 fichiers · 12 Mio ».
 *
 * @param count How many.
 * @param bytes Their size.
 * @returns The figure.
 */
function filesAndSize(count: number, bytes: number): string {
  return say(count > 1 ? "metadataValue" : "metadataValueOne", { count, size: sizeOf(bytes) });
}

/** The read that says what the deletion would do, before it is asked. */
const PREVIEW = "/api/v1/library/deletion-preview";

/** What the server would do with one medium, as `previewLibraryDeletion` answers it. */
export type Verdict = Schemas["LibraryDeletionPreview"];

/** What the dialog knows of the deletion's verdict: each medium's, or that it could not be read. */
type Verdicts = { read: true; byMedium: Map<string, Verdict> } | { read: false };

/**
 * Reads what the deletion would do with each doomed medium, fresh, before the dialog opens.
 *
 * THE SERVER'S OWN VERDICT, NEVER A GUESS OF IT. The dialog used to tie a debt to a medium from the
 * client's entries and their obligations, and could only say « the server decides »: the permit judges
 * the FOLDER, and those reads knew media. `previewLibraryDeletion` asks the deletion's own authority of
 * each folder and answers what `deleteLibraryItems` would: it goes, it is kept and why, or the request
 * naming it is refused.
 *
 * @param doomed The media a removal names.
 * @returns Each medium's verdict by `provider:providerId`, or that the read failed.
 */
async function readVerdicts(doomed: Doomed[]): Promise<Verdicts> {
  const asked = doomed.map((one) => keyOf(one.ref));
  const address = `${PREVIEW}?${asked.map((one) => `media=${encodeURIComponent(one)}`).join("&")}`;
  let answer: { media: Verdict[] } | undefined;
  try {
    answer = await sharedQueryClient?.fetchQuery({
      queryKey: [PREVIEW, ...asked],
      queryFn: async () => read<{ media: Verdict[] }>(address),
      staleTime: 0,
    });
  } catch {
    return { read: false };
  }
  if (answer === undefined || !Array.isArray(answer.media)) return { read: false };
  return { read: true, byMedium: new Map(answer.media.map((one) => [keyOf(one.ref as MediaRef), one])) };
}

/**
 * What the dialog says of the verdict, before anything is offered.
 *
 * A MEDIUM THE SERVER WOULD KEEP IS NAMED WITH ITS REASON, in the words the answer after the press
 * uses. A medium filed in several folders has each of them listed: all of them go together or none
 * does. A medium whose folders the disks no longer list loses its library row alone, and that is said
 * rather than « files deleted ».
 *
 * @param doomed The media a removal names.
 * @param verdicts What the read answered.
 * @returns The blocks, in the media's order; one saying the verdict was not read when it was not.
 */
function verdictBlocks(doomed: Doomed[], verdicts: Verdicts): DialogBlock[] {
  if (!verdicts.read) return [{ type: "paragraph", runs: [{ text: say("verdictUnread") }] }];
  return doomed.flatMap((one): DialogBlock[] => {
    const verdict = verdicts.byMedium.get(keyOf(one.ref));
    if (verdict === undefined) return [];
    if (verdict.verdict === "keeps") {
      const reason = keptReason({ ...verdict, reason: verdict.reason as LibraryDeletion["reason"] });
      const runs = [{ text: one.title, strong: true }, { text: say("keptSeparator") }, { text: reason }, { text: say("wouldKeep") }];
      return [{ type: "paragraph", runs }];
    }
    if (verdict.verdict !== "deletes") return [];
    if (verdict.foldersOfAnotherMedium.length > 0)
      return [
        { type: "paragraph", runs: [{ text: say("foldersGoing", { title: one.title }) }] },
        { type: "manifest", entries: verdict.folders.map((folder) => ({ text: folder, value: "" })) },
        { type: "paragraph", runs: [{ text: anotherStays(one.title, verdict.foldersOfAnotherMedium) }] },
      ];
    if (verdict.folders.length === 0) return [{ type: "paragraph", runs: [{ text: say("foldersGone", { title: one.title }) }] }];
    if (verdict.folders.length === 1) return [];
    return [
      { type: "paragraph", runs: [{ text: say("severalFolders", { title: one.title, count: verdict.folders.length }) }] },
      { type: "manifest", entries: verdict.folders.map((folder) => ({ text: folder, value: "" })) },
    ];
  });
}

/** The media a selection's list names before it folds the others: one hidden alone would cost the line that hides it. */
const NAMED = 4;

/**
 * Opens the delete dialog for one medium or for a selection.
 *
 * Args:
 *     doomed: The media removed, each with the title its row reads and the
 *         identity it was drawn with — one for a swipe, several for a selection.
 *     control: The control tapped, held busy while the reads are out, then while the deletion is.
 */
export async function openDeleteDialog(doomed: Doomed[], control?: Element | null): Promise<void> {
  if (doomed.length === 0) return;
  // A DELETION IN PROGRESS IS NOT ASKED OVER: its standing message is on screen, and its answer comes first.
  if (actIsTaken(DELETING)) return;
  // THE READS MAY LAST (a show's files are measured fresh): the tap is said taken, and a second one asks nothing.
  const read = takeAct(READING, i18next.t("verbs.library.deleteReading"), control);
  if (read === null) return;
  // THE ANSWERS FIRST: a dialog whose whole purpose is to say exactly what
  // would go does not open on figures it has not read — nor at all when the
  // cache's reset cancels a read.
  let measured: Measured;
  let verdicts: Verdicts;
  let ways: OnItsWay[] | null;
  try {
    [, measured, verdicts, ways] = await Promise.all([
      Promise.all([
        sharedQueryClient?.ensureQueryData(libraryIncompleteQuery),
        ...doomed.map((one) => sharedQueryClient?.ensureQueryData(membershipByRefQuery(one.ref))),
      ]),
      measure(doomed),
      readVerdicts(doomed),
      readOnTheirWay(doomed),
      readFollows?.(),
    ]);
  } catch (failure) {
    quietWhenCancelled(failure);
    return;
  } finally {
    read();
  }
  // EVERY LIBRARY ENTRY IS IDENTIFIED (the operator, 2026-10-03): an identity
  // the library answers it does not hold is one it no longer holds — said as
  // the layer would refuse it, and nothing is offered.
  const verdictOf = (one: Doomed): Verdict | undefined => (verdicts.read ? verdicts.byMedium.get(keyOf(one.ref)) : undefined);
  const refusedFor = (code: string): Doomed[] =>
    doomed.filter((one) => verdictOf(one)?.verdict === "refused" && verdictOf(one)?.reason === code);
  if (doomed.some((one) => membershipOf(one.ref)?.inLibrary === false) || refusedFor("media.not_found").length > 0) {
    toast?.show({ message: i18next.t("refusals.media.not_found") });
    return;
  }
  // AN IDENTITY TWO LIBRARY ROWS HOLD IS SAID BEFORE ANYTHING IS OFFERED (O-5 B). The verdict is the
  // server's when it was read — one row filed in several folders is NOT refused, it goes whole — and
  // the membership's row count stands in for it only when it was not.
  const blocked = doomed
    .map((one) => ({ ...one, rows: holdingsOf(one.ref) }))
    .filter((one) => (verdicts.read ? verdictOf(one)?.reason === "media.ambiguous" : one.rows > 1));
  if (blocked.length > 0) {
    openRefusedDialog(blocked, say("ambiguousText"));
    return;
  }
  // SEED OBLIGATIONS THAT CANNOT BE READ REFUSE THE WHOLE REQUEST (R1): said before, nothing offered.
  const unreadable = refusedFor("library.obligations_unreadable").map((one) => ({ ...one, rows: 1 }));
  if (unreadable.length > 0) {
    openRefusedDialog(unreadable, say("obligationsUnreadText"));
    return;
  }
  const keeping = doomed.filter((one) => verdictOf(one)?.verdict === "keeps");
  // WHAT GOES, AND IT ALONE, IS WHAT THE DIALOG IS ABOUT: its title counts it, its list names it first, its totals
  // measure it and its confirmation asks for it. A selection of which one medium went was titled by all of them,
  // listed the kept ones first and summed files nothing would delete (played on dev, 2026-12-26).
  const going = doomed.filter((one) => !keeping.includes(one));
  const keptSaid = verdictBlocks(keeping, verdicts);
  // EVERY MEDIUM WOULD BE KEPT: nothing would go, so nothing is offered but to close.
  if (keeping.length === doomed.length) {
    dialog?.open({
      heading:
        keeping.length > 1 ? say("wouldKeepHeadingMany", { count: keeping.length }) : say("wouldKeepHeadingOne", { title: keeping[0].title }),
      body: [...keptSaid, { type: "paragraph", runs: [{ text: say("keptText") }] }],
      actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
    });
    return;
  }
  // THE DELETION IS TOLD THE FOLDERS THIS DIALOG LISTED: a medium in several goes only for that count.
  // A MEDIUM SAID KEPT IS NOT ASKED FOR: were its debt met between this reading and the act, the server would delete
  // what the dialog promised would stay.
  const told = going.map((one) => {
    const folders = verdictOf(one)?.folders.length ?? 0;
    const state = verdictOf(one)?.state;
    return { ...one, ...(folders > 1 ? { folders } : {}), ...(state == null ? {} : { state }) };
  });
  const follows = followedMedia?.();
  // THE ONE READING of « is it followed » (`same-medium.ts`), the sheet's own: by the medium's identifiers, and
  // failing a common provider by title, year and kind, unique among what goes and what is followed. NEVER BY THE
  // TITLE ALONE: a deletion stopped the follow of another medium of that title.
  // An incomplete show is NOT followed: counting it as one made the dialog say
  // « est suivi » and offer « garder le suivi » of a follow that never existed.
  const mediumOf = (one: Doomed): Medium => {
    const held = heldMedium({ provider: one.ref.provider, id: one.ref.providerId, kind: one.kind });
    return {
      title: one.title, kind: one.kind ?? held?.kind, year: held?.year,
      ids: { ...held?.ids, [one.ref.provider]: one.ref.providerId },
    };
  };
  const followOfDoomed = (one: Doomed): FollowedMedium | undefined =>
    ofTheSameMedium(mediumOf(one), follows ?? [], going.map(mediumOf))[0];
  const followedDoomed = going.flatMap((one) => {
    const follow = followOfDoomed(one);
    return follow === undefined ? [] : [{ title: one.title, follow, key: followKeyOf(follow) }];
  });
  const followed = followedDoomed.map((one) => one.title);
  // A FILM FILED SINCE IT WAS ASKED IS NOT ASKED AGAIN: once deleted, the engine ends its follow and searches nothing.
  const brought = followedDoomed.filter((one) => one.follow.filedSinceAsked === true).map((one) => one.title);
  const comesBack = brought.length < followed.length;
  // A FOLLOW OTHERS HOLD TOO IS NOT STOPPED BY A DELETION (operator, 2026-12-30): the account takes itself off, and what
  // is deleted is searched again for them. UNLESS THE FOLLOW ENDS BY ITSELF, for everybody, with its film.
  const sharing = (key: string | null) => (key === null ? null : othersFollowing?.(key) ?? null);
  const shared = followedDoomed.flatMap(({ title, key }) => {
    const held = sharing(key);
    return held === null ? [] : [say("followedByOthers", { title, names: held.others })];
  });
  const staying = followedDoomed.filter((one) => one.follow.filedSinceAsked !== true);
  const leaves = staying.filter((one) => sharing(one.key) !== null);
  const ownAct = staying.some((one) => sharing(one.key)?.mine !== false);
  // A MEDIUM ONE OF WHOSE FOLDERS STAYS WAS MEASURED WITH IT: its figures are not what goes, and none is stated.
  const counts = going.map((one) => ((verdictOf(one)?.foldersOfAnotherMedium.length ?? 0) > 0 ? null : filesOf(one, measured)));
  const files = counts.reduce<number>((total, count) => total + (count ?? 0), 0);
  // ONE MEDIUM IS ONE, however many folders hold it: an id two library entries hold was refused above, so each one
  // left is one entry and one Plex item, and its folders are listed under its own name.
  const media = going.length;
  // THE FIGURES ARE TOTALS ONLY WHEN EVERY MEDIUM WAS MEASURED WHOLE. One whose read failed,
  // or whose folder could not be read, makes any sum a lower bound, and a destructive
  // confirmation states no figure it cannot stand behind: it says « non mesuré ».
  const answered = going.map((one) => measured.get(keyOf(one.ref)));
  const wholeRead = counts.every((count) => count !== null);
  const measuredFiles = answered.filter((answer): answer is MediaFiles => answer !== undefined);
  const videoBytes = measuredFiles.reduce((sum, one) => sum + one.videos.reduce((bytes, video) => bytes + video.sizeBytes, 0), 0);
  const sum = (figure: "trailerFiles" | "trailerBytes" | "sideFiles" | "sideBytes"): number =>
    measuredFiles.reduce((total, one) => total + one[figure], 0);
  const trailers = sum("trailerFiles");
  // EVERY GROUP SAYS ITS SIZE, and their total is what the disk gives back (preprod reading, 2026-12-27): a trailer
  // can weigh more than its film, and it was one of « 5 fichiers » with no size.
  const group = (count: number, bytes: number): string =>
    wholeRead ? filesAndSize(count, bytes) : say("unread");
  const titles = going.map((one) => one.title);
  const heading =
    keeping.length > 0
      ? say("headingSome", { media, asked: doomed.length })
      : titles.length > 1
        ? say("headingMany", { media })
        : say("headingOne", { title: titles[0] });

  const body: DialogDescriptor["body"] = [];
  if (doomed.length > 1) {
    const entries = going.map((one, index) => {
      const own = answered[index];
      return { text: one.title, value: counts[index] === null || own === undefined ? say("unread") : goesWith(own) };
    });
    const named = entries.length > NAMED + 1 ? NAMED : entries.length;
    const hidden = entries.slice(named);
    body.push({
      type: "manifest",
      entries: entries.slice(0, named),
      // WHAT GOES IS READ WHOLE BEFORE IT IS CONFIRMED: the names left out are one tap away, never only counted.
      ...(hidden.length === 0 ? {}
        : { folded: { open: say("others", { count: hidden.length }), close: say("othersFold"), entries: hidden } }),
    });
  }
  // THE FIGURES ARE THOSE OF WHAT GOES. A verdict that was not read promises nothing.
  body.push(...verdictBlocks(going, verdicts));
  body.push({ type: "paragraph", runs: [{ text: say(verdicts.read ? "exactly" : "exactlyUnlessOwed") }] });
  body.push({
    type: "manifest",
    entries: [
      {
        text: say("videoFiles"),
        value: wholeRead ? say("videoFilesValue", { files, size: sizeOf(videoBytes) }) : say("unread"),
      },
      // THE TRAILER IS NAMED: absent where there is none, and unread with the rest.
      ...(trailers > 0 ? [{ text: say(trailers > 1 ? "trailers" : "trailer"), value: group(trailers, sum("trailerBytes")) }] : []),
      { text: say("metadata"), value: group(sum("sideFiles"), sum("sideBytes")) },
      { text: say("diskTotal"), value: wholeRead ? sizeOf(videoBytes + sum("trailerBytes") + sum("sideBytes")) : say("unread") },
      { text: say("libraryRows"), value: counted(media, "itemOne", "itemMany") },
      { text: say("plexEntry"), value: say("plexEntryValue", { count: media }) },
    ],
  });
  // WHAT STAYS IS SAID APART, under what goes: how many, then each with its reason.
  if (keeping.length > 0)
    body.push({ type: "paragraph", runs: [{ text: counted(keeping.length, "keptLeadOne", "keptLeadMany"), strong: true }] }, ...keptSaid);
  const searched = (): string => say(searchScheduled?.() === false ? "followedTextStopped" : "followedText");
  // FOLLOWS THAT COULD NOT BE READ ARE NOT « NONE »: what goes may come back, and the confirmation says so.
  if (followedMedia !== undefined && follows === undefined) body.push({ type: "warning", strong: say("followsUnread"), text: searched() });
  if (followed.length > 0)
    body.push({
      type: "warning",
      strong:
        followed.length === 1
          ? say("followedOne", { title: followed[0] })
          : say("followedMany", { count: followed.length }),
      // NO « PROCHAINE RECHERCHE » IS PROMISED WHERE NONE IS SCHEDULED: the sentence says the search is stopped.
      // NOR A RETURN WHERE NONE WILL COME: what was filed since it was asked is said apart, by its name beside others.
      text: [
        ...(comesBack ? [searched()] : []),
        ...(brought.length === 0 ? []
          : [say(comesBack ? "followedBroughtNamed" : "followedBrought", { count: brought.length, titles: brought.join(", ") })]),
        ...shared,
      ].join(" "),
    });

  // WHAT WOULD COME BACK IS SAID BEFORE IT IS CONFIRMED, and can be set aside with it: a new copy on its way files
  // itself in the library whatever was deleted there. Only for what goes.
  const coming = ways === null ? null : ways.filter((way) => going.some((one) => keyOf(one.ref) === way.of));
  let asideToo = false;
  body.push(...onTheirWayBlocks(coming, (checked) => { asideToo = checked; }));

  /* THE CONFIRMATION SAYS WHAT WAS DONE ITSELF, and carries no `data-toast`:
     the tap registry answers a verb in the CAPTURE phase and stops the click
     there, so a button carrying one never reached its own `onClick` and the
     removal it confirms never ran. */
  const stopFollowsOf = (media: readonly Doomed[]): number => {
    let count = 0;
    for (const one of media) {
      const follow = followOfDoomed(one);
      const key = follow === undefined ? null : followKeyOf(follow);
      // NOT ONE THE ACCOUNT DOES NOT FOLLOW, which is not its to stop; nor one that ends for everybody with its film.
      const held = sharing(key);
      if (key === null || (held !== null && (!held.mine || follow?.filedSinceAsked === true))) continue;
      stopFollow?.(key);
      count += 1;
    }
    return count;
  };
  // A REFUSAL MUST NOT DROP THE WISH TO STOP THE FOLLOW (two people deleting one show, 2026-12-31): a medium refused
  // because it had already left is gone as asked, and its follow is stopped; any other refusal says it goes on.
  const followWhenRefused = (words: string) => (refusal: unknown): string => {
    const { params } = refusal as { params?: { provider?: unknown; providerId?: unknown } };
    const left = refusalCode(refusal as { code?: unknown }) !== "media.not_found" ? []
      : going.filter((one) => one.ref.provider === params?.provider && one.ref.providerId === params?.providerId);
    if (stopFollowsOf(left) === 0) return say("followGoesOn");
    return followed.length > 1 ? say("followStoppedNamed", { title: left[0].title }) : words;
  };
  const removeSaying = (follow?: string, stop = false) => () =>
    removeMedia(told, (gone, rowsOnly, then) => {
      // THE FOLLOW IS STOPPED, NOT ONLY SAID STOPPED (B-689): both confirmations
      // removed the same titles and differed only in their sentence, so the
      // follow lived on everywhere. It is stopped by ITS key. Only for a
      // medium that WENT: a kept one is still there to follow.
      if (stop) stopFollowsOf(gone);
      if (gone.length < going.length) return;
      // NO FILE WENT WHERE NO FOLDER WAS LEFT: the sentence says the row left the library, never « deleted ».
      const none = rowsOnly === gone.length;
      const removed =
        titles.length > 1
          ? say(none ? "doneRowsOnlyMany" : "doneMany", { count: titles.length })
          : say(none ? "doneRowsOnly" : "done", { title: titles[0] });
      toast?.show({ message: `${follow ? `${removed} ${follow}` : removed}${then}` });
    }, control, asideToo && coming !== null ? settable(coming) : [], stop && follow ? followWhenRefused(follow) : undefined);
  const actions: DialogDescriptor["actions"] = [];
  if (followed.length > 0) {
    // WHERE EVERY FOLLOW ENDS WITH ITS FILM, the act says so too; NONE where the account follows nothing that stays.
    if (ownAct || !comesBack) actions.push({
      text: say(leaves.length > 0 ? "deleteAndLeave" : "deleteAndStop"),
      tone: "danger",
      run: removeSaying(say(leaves.length === 0 ? "followStopped" : followed.length === 1 ? "followLeft" : "followLeftSome"), true),
    });
    // NO FOLLOW IS KEPT THAT ENDS WITH ITS FILM: the choice is offered only where one stays.
    if (comesBack) actions.push({ text: say("deleteAndKeep"), run: removeSaying(say("followKept")) });
  } else {
    actions.push({ text: say("delete"), tone: "danger", run: removeSaying() });
  }
  actions.push({ text: say("cancel"), tone: "ghost", dismiss: true });
  dialog?.open({ heading, body, actions });
}

/**
 * The dialog a removal that cannot go draws — the media named, why, and
 * nothing offered but to close (operator ruling O-5 B, 2026-10-03).
 *
 * Args:
 *     blocked: The titles that cannot go, each with its identity and how many
 *         library rows hold it.
 *     why: The sentence saying why nothing is deleted.
 */
function openRefusedDialog(blocked: { title: string; ref: MediaRef; rows: number }[], why: string): void {
  dialog?.open({
    heading:
      blocked.length > 1 ? say("blockedHeadingMany", { count: blocked.length }) : say("blockedHeadingOne", { title: blocked[0].title }),
    body: [
      {
        type: "manifest",
        entries: blocked.map((one) => ({
          text: one.title,
          value: one.rows > 1 ? say("heldByRows", { count: one.rows }) : "",
        })),
      },
      { type: "paragraph", runs: [{ text: why }] },
    ],
    actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
  });
}
