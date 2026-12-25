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
import { dialog, icons, panel, toast } from "../../lib/shell-doors";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { FOLLOW_KEY, idOn } from "../../lib/act-ids";
import { sendVerb } from "./verb-outcome";
import type { MediumCardFoot } from "./card-markup";
import type { Action } from "../../ui/panel/contract";

/** The act's verb: `data-request-drop` on a foot, `request-drop` in a panel's target. */
export const REQUEST_DROP = "request-drop";

/** Where a one-off asked: the contract's own `via` token. */
const ASKED_ONCE = "request";

/** The rungs a grabbed torrent has reached: from « attrapé » on, something was taken. */
const TAKEN_RUNGS: ReadonlySet<string> = new Set(["grabbed", "downloading", "arrived", "identified", "shelved", "verified"]);

/** The states of a rung its acquisition has not reached. */
const UNREACHED: ReadonlySet<string> = new Set(["pending", "skipped"]);

/** The reads a dropped request leaves: the queue its card stood in, and the follows. */
const LEFT = [["/api/v1/acquisition/to-handle"], ["/api/v1/acquisition/followed"]];

/** What the derivation reads of a card. */
type RequestCard = {
  journeyId?: string | null;
  ids?: Record<string, number | string> | null;
  kind?: string | null;
  requester?: { via?: string | null } | null;
  requesters?: readonly { id: string; via?: string | null }[];
  ladder?: readonly { rung: string; state: string }[];
};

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
  // ITS OWN `via` where the server serves it (row 586), else the card's first asker's, which is the same account.
  if ((requesters[0].via ?? card.requester?.via) !== ASKED_ONCE) return null;
  if ((card.ladder ?? []).some((rung) => TAKEN_RUNGS.has(rung.rung) && !UNREACHED.has(rung.state))) return null;
  return followKeyOf(card);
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
    : { label: requestDropLabel(), attributes: { [`data-${REQUEST_DROP}`]: title, [`data-${FOLLOW_KEY}`]: key } };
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
    : { text: requestDropLabel(), icone: icons.trash, ton: "danger", target: { [REQUEST_DROP]: title, [FOLLOW_KEY]: key } };
}

/**
 * Drops the request, then says it — or says it is held, refused, or failed.
 *
 * @param title The request's medium, for the words said of it.
 * @param key The follow key the tapped act carried.
 */
async function dropRequest(title: string, key: string | null): Promise<void> {
  const say = (word: string) => i18next.t(`verbs.acquisition.requestDrop.${word}`, { title });
  // AN ACT THAT CARRIED NO KEY IS REFUSED AND SAID, never found again by its title.
  if (key === null) return void toast?.show({ message: say("refused") });
  const sent = await sendVerb("DELETE", `/api/v1/acquisition/followed/${followSegment(key)}`);
  // HELD: the outbox keeps the leave, the request goes on until it is sent, and nothing is read again.
  if (sent.kind === "held") return void toast?.show({ message: say("held") });
  if (sent.kind === "refused") {
    return void toast?.show({ message: refusalWords(sent.failure, "verbs.acquisition.requestDrop.refused") });
  }
  if (sent.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so the reads are marked stale and
    // the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  // THE SHEET IT WAS DROPPED FROM speaks of a card that is gone: it leaves with it.
  panel?.close();
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
  toast?.show({ message: say("done") });
}

/**
 * Opens the confirmation that names the request; nothing is sent before it is confirmed.
 *
 * @param title The request's medium.
 * @param key The follow key the tapped act carried.
 */
export function openRequestDropConfirm(title: string, key: string | null): void {
  const say = (word: string) => i18next.t(`verbs.acquisition.requestDrop.${word}`, { title });
  dialog?.open({
    heading: say("heading"),
    body: [{
      type: "paragraph",
      runs: [{ text: say("bodyBefore") }, { text: title, strong: true }, { text: say("bodyAfter") }],
    }],
    actions: [
      { text: say("confirm"), tone: "danger", run: () => void dropRequest(title, key) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

registerVerb(REQUEST_DROP, (title, element) => openRequestDropConfirm(title, idOn(element, "followKey")));
