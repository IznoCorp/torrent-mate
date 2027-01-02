// A TORRENT CREATED AND PUBLISHED AT A THIRD PARTY (L23 § 2.3, K7): its verbs,
// declared to the tap registry.
//
// THE PERSON READS EVERYTHING THAT WOULD BE SENT before confirming (O-1 = A,
// NE-DOIT-PAS-6 in the creating direction): the confirmation draws the sheet
// whole, and the gesture sends the digest of the one drawn. What TorrentMate
// itself refuses to send is said there, and then no button publishes.
//
// WHERE THE TRACKER KEEPS DRAFTS, « Publier en brouillon » stands beside it, and
// alone when only what is filled in on the site is missing (O-4 = A). The server
// says both: the interface computes neither (OPEN 3 = A).
//
// A PUBLICATION LEAVES NOW OR NOT AT ALL: its writes are never held offline to
// leave later by themselves (K7-G7).
//
// AN UNANSWERED ONE IS SETTLED BY THE PERSON (O-2 = A): « Elle y est » finishes
// it, « Elle n'y est pas » removes its torrent and asks first. A DRAFT THE SAME
// WAY: « Je l'ai publié » finishes it; « Je l'ai supprimé » and « Supprimer le
// brouillon » remove its torrent, and each asks first.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { needsListed } from "../../lib/client-answer";
import { CancelledError } from "@tanstack/react-query";
import { read, sharedQueryClient } from "../../lib/query-client";
import { sizeOf } from "../../lib/byte-size";
import type { DialogAction, DialogBlock, DialogDescriptor } from "../../ui/dialog/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { watchCrossSeed } from "./cross-seed-end";
import { answeredBy, gesture, originOf, refusedWords, say } from "./cross-seed-gesture";
import { isDraft, issueSentence, type CrossSeedPair } from "./cross-seed-state";
import { DOWNLOADS_KEY } from "../../lib/query-keys";

/** What a publication's request asks: publish, or keep it on the tracker as a draft. */
type UploadAct = "publication" | "draft";

// How long the sheet may take before the person is told it is being prepared.
const SAID_AFTER_MILLISECONDS = 600;

/**
 * Whether a pair's cross-seed is a publication of the person's: cutting it
 * withdraws nothing from the tracker.
 *
 * @param pair The pair.
 * @returns True for one published here, whether or not it was found again since;
 *     never for a draft, of which nothing is public.
 */
export function isPublished(pair: CrossSeedPair): boolean {
  return !isDraft(pair) && (pair.via === "upload" || pair.publication !== null);
}

/**
 * The address of one pair's publication.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 * @returns The path.
 */
function publicationPath(infoHash: string, tracker: string): string {
  return `/api/v1/torrents/${encodeURIComponent(infoHash)}/cross-seed/${encodeURIComponent(tracker)}/upload`;
}

/**
 * Everything the publication would send, as the confirmation's blocks (K7-G2).
 *
 * @param sheet The sheet.
 * @returns The blocks.
 */
function sheetBlocks(sheet: Schemas["PublicationSheet"]): DialogBlock[] {
  const label = (key: string) => say(`sheet.${key}`);
  const known = (value: string | null) => value ?? say("sheet.unknown");
  const text = (key: string, value: string | null, columns = false): DialogBlock =>
    ({ type: "excerpt", label: label(key), text: known(value), columns });
  return [
    {
      type: "facts",
      label: say("sheet.sent"),
      entries: (["title", "category", "language", "quality"] as const)
        .map((key) => ({ label: label(key), value: known(sheet[key]) })),
    },
    {
      type: "facts",
      label: say("sheet.files", { total: sizeOf(sheet.totalSize) }),
      entries: sheet.files.map((file) => ({ label: sizeOf(file.size), value: file.name })),
    },
    text("nfo", sheet.nfo, true),
    // The report is sent beside the NFO (C411's `mediainfo`), so it is read before it leaves too (O-1).
    text("mediainfo", sheet.mediainfo, true),
    text("description", sheet.description),
  ];
}

/**
 * What stands beside the buttons, and the buttons: both acts; today's window on
 * a tracker without drafts; the draft alone when only what is filled in on the
 * site is missing; and « Fermer » alone otherwise.
 *
 * @param infoHash The origin's hash.
 * @param sheet The sheet read.
 * @returns The footer and the actions.
 */
