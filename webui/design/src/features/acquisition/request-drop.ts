// « Abandonner la demande » — a ONE-OFF request nothing was grabbed for, dropped by the one who asked (row 1016).
//
// A season asked once from a sheet (a follow of scope `request`) had no way out before it grabbed: its card offered
// « Suivre » alone, its panel and its journey no cancel. The way out is the server's EXISTING `deleteFollow`: the
// caller leaves the request, and the last one leaving removes it softly — its want that holds no torrent is closed
// (`abandoned`), so no pass takes it and the queue lists its card no more (`app/acquisition/follows.py`, `remove`). NOTHING
// IS DOWNLOADED AND NOTHING IS DELETED, and a one-off is never restored (`restoreFollow` refuses it): the request
// comes back only when the season is asked again. The confirmation says exactly that, and only it calls the operation.
//
// ONE DERIVATION, read by the card's foot, its panel and its journey (one card, one behaviour, R43): the act stands
// on a card no tunnel carries and no rung past the search was reached on, that the signed-in account alone asked for,
// once (`via` = `request`) — the server refuses anyone else (`acquisition.not_requester`).
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { dialog, icons, toast } from "../../lib/shell-doors";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalCode, refusalWords } from "../../lib/refusal";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { leftByTheTriage } from "../../lib/arrival-slots";
import { FOLLOW_KEY, idOn } from "../../lib/act-ids";
import { titledRuns } from "./title-runs";
import { sendVerb } from "./verb-outcome";
import type { MediumCardFoot } from "./card-markup";
import type { Action } from "../../ui/panel/contract";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** The act's verb: `data-request-drop` on a foot, `request-drop` in a panel's target. */
export const REQUEST_DROP = "request-drop";

/** The mark an act carries when the request it drops holds a complete download that is never filed. */
const LEFT_DOWNLOAD = "left-download";

/** The mark an act carries when what it drops was asked once: the server is told, and ends no follow for it. */
const ONE_REQUEST = "one-request";

/**
 * The marks an act carries beside its key: that the request it drops holds a complete download that is never
 * filed (the confirmation then says the torrent stays, never « rien n'a été téléchargé »), and that it was asked
 * once — the show may have been followed since the card was drawn, and that follow is not what the act names.
 *
 * @param card The card.
 * @returns Them, by name.
 */
function marksOf(card: RequestCard): Record<string, string> {
  return {
    ...(leftByTheTriage(card) ? { [LEFT_DOWNLOAD]: "1" } : {}),
    ...(askedOnce(card) ? { [ONE_REQUEST]: "1" } : {}),
  };
}

/** Where a one-off asked: the contract's own `via` token. */
const ASKED_ONCE = "request";

/** Where a request stands whose follow, or whose one-off, was removed: the contract's own `via` tokens. */
const REMOVED: ReadonlySet<string> = new Set(["followRemoved", "requestRemoved"]);

/** The rungs a grabbed torrent has reached: from « attrapé » on, something was taken. */
const TAKEN_RUNGS: ReadonlySet<string> = new Set(["grabbed", "downloading", "arrived", "identified", "shelved", "verified"]);

/** The states of a rung its acquisition has not reached. */
const UNREACHED: ReadonlySet<string> = new Set(["pending", "skipped"]);

/** The reads a dropped request leaves: the queue its card stood in, and the follows. */
const LEFT = [QUEUE_KEY, FOLLOWS_KEY];

/** What the derivation reads of a card. */
type RequestCard = {
  journeyId?: string | null;
  ids?: Record<string, number | string> | null;
  kind?: string | null;
  requester?: { via?: string | null } | null;
  requesters?: readonly { id: string; via?: string | null }[];
  ladder?: readonly { rung: string; state: string; reason?: string | null }[];
};

/**
 * Whether anything was taken for the card's request.
 *
 * @param card The card.
 * @returns True once a rung from « attrapé » on is reached.
 */
export function somethingTaken(card: Pick<RequestCard, "ladder">): boolean {
  return (card.ladder ?? []).some((rung) => TAKEN_RUNGS.has(rung.rung) && !UNREACHED.has(rung.state));
}

/**
 * The follow key a one-off request is dropped by, where the account may drop it.
 *
 * @param card The card, as the queue serves it.
 * @param accountId The signed-in account's id.
 * @returns The request's key when the card is a one-off the account alone asked for, nothing grabbed; else null.
 */
export function droppableRequestKey(card: RequestCard, accountId: string | undefined): string | null {
  // A TUNNEL CARRIES IT: something was downloaded, and its own verbs answer for it.
  if (accountId === undefined || card.journeyId != null) return null;
  const requesters = card.requesters ?? [];
  // THE CALLER ALONE: a co-requester's leave keeps the request running for the others, which is not « abandoned ».
  if (requesters.length === 0 || requesters.some((one) => one.id !== accountId)) return null;
  // A DOWNLOAD COMPLETE THE ARRIVAL WATCH WILL NEVER TAKE (kept for seeding only, not this instance's, taken once
  // already, superseded): its request ends by this act too. The server closes the ask and leaves the torrent as
  // it is in the client. A film's follow is its one ask, as a one-off is; a SHOW's follow is more than the
  // episode on the card, and is ended from its own panel (« Ne plus suivre »), never from one episode. A follow
  // ALREADY REMOVED holds nothing but this request, a show's included: no other act could end it.
  if (leftByTheTriage(card)) {
    return card.kind === "movie" || viaOf(card) === ASKED_ONCE || askRemoved(card) ? followKeyOf(card) : null;
  }
  if (viaOf(card) !== ASKED_ONCE) return null;
  if (somethingTaken(card)) return null;
  return followKeyOf(card);
}

