// « Confirmer », « Corriger » and « Abandonner » — the verbs on a card the Plex check holds (demand E).
//
// They act on THE MATCH ITSELF: the operator judges the match Plex made without
// being sent through the candidates screen to confirm it. « Confirmer » answers
// at once and takes the card off « À traiter ». « Corriger » SENDS THE CORRECTION
// AT ONCE, carrying the identity the card holds (RULINGS 24): the medium is
// matched again to what we hold, and no candidates screen is opened. The
// resolution screen sends the same answer with the identity picked there.
//
// « ABANDONNER » IS THE WAY OUT WHEN PLEX NEVER SHOWS THE ITEM (the operator, 2026-11-30; DOIT-7):
// « Corriger » is refused while Plex shows nothing and « Revérifier » blocks again when nothing
// changed. It ends the journey and MOVES NOTHING ON DISK — never `journey-abandon`, which
// quarantines a staged folder. A confirmation naming the medium comes first (NE-DOIT-PAS-6).
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { refusalWords } from "../../lib/refusal";
import { queuedAct, sendVerb } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { registerVerb } from "../../lib/verbs";
import { journeyAddress, queueNow, servedCardOfJourney } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import { abandonedInPlace } from "../../lib/reasons";
import { heldCards } from "./abandon-verb";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { bridge, dialog, toast } from "../../lib/shell-doors";
import { plexFoundNothing } from "./card-markup";
import { watchPlexCheck } from "./plex-check-watch";
import { stoppedAt } from "./todo-order";
import type { Schemas } from "../../lib/contract-schemas";

/** The queue the card is drawn from, asked again once the match is answered. */
const QUEUE = ["/api/v1/acquisition/to-handle"];

/** The reads an abandoned journey leaves: the queue and the staging area, which both held its card. */
const LEFT_BY_ABANDON = [QUEUE, ["/api/v1/staging/media"]];

/** The resolution screen's address, before the folder it is about. */
const RESOLUTION_SCREEN = "/resolution/";

/** The status the contract answers a correction it will not make with. */
const REFUSED_CORRECTION = 409;

/** An identity a match is answered with. */
type Identity = Schemas["PlexMatch"];

// The cache the surfaces read, held from the install for the answers a pick sends.
let heldClient: QueryClient | null = null;

/**
 * The match a medium waits on, when its Plex match is to be confirmed.
 *
 * READ FROM THE QUEUE, never from the address: the candidates screen answers a
 * Plex match only while the queue still holds one for that medium.
 *
 * @param title The medium.
 * @param medium The staged medium the screen was opened on, when a card opened it (`mediaId`).
 * @returns The identity Plex matched it to, or null.
 */
export function heldMatch(title: string, medium?: string | null): Identity | null {
  return matchCard(title, medium)?.plexMatch ?? null;
}

/**
 * The card whose Plex match a resolution screen answers.
 *
 * BY THE STAGED MEDIUM ITS CARD CARRIED (rows 736, 643), where a card opened the screen: two folders of one
 * title each wait on their own match, and the first of the title is not the one tapped. A medium named that
 * waits on no match answers none, never its namesake's. Only a screen opened from no card reads by the title.
 *
 * @param title The folder's title, as the screen's address names it.
 * @param medium The staged medium the screen was opened on, when a card opened it.
 * @returns The card, or undefined where the queue holds none.
 */
function matchCard(title: string, medium?: string | null) {
  const settled = queueNow().settled;
  return medium == null ? settled.find((card) => card.title === title) : settled.find((card) => card.mediaId === medium);
}

/**
 * The journey a resolution screen's Plex answer is sent to.
 *
 * @param title The folder's title, as the screen's address names it.
 * @param medium The staged medium the screen was opened on, when a card opened it.
 * @returns The journey's key, or null where the queue serves none.
 */
export function journeyOfMatch(title: string, medium?: string | null): string | null {
  return matchCard(title, medium)?.journeyId ?? null;
}

/**
 * The journey of the folder a resolution screen is about — the one door still opened from a title.
 *
 * @param title The folder's title, as the screen's address names it.
 * @returns Its card's journey key, or null where the queue serves none.
 */
function journeyOfFolder(title: string): string | null {
  return queueNow().settled.find((card) => card.title === title)?.journeyId ?? null;
}