function sheetActs(infoHash: string, sheet: Schemas["PublicationSheet"]): Pick<DialogDescriptor, "footer" | "actions"> {
  const tracker = sheet.tracker;
  const issues = sheet.issues.map(issueSentence).join(" ");
  const ask = (text: string, act: UploadAct, tone?: "primary"): DialogAction =>
    ({ text, tone, run: () => upload(infoHash, tracker, sheet.digest, act) });
  const leave = (text: string): DialogAction => ({ text, tone: "ghost", dismiss: true });
  if (sheet.issues.length === 0) {
    const draft = sheet.drafts;
    return {
      footer: draft ? [{ type: "paragraph", runs: [{ text: say("draftSentence", { tracker }) }] }] : [],
      actions: [
        ask(say("uploadConfirm"), "publication", "primary"),
        ...(draft ? [ask(say("draftConfirm"), "draft")] : []),
        leave(say("cancel")),
      ],
    };
  }
  if (sheet.drafts && sheet.draftIssues.length === 0) {
    return {
      footer: [{ type: "warning", strong: say("draftOnlyBlocked"), text: say("draftOnly", { issues }) }],
      actions: [ask(say("draftConfirm"), "draft", "primary"), leave(say("close"))],
    };
  }
  return {
    footer: [{ type: "warning", strong: say("sheetBlocked"), text: issues }],
    actions: [leave(say("close"))],
  };
}

/**
 * The confirmation over one sheet: everything that would be sent, then its acts.
 *
 * @param infoHash The origin's hash.
 * @param origin The origin's title.
 * @param sheet The sheet read.
 * @returns The dialog.
 */
function sheetDialog(infoHash: string, origin: string, sheet: Schemas["PublicationSheet"]): DialogDescriptor {
  const tracker = sheet.tracker;
  const paragraph = (text: string): DialogBlock => ({ type: "paragraph", runs: [{ text }] });
  return {
    heading: say("uploadHeading", { tracker }),
    size: "full",
    body: [
      paragraph(say("uploadBody", { title: origin, tracker })),
      paragraph(say("uploadSearchFirst", { tracker })),
      ...sheetBlocks(sheet),
      paragraph(say("uploadRules", { tracker })),
    ],
    ...sheetActs(infoHash, sheet),
  };
}

/** The sheets asked and not yet answered: a second tap asks nothing (DOIT-4). */
const reading = new Set<string>();

/**
 * Opens the confirmation for « Créer et publier un torrent » over the sheet the
 * server answers — or says why it cannot be read.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker the torrent would be published on.
 */
export function openUploadConfirm(infoHash: string, tracker: string): void {
  const subject = `${infoHash}:${tracker}`;
  if (reading.has(subject)) return;
  reading.add(subject);
  const slow = setTimeout(() => toast?.show({ message: say("sheetLoading") }), SAID_AFTER_MILLISECONDS);
  const downloads = sharedQueryClient?.ensureQueryData({
    queryKey: DOWNLOADS_KEY, queryFn: async () => read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]),
  }) as Promise<Schemas["Downloads"]>;
  void Promise.all([downloads, read<Schemas["PublicationSheet"]>(publicationPath(infoHash, tracker))])
    .then(([held, sheet]) => {
      const origin = originOf(needsListed(held), infoHash);
      // ANOTHER CONFIRMATION OPENED MEANWHILE is not covered.
      if (origin === undefined || dialog?.isOpen()) return;
      dialog?.open(sheetDialog(infoHash, origin.title, sheet));
    })
    .catch((failure: unknown) => {
      if (answeredBy(failure)) toast?.show({ message: refusedWords(failure, "refusedUpload") });
      // A read the cache's reset cancelled says nothing; any other silence is said.
      else if (!(failure instanceof CancelledError)) toast?.show({ message: say("sheetUnread") });
    })
    .finally(() => {
      clearTimeout(slow);
      reading.delete(subject);
    });
}

/** The uploads asked and not yet answered: a second tap asks nothing (DOIT-4). */
const uploading = new Set<string>();

/**
 * Asks ONE upload and says it is queued, never « occupé »; the pair reads « en
 * file » until its outcome arrives on the stream (F59). EVERY REQUEST SAYS ITS
 * ACT (K7-G13): there is no default.
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker the torrent is published on.
 * @param sheet The digest of the sheet the person read.
 * @param act Publish it, or keep it there as a draft.
 */
