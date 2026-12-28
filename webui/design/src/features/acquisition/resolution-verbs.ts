// THE CANDIDATES SCREEN'S VERBS, and the take, declared to the tap registry.
//
// « Récupérer maintenant » — take a medium the queue is holding — is the
// arrivals' act: it moves an item out of what is waiting and into what is in
// flight. The verb's NAME (`data-take`) does not change; what moved is the
// reader.
//
// WHY THE READER HAD TO MOVE, and it is **B-309**. The document's delegation
// carried TWO branches for `data-take`. The release picker's was checked first
// and had no guard, so it swallowed the one a medium's own panel emits — where
// the value is a TITLE and not an index into the releases. `Number(title)` is
// NaN, the lookup answered undefined, and reading its `res` threw. The tap
// raised a TypeError, the panel closed, and nothing was taken. The panel's own
// branch, further down the same chain, was unreachable.
//
// THE FIRST REPAIR TOLD THE TWO APART BY WHAT THEY CARRIED — an index is the
// picker's, a title is the panel's — through a door the engine asked before
// its own branch. THAT GUARD HAS NO SUBJECT ANY MORE: the picker says
// `data-pick-release` now, so this name has one meaning and one reader, and
// the arbitration it needed is gone rather than guarded. Which is also what
// let this move onto the registry at all: the registry holds one handler per
// name, and a name two features claimed could never have had one.
import i18next from "i18next";
import { takeWaiting } from "./take-waiting";
import { whileTaken } from "../../lib/act-taken";
import { registerVerb } from "../../lib/verbs";
import { queueNow, queueActions, stagedMediumOf, type Identity } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import { bridge, panel, screens, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { baseTitle } from "../../lib/titles";
import { answerMatch, heldMatch, journeyOfMatch } from "./plex-verbs";
import { pendingMediumOf } from "./decision-queries";

/**
 * Takes the medium a `data-take` value names.
 *
 * WHETHER THE QUEUE IS STILL HOLDING IT IS READ FROM THE QUEUE, never from the
 * value's SHAPE. This is no longer telling two doors apart — it is refusing to
 * act on a medium that has since left what is waiting, which a panel drawn
 * before a refresh can still name.
 *
 * THE PANEL CLOSES AND THE PAGE IS REDRAWN HERE, inside the tap's own commit:
 * the branch this replaces closed the panel and waited 260 ms before acting,
 * which is B-249's shape, and R123 reads the queue at 120 ms to say it is gone.
 */
registerVerb("take", (value, element) => {
  // THE CARD IS THE ONE THE ACT CARRIED, by its acquisition id (served-state P1): a title names every card
  // of that name, and an act that carried no follow key or no card is refused, never found by the title.
  const key = idOn(element, "followKey");
  const acquisitionId = idOn(element, "acquisitionId");
  if (key === null || acquisitionId === null) return;
  if (!queueNow().takeable.some((one) => one.acquisitionId === acquisitionId)) return;
  panel.close();
  return takeWaiting({ followKey: key, acquisitionId }, value);
});

/* THE ARBITRATION'S VERBS. The folder answered is the one the screen was opened
   on (`state.resolveTarget`), never an attribute's value: what `data-resolve`
   carries is the CHOSEN CANDIDATE. Each leaves the screen and acts in the same
   tap. */

/**
 * Opens the arbitration: a folder's, or the first stuck one when none is named.
 */
// The card's own staged medium rides on its act (`data-staged-medium`, row 106).
registerVerb("resolution", (folder, element) =>
  screens.resolution(folder || undefined, undefined, stagedMediumOf(element)));

/**
 * The staged medium the arbitration answers: the tapped card's, if a card opened it, else the one
 * the decision waiting on its folder names — a screen « Corriger » opens has no card.
 *
 * @returns The `mediaId`; null where the card or the decision names none; undefined where no card
 *   opened it and no decision waits.
 */
export function resolveMedium(): string | null | undefined {
  const { resolveTarget, resolveMedium: carried } = store.read().state;
  if (carried !== undefined) return carried as string | null;
  const lists = queueNow();
  // The cards of every list the screen reads; a list a caller's cache does not hold is empty.
  const cards = [
    ...(lists.stuck ?? []), ...(lists.moving ?? []), ...(lists.settled ?? []),
    ...(lists.arrivals ?? []), ...(lists.blocked ?? []), ...(lists.inFlight ?? []),
  ];
  return pendingMediumOf(String(resolveTarget), cards);
}

/**
 * The staged medium the card that opened the arbitration carried, if one did.
 *
 * @returns The `mediaId`; undefined where no card opened the screen.
 */
export function carriedMedium(): string | undefined {
  const carried = store.read().state.resolveMedium;
  return typeof carried === "string" && carried !== "" ? carried : undefined;
}

// A candidate picked: the folder becomes it, and the pick waits out its undo.
// ON A PLEX MATCH, the pick IS the correction: it is sent now, carrying the
// identity picked — the one held when it is the one picked.
registerVerb("resolve", (choice, element) => {
  const target = store.read().state.resolveTarget as string;
  bridge.back();
  // THE MATCH OF THE STAGED MEDIUM THE SCREEN WAS OPENED ON (rows 736, 643), never the first of the title.
  const medium = carriedMedium();
  const held = heldMatch(target, medium);
  if (held !== null) {
    void answerMatch("correct", target, held.title === choice ? held : { title: choice }, journeyOfMatch(target, medium));
    return;
  }
  // THE CANDIDATE TAPPED IS NAMED BY ITS PROVIDER AND ID, which its card carries: never by its title, which
  // two candidates can share. A tap that carries none only continues the folder.
  const providerId = Number(element?.dataset.providerId);
  const provider = element?.dataset.provider;
  const identity: Identity | undefined =
    provider && Number.isInteger(providerId) ? { provider, providerId, via: "pick" } : undefined;
  const undo = queueActions?.pick(target, choice, resolveMedium(), ...(identity ? [identity] : []));
  store.touch();
  const message = i18next.t("verbs.acquisition.resolved", { choice: choice || target });
  toast?.show(typeof undo === "function"
    ? { message, undo: () => {
        undo();
        toast?.show({ message: i18next.t("verbs.acquisition.choiceUndone", { title: baseTitle(target) }) });
      } }
    : { message });
});

// Agreeing with the machine: the automatic result stands and the folder leaves
// the queue, because the operator has answered.
// On a Plex match, agreeing with the machine is confirming the match.
registerVerb("leave", () => {
  const target = store.read().state.resolveTarget as string;
  bridge.back();
  const medium = carriedMedium();
  if (heldMatch(target, medium) !== null) {
    void answerMatch("confirm", target, undefined, journeyOfMatch(target, medium));
    return;
  }
  // THE KEY IS THE FOLDER'S OWN where it is known: two folders can share a title.
  const folder = resolveMedium();
  // « MIS DE CÔTÉ » IS SAID ONCE THE SERVER HAS TAKEN IT, never at the tap: over a refusal it announced what had
  // not happened. The tap is said by the standing words, since the screen and its button leave with it.
  return whileTaken(`leave-staged:${folder ?? target}`, i18next.t("verbs.acquisition.leaving", { title: target }), null,
    async () => {
      const answered = queueActions?.leave(target, folder);
      store.touch();
      if (await answered !== "left") return;
      toast?.show({ message: i18next.t("verbs.acquisition.left", { title: target }) });
    });
});

/**
 * The words of a release name that say how the file was made, not what it is: the source, the codec,
 * the resolution, the audio, the platform and the release's own flags. A name is cut at the first one.
 * Compared whole, in lower case, to a name's tokens.
 */
const RELEASE_TAGS = new Set([
  "web", "webrip", "web-dl", "webdl", "hdtv", "bluray", "bdrip", "brrip", "dvdrip", "hdrip", "remux", "uhd",
  "xvid", "divx", "x264", "x265", "h264", "h265", "avc", "hevc", "10bit",
  "aac", "ac3", "eac3", "dts", "ddp", "ddp5", "dd5", "truehd", "atmos",
  "hdr", "hdr10", "sdr", "amzn", "nf", "dsnp", "hmax", "atvp",
  "480p", "576p", "720p", "1080p", "2160p", "proper", "repack", "internal", "mkv", "mp4", "avi",
]);

/**
 * The language words of a release name. They tag a release as much as a codec does, yet they are also
 * words of titles (« The French Dispatch »), so they never cut a name: only a trailing one is dropped.
 */
const LANGUAGE_TAGS = new Set([
  "multi", "vostfr", "french", "truefrench", "subfrench", "vff", "vfq", "vf2", "vfi",
]);

/** A year, as a release names it. */
const YEAR = /^(?:19|20)\d{2}$/;

/**
 * The name to search for, from a release's folder name: its title, and the year when it names one.
 *
 * THE NAME IS CUT AT THE FIRST TAG, never filtered of them: a title word that is also a tag
 * (« Web », « The French Dispatch ») stays, and so does whatever follows the first tag of a kind this
 * list does not know — a provider answers nothing to a search that carries them, but a cut leaves the
 * title alone. The first word is always the title's. A year ends the title when one follows it: tags
 * before the year belong to the title (« The Avc Show 2020 »). Brackets and a lone dash are separators,
 * and a dash-joined token is a tag when its first part is one (« XviD-TMDEV », « H264-GRP »).
 *
 * @param folder The folder's name.
 * @returns The title's words, separated by one space.
 */
export function searchNameOf(folder: string): string {
  const tokens = folder
    .replace(/\b([hHxX])\.(26[45])\b/g, "$1$2")
    .split(/[._\s[\](){}]+/)
    .filter((token) => token !== "" && !/^[-–]+$/.test(token));
  const isTag = (token: string) => {
    const word = token.toLowerCase();
    return RELEASE_TAGS.has(word) || RELEASE_TAGS.has(word.split("-")[0]);
  };
  const year = tokens.findIndex((token, index) => index > 0 && YEAR.test(token));
  const cut = tokens.findIndex((token, index) => index > 0 && index > year && isTag(token));
  const title = tokens.slice(0, cut === -1 ? tokens.length : cut);
  while (title.length > 1 && LANGUAGE_TAGS.has(title[title.length - 1].toLowerCase())) title.pop();
  return title.join(" ");
}

// No match for the folder: a pre-filled identification search, its query the
// folder's title without its release tags. THE FOLDER IS NAMED to the search as
// the one it identifies, whatever opened the arbitration: the screen's heading
// and the identification read it, and a screen reached by its address crossed
// no door to write it. Its staged medium goes with it, as the screen opener
// writes the pair (`app/history-bridge.ts`): the one this folder's door carried,
// and none where the door was another folder's — a medium never outlives its target.
registerVerb("manual", (folder) => {
  const { resolveTarget, resolveMedium: carried } = store.read().state;
  const sameFolder = String(resolveTarget ?? "").normalize("NFC") === folder.normalize("NFC");
  store.write({ resolveTarget: folder, resolveMedium: sameFolder ? carried : undefined });
  // The search STACKS over the arbitration (DECIDED 2 = A): its Retour gives
  // the arbitration back, and a pick in it gives back the list.
  screens.add(searchNameOf(folder), "identify");
});