/**
 * Answers one medium's Plex match, and says it — or says it is held, refused, or failed.
 *
 * @param outcome Whether the match is the medium.
 * @param title The medium, for the words said of it.
 * @param identity The identity picked, which a correction carries.
 * @param carried The journey's key the tapped act carried (K4b-G1), null where it carried none, and
 *   undefined where the door was opened from no card — the resolution screen, addressed by its folder's
 *   title until its route is by id.
 * @returns True once it is taken or held, false when it was refused or failed.
 */
export async function answerMatch(
  outcome: "confirm" | "correct",
  title: string,
  identity?: Identity,
  carried?: string | null,
): Promise<boolean> {
  const journeyId = carried === undefined ? journeyOfFolder(title) : carried;
  // READ BEFORE THE SEND: what the refusal is worded against is the match the operator tapped on.
  const tapped = journeyId === null ? undefined : queueNow().settled.find((card) => card.journeyId === journeyId);
  const nothingFound = plexFoundNothing(journeyId === null ? heldMatch(title) : tapped?.plexMatch ?? null);
  // ADDRESSED BY THE JOURNEY'S KEY its card served; an act that carried none is not sent.
  if (journeyId === null) return notTaken(i18next.t("verbs.acquisition.failed"));
  const sent = await sendVerb("POST", journeyAddress(journeyId, "plex-match"),
    identity === undefined ? { outcome } : { outcome, identity });
  // HELD: the outbox keeps the answer, the match is not answered yet, and the queue is not read over it.
  if (sent.kind === "held") {
    toast?.show({ message: i18next.t("verbs.acquisition.held") });
    return true;
  }
  if (sent.kind === "refused") {
    // A CODE KEEPS ITS OWN WORDS. Without one, a correction refused on a folder Plex shows no item
    // for says the refusal and asserts no cause; a confirmation is no correction, and is not said as one.
    const unexplained = outcome === "correct" && nothingFound && sent.failure.status === REFUSED_CORRECTION;
    return notTaken(refusalWords(sent.failure,
      unexplained ? "verbs.acquisition.plexCorrectionRefused" : "verbs.acquisition.refused"));
  }
  if (sent.kind === "failed") return notTaken(i18next.t("verbs.acquisition.failed"));
  // A CORRECTION IS A CHECK UNDER WAY: its outcome is said when it comes.
  if (outcome === "correct" && heldClient !== null)
    watchPlexCheck(heldClient, journeyId, (tapped && stoppedAt(tapped)) ?? Math.floor(Date.now() / 1000),
      tapped?.title ?? title);
  await heldClient?.invalidateQueries({ queryKey: QUEUE });
  toast?.show({
    message: outcome === "correct"
      ? i18next.t("verbs.acquisition.plexCorrected", { title, choice: identity?.title ?? title })
      : i18next.t("verbs.acquisition.plexConfirmed", { title }),
  });
  return true;
}

/**
 * Says why an answer was not taken.
 *
 * @param message The sentence.
 * @returns False, always: the answer is still to be given.
 */
function notTaken(message: string): false {
  toast?.show({ message });
  return false;
}

/**
 * Whether the screen on show is one medium's resolution screen.
 *
 * @param title The medium.
 * @returns True when the address is that folder's.
 */
function onItsResolutionScreen(title: string): boolean {
  const path = location.pathname;
  return path.startsWith(RESOLUTION_SCREEN)
    && decodeURIComponent(path.slice(RESOLUTION_SCREEN.length)).normalize("NFC") === title;
}

/** What a journey is given up for, its words named so: Plex shows nothing for its medium, its folder is not found, or it is no medium. */
type GivenUp = "plexAbandon" | "lostAbandon";

/** Whether a card still stands on what it is given up for. */
const STILL: Record<GivenUp, (card: Schemas["QueueCard"]) => boolean> = {
  plexAbandon: (card) => plexFoundNothing(card.plexMatch ?? null),
  lostAbandon: abandonedInPlace,
};

/**
 * Abandons the journey of a medium Plex shows nothing for, or whose folder is not found, then says it — or says it is
 * held, refused, or failed.
 *
 * @param cause What it is given up for.
 * @param title The medium, for the words said of it.
 * @param journeyId The journey's key the tapped act carried.
 * @param tappedIn The panel the act was tapped in, which offers acts on a journey that has ended.
 */
