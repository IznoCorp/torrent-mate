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
import { compareMedia } from "../../lib/same-medium";
import i18next from "i18next";
import { takeWaiting } from "./take-waiting";
import { whileTaken } from "../../lib/act-taken";
import { onReplayed, sharedQueryClient } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { subjectName, type LibraryMedium } from "../../lib/decision-resolution";
import { sayWaiting } from "../../lib/queued-acts";
import { IDENTITY_ADDRESS, partlyCorrected, shownIdentity, waitsItsTurn } from "../../lib/library-identity";
import { queueNow, queueActions, stagedMediumOf, type Identity, type ResolveOutcome, type Subject } from "../../lib/queue";
import { isSetAside } from "../../lib/set-aside";
import { idOn } from "../../lib/act-ids";
import { mediumNamed } from "../../lib/medium-named";
import { bridge, panel, screens, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { baseTitle, folderTitle } from "../../lib/titles";
import { whenSeen } from "../../lib/when-seen";
import { answerMatch, heldMatch, journeyOfMatch } from "./plex-verbs";
import { chosenNamed } from "./chosen-name";
import { followCorrection, type Following } from "./followed-correction";
import { decisionOf, DECISIONS_QUERY, filedDecisionOf, filedFolderOf, pendingMediumOf } from "./decision-queries";
import { addressedFolder, correctedOf } from "./pending-decision";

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
// The card's own staged medium rides on its act (`data-staged-medium`, row 106). A FILED MEDIUM HAS NONE: its
// screen opens on the library folder its decision names, which its card's journey finds.
registerVerb("resolution", (folder, element) => {
  const medium = stagedMediumOf(element);
  const journey = idOn(element, "journeyId");
  const filed = typeof medium === "string" ? undefined : filedFolderOf(journey);
  return screens.resolution(filed ?? (folder || undefined), undefined, medium, journey);
});

/**
 * Names the folder an exit of the arbitration answers: the one its screen is drawn for.
 *
 * A SCREEN OPENED BY ITS ADDRESS CROSSED NO DOOR, so nothing named its folder: « Laisser tel quel » looked for a
 * folder called « null », found none and said nothing. What the act carries names it here, and a medium kept for
 * another folder's door is not this one's.
 *
 * @param folder The folder the act or its screen names; empty where neither does.
 * @param element The element tapped, which carries the staged medium where its screen knows it.
 * @returns The folder answered.
 */
function answering(folder: string, element: HTMLElement | undefined): string {
  const opened = String(store.read().state.resolveTarget ?? "");
  if (folder === "" || folder.normalize("NFC") === opened.normalize("NFC")) return opened;
  store.write({ resolveTarget: folder, resolveMedium: stagedMediumOf(element), resolveJourney: idOn(element, "journeyId") });
  return folder;
}

/** The identity a screen of the arbitration carries, before the folder it is about. */
const SCREEN_KEY = "resolution:";

/**
 * The folder of the arbitration screen an element stands in.
 *
 * @param element The element tapped.
 * @returns The folder; empty where it stands in no such screen.
 */
function screenFolder(element: HTMLElement | undefined): string {
  const screen = element?.closest?.<HTMLElement>(`[data-key^="${SCREEN_KEY}"]`);
  return screen?.dataset.key?.slice(SCREEN_KEY.length) ?? "";
}

/**
 * Says what an identification came to, once it has answered: never before, and a refusal with its reason.
 *
 * @param outcome What the act came to.
 * @param target The folder.
 * @param title The medium chosen.
 * @param medium Its name beside the folder's (`chosenNamed`), for the sentence that says both.
 */
export function sayResolved(
  outcome: ResolveOutcome | undefined, target: string, title: string, medium: string = mediumNamed({ title }),
): void {
  const say = (key: string) =>
    toast?.show({ message: i18next.t(`verbs.acquisition.${key}`, { target: baseTitle(folderTitle(target)), title, medium }) });
  if (typeof outcome === "object") return void toast?.show({ message: outcome.refused });
  if (outcome === "refused") return void say("identifyRefused");
  // KEPT BY THE OUTBOX: the queue's own act has said so ([850]), and nothing is identified yet.
  if (outcome === "held") return;
  // A RUN AT WORK: nothing resumes yet, and the queue shows it.
  if (outcome === "queued") return void sayWaiting("correct_identity", baseTitle(folderTitle(target)));
  say(outcome === "continued" ? "continuedNotIdentified" : outcome === "unread" ? "decisionsUnread" : "identified");
}

/**
 * Tells a correction followed what its choice came to. One kept until the network is back is neither taken nor refused.
 *
 * @param following The correction.
 * @param outcome What the act came to.
 */
export function tellFollowed(following: Following, outcome: ResolveOutcome | undefined): void {
  if (outcome === "identified" || outcome === "queued") following.answered();
  else if (outcome !== "held") following.forget();
}

// WHAT WAS KEPT OFFLINE SENDS THE FOLDER ON, AND NAMES NO MEDIUM: the decision it answers could not be read then. Said
// once it has left, or the card came back with its question and nothing told why.
onReplayed(({ path, body, answer }) => {
  const { outcome, choice } = (body ?? {}) as { outcome?: string; choice?: string };
  if (answer === undefined || outcome !== "resolved" || choice === undefined || !/\/staging\/media\/[^/]+\/continue$/.test(path)) return false;
  toast?.show({ message: i18next.t("verbs.acquisition.keptNotIdentified", { title: choice }) });
  return true;
});

// A CHOICE SENT WITHOUT ITS PAGE — left within its undo's seconds, or made offline — says what it came to.
onReplayed(({ path, body, answer }) => {
  const { title, provider, providerId } = (body ?? {}) as { title?: string; provider?: string; providerId?: number };
  const decisionId = path === IDENTITY_ADDRESS ? "" : /\/decisions\/([^/]+)\/resolve$/.exec(path)?.[1];
  if (answer === undefined || title === undefined || decisionId === undefined) return false;
  const partly = path === IDENTITY_ADDRESS ? partlyCorrected(answer) : null;
  if (partly !== null) {
    whenSeen(() => toast?.show({ message: partly }));
    return true;
  }
  const waits = waitsItsTurn(answer);
  // THE WRITE CARRIES NO YEAR: the decision it answered says it, read if this page has not yet. Not waited for here,
  // the outbox's next write is.
  const read = sharedQueryClient?.ensureQueryData(DECISIONS_QUERY).catch(() => undefined);
  void Promise.resolve(read).then(() => {
    const decision = decisionOf({ decisionId: decodeURIComponent(decisionId), journeyId: null });
    const medium = chosenNamed({ title, provider, providerId }, decision);
    whenSeen(() => toast?.show({ message: i18next.t(`verbs.acquisition.${waits ? "keptWaits" : "keptIdentified"}`, { medium }) }));
  });
  return true;
});

/**
 * The staged medium the arbitration answers: the tapped card's, if a card opened it, else the one
 * the decision waiting on its folder names — a screen « Corriger » opens has no card.
 *
 * @returns The `mediaId`; null where the card or the decision names none; undefined where no card
 *   opened it and no decision waits.
 */
export function resolveMedium(): string | null | undefined {
  const carried = openedOn().medium;
  if (carried !== undefined) return carried;
  return pendingMediumOf(String(store.read().state.resolveTarget));
}

/**
 * What the arbitration was opened on: what the card's act carried, else what the screen's address says.
 *
 * @returns The staged medium, undefined where neither names one, and the journey, null likewise.
 */
export function openedOn(): { medium: string | null | undefined; journey: string | null } {
  const { resolveMedium: carried, resolveJourney } = store.read().state;
  const address = new URLSearchParams(typeof location === "undefined" ? "" : location.search ?? "");
  return {
    medium: carried !== undefined ? carried as string | null : address.get("medium") ?? undefined,
    journey: (resolveJourney as string | null | undefined) ?? address.get("journey"),
  };
}

/**
 * What the arbitration answers: the decision waiting on a filed medium, else the medium of the library the screen was
 * opened to correct, which no staged medium names, else the staged medium (`resolveMedium`).
 *
 * @returns The subject; undefined where neither a card nor a decision names one.
 */
export function resolveSubject(): Subject | undefined {
  const { resolveTarget, resolveCorrection } = store.read().state;
  const { medium: carried, journey } = openedOn();
  const waiting = filedDecisionOf(String(resolveTarget), carried, journey);
  const corrected = typeof carried === "string" ? null : correctedOf(String(resolveTarget), resolveCorrection) ?? shownByAddress();
  return waiting ?? (corrected === null ? resolveMedium() : { identity: corrected });
}

/**
 * The library folder the screen was opened on by its address alone, once what it holds was shown there.
 *
 * @returns It; null where nothing of the library was shown under that address.
 */
function shownByAddress(): LibraryMedium["identity"] | null {
  const folder = addressedFolder(String(store.read().state.resolveTarget).normalize("NFC"));
  if (folder === null || !sharedQueryClient) return null;
  return typeof shownIdentity(sharedQueryClient, folder) === "object" ? folder : null;
}

/**
 * The staged medium the card that opened the arbitration carried, if one did.
 *
 * @returns The `mediaId`; undefined where no card opened the screen.
 */
export function carriedMedium(): string | undefined {
  const carried = openedOn().medium;
  return typeof carried === "string" && carried !== "" ? carried : undefined;
}

// A candidate picked: the folder becomes it, and the pick waits out its undo.
// ON A PLEX MATCH, the pick IS the correction: it is sent now, carrying the
// identity picked — the one held when it is the one picked.
registerVerb("resolve", (choice, element) => {
  const target = answering(screenFolder(element), element);
  bridge.back();
  // THE MATCH OF THE STAGED MEDIUM THE SCREEN WAS OPENED ON (rows 736, 643), never the first of the title.
  const medium = carriedMedium();
  const held = heldMatch(medium, openedOn().journey);
  if (held !== null) {
    // THE MEDIUM IS THE ONE THE TAPPED CARD NAMES BY ITS IDENTIFIERS, never one of its title: a remake and its
    // original are told apart by them alone. The card of the match held names none, and is that match.
    const number = Number(element?.dataset.providerId);
    const named = element?.dataset.provider;
    const tapped = named && Number.isInteger(number) ? { title: choice, ids: { [named]: number } } : undefined;
    const picked = tapped === undefined || compareMedia(held, tapped) === "same" ? held : tapped;
    void answerMatch("correct", target, picked, journeyOfMatch(medium, openedOn().journey));
    return;
  }
  // THE CANDIDATE TAPPED IS NAMED BY ITS PROVIDER AND ID, which its card carries: never by its title, which
  // two candidates can share. A tap that carries none only continues the folder.
  const providerId = Number(element?.dataset.providerId);
  const provider = element?.dataset.provider;
  const identity: Identity | undefined =
    provider && Number.isInteger(providerId) ? { provider, providerId, via: "pick", ...(choice ? { title: choice } : {}) } : undefined;
  // « IDENTIFIÉ » IS SAID ONCE THE SERVER ANSWERED: the choice waits out its undo first, and it was announced as done
  // for those seconds, a refusal after them bringing the card back without a word.
  const subject = resolveSubject();
  const chosen = choice || folderTitle(target);
  const named = identity === undefined ? mediumNamed({ title: chosen })
    : chosenNamed({ ...identity, title: chosen }, decisionOf(subject), target);
  const following = followCorrection(target, subject, identity, chosen);
  const undo = queueActions?.pick(target, choice, subject, identity, (outcome) => {
    tellFollowed(following, outcome);
    whenSeen(() => sayResolved(outcome, target, choice || target, named));
  });
  store.touch();
  const message = i18next.t("verbs.acquisition.chosen", { medium: named });
  toast?.show(typeof undo === "function"
    ? { message, undo: () => {
        // TOO LATE ONCE IT HAS LEFT, the page hidden meanwhile: « annulé » would be false.
        const undone = undo();
        if (undone) following.forget();
        const key = undone ? "choiceUndone" : "choiceGone";
        toast?.show({ message: i18next.t(`verbs.acquisition.${key}`, { title: baseTitle(folderTitle(target)) }) });
      } }
    : { message });
});

/**
 * Whether a folder no list waits on was left as it is before.
 *
 * @param medium Its staged medium, where it is known.
 * @returns True when its card is set aside.
 */
function leftAlready(medium: string | null | undefined): boolean {
  return Object.values(queueNow()).flat()
    .some((card) => typeof medium === "string" && card.mediaId === medium && isSetAside(card));
}

// Agreeing with the machine: the automatic result stands and the folder leaves
// the queue, because the operator has answered.
// On a Plex match, agreeing with the machine is confirming the match.
registerVerb("leave", (named, element) => {
  const target = answering(named, element);
  bridge.back();
  const medium = carriedMedium();
  if (heldMatch(medium, openedOn().journey) !== null) {
    void answerMatch("confirm", target, undefined, journeyOfMatch(medium, openedOn().journey));
    return;
  }
  // THE KEY IS THE FOLDER'S OWN where it is known: two folders can share a title.
  const folder = resolveSubject();
  const key = folder == null ? target : subjectName(folder);
  // « MIS DE CÔTÉ » IS SAID ONCE THE SERVER HAS TAKEN IT, never at the tap: over a refusal it announced what had
  // not happened. The tap is said by the standing words, since the screen and its button leave with it.
  return whileTaken(`leave-staged:${key}`, i18next.t("verbs.acquisition.leaving", { title: folderTitle(target) }), null,
    async () => {
      const answered = queueActions?.leave(target, folder) ?? null;
      store.touch();
      // NO CARD WAITS UNDER IT: said, and why — it was left already, or nothing asks about it any more.
      if (answered === null) return void toast?.show({ message: i18next.t(
        `verbs.acquisition.${leftAlready(resolveMedium()) ? "leftAlready" : "leftNothing"}`, { title: folderTitle(target) }) });
      if (await answered !== "left") return;
      toast?.show({ message: i18next.t("verbs.acquisition.left", { title: folderTitle(target) }) });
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
// else the one the screen's address names (a reload keeps nothing else, and the
// search's own address says neither). Never another folder's door's.
registerVerb("manual", (folder) => {
  const sameFolder = String(store.read().state.resolveTarget ?? "").normalize("NFC") === folder.normalize("NFC");
  if (!sameFolder) store.write({ resolveMedium: undefined, resolveJourney: null });
  const { medium, journey } = openedOn();
  store.write({ resolveTarget: folder, resolveMedium: medium, resolveJourney: journey });
  // The search STACKS over the arbitration (DECIDED 2 = A): its Retour gives
  // the arbitration back, and a pick in it gives back the list.
  screens.add(searchNameOf(folderTitle(folder)), "identify");
});