function upload(infoHash: string, tracker: string, sheet: string, act: UploadAct): void {
  const subject = `${infoHash}:${tracker}`;
  if (uploading.has(subject)) return;
  uploading.add(subject);
  const queued = act === "draft" ? "draftQueued" : "uploadQueued";
  void gesture("POST", publicationPath(infoHash, tracker), { sheet, act },
    () => {
      watchCrossSeed(infoHash, [tracker]);
      return say(queued, { tracker });
    },
    { refusals: "refusedUpload" }).finally(() => uploading.delete(subject));
}

/**
 * Records whether an unanswered publication, or a draft, is on the tracker
 * (K7-G6, G17).
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 * @param published Whether the person saw it there.
 * @param done The sentence that says it was recorded.
 */
function settle(
  infoHash: string, tracker: string, published: boolean,
  done: "settleYesDone" | "settleNoDone" | "draftGoneDone",
): void {
  void gesture("PUT", `${publicationPath(infoHash, tracker)}/outcome`, { published },
    () => say(done, { tracker }), { refusals: "refusedSettle" });
}

/**
 * Deletes one draft from the tracker, and its torrent from the client (K7-G16).
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 */
function discard(infoHash: string, tracker: string): void {
  void gesture("DELETE", `${publicationPath(infoHash, tracker)}/draft`, undefined,
    () => say("discardDone", { tracker }), { refusals: "refusedDiscard" });
}

/**
 * Opens the confirmation for « Supprimer le brouillon »: it leaves the tracker
 * and its torrent leaves the client.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 */
function openDiscardConfirm(infoHash: string, tracker: string): void {
  dialog?.open({
    heading: say("discardHeading", { tracker }),
    body: [{ type: "paragraph", runs: [{ text: say("discardBody", { tracker }) }] }],
    actions: [
      {
        text: i18next.t("screens.crossSeed.panel.draftDiscard"), tone: "danger",
        run: () => discard(infoHash, tracker),
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Opens the confirmation for « Je l'ai supprimé »: its torrent leaves the
 * client, and one published meanwhile would be left with nobody to share it.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 */
function openDraftGoneConfirm(infoHash: string, tracker: string): void {
  dialog?.open({
    heading: say("draftGoneHeading", { tracker }),
    body: [
      { type: "paragraph", runs: [{ text: say("draftGoneBody") }] },
      { type: "warning", strong: say("settleNoWarning"), text: say("draftGoneRisk", { tracker }) },
    ],
    actions: [
      {
        text: i18next.t("screens.crossSeed.panel.draftGone"), tone: "danger",
        run: () => settle(infoHash, tracker, false, "draftGoneDone"),
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Opens the confirmation for « Elle n'y est pas »: its torrent leaves the
 * client, and a second publication of one that IS there would be a duplicate.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 */
function openAbsentConfirm(infoHash: string, tracker: string): void {
  dialog?.open({
    heading: say("settleNoHeading", { tracker }),
    body: [
      { type: "paragraph", runs: [{ text: say("settleNoBody") }] },
      { type: "warning", strong: say("settleNoWarning"), text: say("settleNoRisk", { tracker }) },
    ],
    actions: [
      { text: say("settleNoConfirm"), tone: "danger", run: () => settle(infoHash, tracker, false, "settleNoDone") },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares one verb on a pair, its value `<origin hash>:<tracker>`.
 *
 * @param name The verb.
 * @param act What it does with the two.
 */
function onPair(name: string, act: (infoHash: string, tracker: string) => void): void {
  registerVerb(name, (value) => {
    const [infoHash, tracker] = value.split(":");
    if (infoHash && tracker) act(infoHash, tracker);
  });
}

/* « CRÉER ET PUBLIER UN TORRENT » on a pair, from the torrent's panel. */
onPair("cross-seed-upload", openUploadConfirm);

/* THE TWO ANSWERS to an unanswered publication, on its row. */
onPair("cross-seed-there", (infoHash, tracker) => settle(infoHash, tracker, true, "settleYesDone"));
onPair("cross-seed-not-there", openAbsentConfirm);

/* A DRAFT'S ACTS, on its row: published on the site, deleted there, or deleted from here. */
onPair("cross-seed-draft-published", (infoHash, tracker) => settle(infoHash, tracker, true, "settleYesDone"));
onPair("cross-seed-draft-gone", openDraftGoneConfirm);
onPair("cross-seed-draft-discard", openDiscardConfirm);