async function abandonJourney(
  cause: GivenUp, title: string, journeyId: string | null, tappedIn: number | null,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.${cause}.${key}`, { title });
  // THE CARD TAPPED, by its own key: it must still stand on that cause.
  const card = journeyId === null ? undefined : await servedCardOfJourney(journeyId);
  // NO CARD OF IT DOES ANY MORE: nothing is asked, and no network is blamed for it.
  if (journeyId === null || card === undefined || !STILL[cause](card)) {
    return void toast?.show({ message: say("gone") });
  }
  const sent = await sendVerb("POST", journeyAddress(journeyId, "abandon"));
  // HELD: the outbox keeps the abandon, the journey has not ended, and the reads are not asked again.
  if (sent.kind === "held") return void toast?.show({ message: say("held") });
  if (sent.kind === "refused") {
    return void toast?.show({ message: refusalWords(sent.failure, `verbs.acquisition.${cause}.refused`) });
  }
  if (sent.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so what the reader
    // sees is read again and the next answer shows the truth.
    for (const queryKey of LEFT_BY_ABANDON) await heldClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  // THE SCREEN IS LEFT BEFORE ITS CARD GOES: read again under it, it would say no medium is identified.
  if (onItsResolutionScreen(title)) bridge.back();
  for (const queryKey of LEFT_BY_ABANDON) await heldClient?.invalidateQueries({ queryKey });
  closePanelOf(tappedIn);
  const queued = queuedAct(sent.answer);
  if (queued !== null) return sayQueued("abandon_journey", title, queued);
  toast?.show({ message: say("done") });
}

/**
 * Opens the confirmation that names the medium; nothing is sent before it is confirmed.
 *
 * @param cause What it is given up for.
 * @param title The medium.
 * @param journeyId The journey's key the tapped act carried, kept for the confirmation.
 */
function openJourneyAbandonConfirm(cause: GivenUp, title: string, journeyId: string | null): void {
  // A RELEASE A FOLLOW ASKED FOR: given up before it is filed, another is searched, and it is said here.
  const goesOn = cause === "lostAbandon"
    && heldCards().some((card) => card.journeyId === journeyId && card.requester?.via === "follow");
  const tappedIn = currentPanel();
  dialog?.open({
    heading: i18next.t("verbs.acquisition.abandon.heading", { title }),
    body: [{
      type: "paragraph",
      runs: [
        { text: i18next.t(`verbs.acquisition.${cause === "plexAbandon" ? "abandon" : cause}.bodyBefore`) },
        { text: title, strong: true },
        { text: i18next.t(`verbs.acquisition.${cause}.bodyAfter`) },
        ...(goesOn ? [{ text: i18next.t("verbs.acquisition.abandon.bodyFollow") }] : []),
      ],
    }],
    actions: [
      { text: i18next.t(`verbs.acquisition.${cause}.confirm`), tone: "danger", run: () => abandonJourney(cause, title, journeyId, tappedIn) },
      { text: i18next.t("verbs.acquisition.abandon.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares the verbs to the tap registry.
 *
 * @param client The cache the surfaces read.
 */
export function installPlexVerbs(client: QueryClient): void {
  heldClient = client;
  // EACH ANSWER HANDS ITS PROMISE BACK: the foot tapped is held until the server answered (`runVerb`).
  registerVerb("plex-confirm", (title, element) => answerMatch("confirm", title, undefined, idOn(element, "journeyId")));
  // « CORRIGER » MATCHES IT TO WHAT WE HOLD (RULINGS 24): the identity held is
  // the correction, so no candidates screen is asked for.
  registerVerb("plex-correct", (title, element) => {
    const journeyId = idOn(element, "journeyId");
    const card = journeyId === null ? undefined : queueNow().settled.find((one) => one.journeyId === journeyId);
    return answerMatch("correct", title, { title, ids: card?.ids ?? {} } as Identity, journeyId);
  });
  registerVerb("plex-abandon", (title, element) => openJourneyAbandonConfirm("plexAbandon", title, idOn(element, "journeyId")));
  registerVerb("lost-abandon", (title, element) => openJourneyAbandonConfirm("lostAbandon", title, idOn(element, "journeyId")));
}
