// A TORRENT CREATED AND PUBLISHED AT A THIRD PARTY (L23 § 2.3, K7): its verbs,
// declared to the tap registry.
//
// THE PERSON READS EVERYTHING THAT WOULD BE SENT before confirming (O-1 = A,
// NE-DOIT-PAS-6 in the creating direction): the confirmation draws the sheet
// whole, and the gesture sends the digest of the one drawn. What TorrentMate
// itself refuses to send is said there, and then no button publishes.
//
// A PUBLICATION LEAVES NOW OR NOT AT ALL: its writes are never held offline to
// leave later by themselves (K7-G7).
//
// AN UNANSWERED ONE IS SETTLED BY THE PERSON (O-2 = A): « Elle y est » finishes
// it, « Elle n'y est pas » removes its torrent and asks first.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { CancelledError } from "@tanstack/react-query";
import { read, sharedQueryClient } from "../../lib/query-client";
import { sizeOf } from "../../lib/byte-size";
import type { DialogBlock, DialogDescriptor } from "../../ui/dialog/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { answeredBy, gesture, originOf, refusedWords, say } from "./cross-seed-gesture";
import { issueSentence, type CrossSeedPair } from "./cross-seed-state";
import { downloadsKey } from "./queries";

// How long the sheet may take before the person is told it is being prepared.
const SAID_AFTER_MILLISECONDS = 600;

/**
 * Whether a pair's cross-seed is a publication of the person's: cutting it
 * withdraws nothing from the tracker.
 *
 * @param pair The pair.
 * @returns True for one published here, whether or not it was found again since.
 */
export function isPublished(pair: CrossSeedPair): boolean {
  return pair.via === "upload" || pair.publication !== null;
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
    text("description", sheet.description),
  ];
}

/**
 * The confirmation over one sheet: with an issue, nothing publishes.
 *
 * @param infoHash The origin's hash.
 * @param origin The origin's title.
 * @param sheet The sheet read.
 * @returns The dialog.
 */
function sheetDialog(infoHash: string, origin: string, sheet: Schemas["PublicationSheet"]): DialogDescriptor {
  const tracker = sheet.tracker;
  const paragraph = (text: string): DialogBlock => ({ type: "paragraph", runs: [{ text }] });
  const blocked = sheet.issues.length > 0;
  return {
    heading: say("uploadHeading", { tracker }),
    size: "full",
    body: [
      paragraph(say("uploadBody", { title: origin, tracker })),
      paragraph(say("uploadSearchFirst", { tracker })),
      ...sheetBlocks(sheet),
      paragraph(say("uploadRules", { tracker })),
    ],
    footer: blocked
      ? [{ type: "warning", strong: say("sheetBlocked"), text: sheet.issues.map(issueSentence).join(" ") }]
      : [],
    actions: blocked
      ? [{ text: say("close"), tone: "ghost", dismiss: true }]
      : [
        { text: say("uploadConfirm"), tone: "primary", run: () => upload(infoHash, tracker, sheet.digest) },
        { text: say("cancel"), tone: "ghost", dismiss: true },
      ],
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
    queryKey: downloadsKey, queryFn: async () => read<Schemas["Downloads"]>(downloadsKey[0]),
  }) as Promise<Schemas["Downloads"]>;
  void Promise.all([downloads, read<Schemas["PublicationSheet"]>(publicationPath(infoHash, tracker))])
    .then(([held, sheet]) => {
      const origin = originOf(held, infoHash);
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
 * file » until its outcome arrives on the stream — the SAME two events a found
 * cross-seed ends by (F59).
 *
 * @param infoHash The origin's hash.
 * @param tracker The tracker the torrent is published on.
 * @param sheet The digest of the sheet the person read.
 */
function upload(infoHash: string, tracker: string, sheet: string): void {
  const subject = `${infoHash}:${tracker}`;
  if (uploading.has(subject)) return;
  uploading.add(subject);
  void gesture("POST", publicationPath(infoHash, tracker), { sheet }, () => say("uploadQueued", { tracker }),
    { neverHeld: true, refusals: "refusedUpload" }).finally(() => uploading.delete(subject));
}

/**
 * Records whether an unanswered publication is on the tracker (K7-G6).
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 * @param published Whether the person saw it there.
 */
function settle(infoHash: string, tracker: string, published: boolean): void {
  void gesture("PUT", `${publicationPath(infoHash, tracker)}/outcome`, { published },
    () => say(published ? "settleYesDone" : "settleNoDone", { tracker }),
    { neverHeld: true, refusals: "refusedSettle" });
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
      { type: "warning", strong: i18next.t("verbs.crossSeed.settleNoWarning"), text: say("settleNoRisk", { tracker }) },
    ],
    actions: [
      { text: say("settleNoConfirm"), tone: "danger", run: () => settle(infoHash, tracker, false) },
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
onPair("cross-seed-there", (infoHash, tracker) => settle(infoHash, tracker, true));
onPair("cross-seed-not-there", openAbsentConfirm);
