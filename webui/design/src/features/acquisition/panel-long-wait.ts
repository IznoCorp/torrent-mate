// The panel of a show « À traiter » proposes to leave, and « Garder ».
//
// « NE PLUS SUIVRE » IS THE FOLLOW'S OWN REMOVAL (`follow-verbs.ts`), its « Annuler » with it: this panel adds no second
// way of leaving a show. « GARDER » is for good for the account, until a new episode airs: the card leaves at once, and a
// refusal puts it back and says so.
import i18next from "i18next";
import { accountQuery, heldRights } from "../../lib/account";
import { FOLLOW_KEY, idOn } from "../../lib/act-ids";
import { longWaitCards, type LongWait } from "../../lib/arrival-slots";
import { followSegment } from "../../lib/follow-key";
import { identityTarget } from "../../lib/held-identity";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { QUEUE_KEY } from "../../lib/query-keys";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { icons, panel, toast } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { offeredActs } from "./act-rights";
import { LONG_WAIT_PANEL, idsOfWait, longWaitLine, longWaitSaid } from "./long-wait";
import { takeWaitOut } from "./long-wait-cache";
import { followsQuery } from "./queries";

/**
 * The show of a key, as the queue held serves it.
 *
 * @param key The follow's key.
 * @param cache What the query cache holds.
 * @returns It, or undefined once answered, or before the queue lands.
 */
function waitOf(key: string, cache: PanelCache): LongWait | undefined {
  const queue = cache.held<AcquisitionQueue>(currentQueueQuery().queryKey);
  return queue === undefined ? undefined : longWaitCards(queue).find((one) => one.key === key);
}

/**
 * What the panel offers: to keep the show or to leave it, then its sheet.
 *
 * @param wait The show.
 * @returns The acts the account is offered.
 */
function actsOf(wait: LongWait): (Action | null)[] {
  const carried = { [FOLLOW_KEY]: wait.key };
  const rights = heldRights();
  return offeredActs<Action>([
    {
      text: i18next.t("screens.acquisition.longWait.keep"), icone: icons.check, ton: "primary",
      target: { "follow-keep": wait.title, ...carried },
    },
    {
      text: i18next.t("panels.follow.leave"), icone: icons.trash, ton: "danger",
      target: { remove: wait.title, ...carried },
    },
    {
      text: i18next.t("panels.follow.seeSheet"), icone: icons.eye,
      target: { mediasheet: wait.title, ...identityTarget(idsOfWait(wait), "show") },
    },
  ], { requesters: [{ id: rights.id }] }, rights);
}

registerProducer(LONG_WAIT_PANEL, {
  followsEvents: true,
  produce: (key, cache): PanelDescriptor | null => {
    const wait = waitOf(key, cache);
    if (wait === undefined) return null;
    return {
      address: `${LONG_WAIT_PANEL}:${key}`, title: wait.title, meta: longWaitLine(wait),
      poster: { t: wait.title, k: "show", source: wait.poster },
      blocs: [
        { type: "note", text: `${longWaitSaid(wait)} ${i18next.t("screens.acquisition.longWait.choice")}` },
        { type: "actions", actions: actsOf(wait) },
      ],
    };
  },
  // THE FOLLOWS TOO: « Ne plus suivre » is found among them, and its « Annuler » puts the whole follow back.
  needs: () => [accountQuery, currentQueueQuery(), followsQuery()],
  holds: (key, cache) => waitOf(key, cache) !== undefined,
});

/**
 * Keeps a show: it is not proposed to this account again until a new episode airs.
 *
 * @param title The show, for the words said of it.
 * @param key The follow's key, as the act carried it.
 */
async function keep(title: string, key: string | null): Promise<void> {
  panel?.close();
  if (key === null) return void toast?.show({ message: i18next.t("screens.acquisition.longWait.refused", { title }) });
  const before = takeWaitOut(sharedQueryClient, key);
  try {
    if (await send("POST", `/api/v1/acquisition/followed/${followSegment(key)}/keep`) === HELD) return sayWriteHeld();
    toast?.show({ message: i18next.t("screens.acquisition.longWait.kept", { title }) });
  } catch {
    for (const [address, queue] of before) sharedQueryClient?.setQueryData(address, queue);
    toast?.show({ message: i18next.t("screens.acquisition.longWait.refused", { title }) });
  }
  await sharedQueryClient?.invalidateQueries({ queryKey: QUEUE_KEY });
}

registerVerb("follow-keep", (title, element) => keep(title, idOn(element, "followKey")));