/**
 * Where the card's one asker asked: its own `via` where the server serves it (row 586), else the card's first
 * asker's, which is the same account.
 *
 * @param card The card.
 * @returns The contract's `via` token, or undefined.
 */
function viaOf(card: Pick<RequestCard, "requester" | "requesters">): string | null | undefined {
  return (card.requesters ?? [])[0]?.via ?? card.requester?.via;
}

/**
 * Whether the card is a request made once (a season asked from a sheet), which no standing follow holds.
 *
 * @param card The card.
 * @returns True when its one asker asked it once: it has no profile page of its own.
 */
export function askedOnce(card: RequestCard): boolean {
  return viaOf(card) === ASKED_ONCE;
}

/**
 * Whether the follow, or the one-off, that asked for the card was removed: an act on that follow finds none.
 *
 * @param card The card.
 * @returns True when nothing standing asks for it.
 */
export function askRemoved(card: Pick<RequestCard, "requester" | "requesters">): boolean {
  return REMOVED.has(viaOf(card) ?? "");
}

/**
 * The words the act wears, on a foot and in a panel.
 *
 * @returns « Abandonner la demande ».
 */
export function requestDropLabel(): string {
  return i18next.t("verbs.acquisition.requestDrop.act");
}

/**
 * The card's foot that drops the request, where the card offers it.
 *
 * @param card The card.
 * @param title The card's title, the verb's value.
 * @param accountId The signed-in account's id.
 * @returns The foot, or undefined where the card is no droppable one-off.
 */
export function requestDropFoot(card: RequestCard, title: string, accountId: string | undefined): MediumCardFoot | undefined {
  const key = droppableRequestKey(card, accountId);
  return key === null ? undefined
    : {
      label: requestDropLabel(),
      attributes: {
        [`data-${REQUEST_DROP}`]: title, [`data-${FOLLOW_KEY}`]: key,
        ...Object.fromEntries(Object.entries(marksOf(card)).map(([name, value]) => [`data-${name}`, value])),
      },
    };
}

/**
 * The panel's act that drops the request — the follow panel's and the journey's, the same as the card's foot (R43).
 *
 * @param card The card the panel stands for, if any.
 * @param title The card's title, the verb's value.
 * @param accountId The signed-in account's id.
 * @returns The act, or null where the card is no droppable one-off.
 */
export function requestDropAction(card: RequestCard | undefined, title: string, accountId: string | undefined): Action | null {
  const key = card === undefined ? null : droppableRequestKey(card, accountId);
  return key === null ? null
    : {
      text: requestDropLabel(), icone: icons.trash, ton: "danger",
      target: { [REQUEST_DROP]: title, [FOLLOW_KEY]: key, ...(card === undefined ? {} : marksOf(card)) },
    };
}

/**
 * Drops the request, then says it — or says it is held, refused, or failed.
 *
 * @param title The request's medium, for the words said of it.
 * @param key The follow key the tapped act carried.
 * @param left Whether its complete download stays in the client.
 * @param once Whether it was asked once: a follow taken since is then left standing.
 */
async function dropRequest(title: string, key: string | null, left: boolean, once: boolean): Promise<void> {
  const say = (word: string) => i18next.t(`verbs.acquisition.requestDrop.${word}`, { title });
  // AN ACT THAT CARRIED NO KEY IS REFUSED AND SAID, never found again by its title.
  if (key === null) return void toast?.show({ message: say("refused") });
  const tappedIn = currentPanel();
  const sent = await sendVerb("DELETE", `/api/v1/acquisition/followed/${followSegment(key)}${once ? "?requestOnly=1" : ""}`);
  // HELD: the outbox keeps the leave, the request goes on until it is sent, and nothing is read again.
  if (sent.kind === "held") return void toast?.show({ message: say("held") });
  if (sent.kind === "refused") {
    // NOTHING LEFT TO END: it was ended already, here or by the server's own look, so the sheet of a card that is gone
    // leaves. Any other refusal is said. Both read the queue again: the card the act was tapped on may be out of date.
    const gone = refusalCode(sent.failure) === "acquisition.not_found";
    if (gone) closePanelOf(tappedIn);
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
    const words = gone ? say("gone") : refusalWords(sent.failure, "verbs.acquisition.requestDrop.refused");
    return void toast?.show({ message: words });
  }
  if (sent.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so the reads are marked stale and
    // the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  // THE SHEET IT WAS DROPPED FROM speaks of a card that is gone: it leaves with it.
  closePanelOf(tappedIn);
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
  toast?.show({ message: say(left ? "doneLeft" : "done") });
}

/**
 * Opens the confirmation that names the request; nothing is sent before it is confirmed.
 *
 * @param title The request's medium.
 * @param key The follow key the tapped act carried.
 * @param left Whether its complete download stays in the client.
 * @param once Whether it was asked once: a follow taken since is then left standing.
 */
export function openRequestDropConfirm(title: string, key: string | null, left = false, once = false): void {
  const say = (word: string) => i18next.t(`verbs.acquisition.requestDrop.${word}`, { title });
  dialog?.open({
    heading: say("heading"),
    body: [{
      type: "paragraph",
      runs: [...titledRuns(say("bodyBefore"), title), { text: say(left ? "bodyAfterLeft" : "bodyAfter") }],
    }],
    actions: [
      { text: say("confirm"), tone: "danger", run: () => dropRequest(title, key, left, once) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

registerVerb(REQUEST_DROP, (title, element) =>
  openRequestDropConfirm(title, idOn(element, "followKey"), element?.dataset.leftDownload === "1",
    element?.dataset.oneRequest === "1"));
