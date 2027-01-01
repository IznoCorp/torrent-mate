// « Réaffecter… » — one requester of an acquisition handed to another account
// (§ 17; round 8 Q13 = A: an act of the card's panel and the follow's panel).
//
// THE CHOOSER LISTS ONLY THE ACCOUNTS THAT SEE THE ACQUISITION (M9): those
// whose role holds `acquisition.see.others`, those already among its
// requesters, and Admin — never the whole roster, which would hand a card to an
// account with no way to find it again. Whether an account sees it is the
// model's own answer on that account's role, never a role compared by name.
//
// THE MOVE IS THE SERVER'S: `reassignRequester` answers the requesters after
// it, the lists are read again, and the card's line says the new names.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";

import { FOLLOW_KEY, idOn } from "../../lib/act-ids";
import { isOfMedium } from "../../lib/follow-key";
import { asMediaKind, type MediaKind } from "../../lib/held-identity";
import { currentQueueQuery, currentStagingQuery, heldCardWhere } from "../../lib/queue";
import { sendVerb } from "./verb-outcome";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { icons, toast } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import { CHOICES_STAND, registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { rightsOf } from "../../lib/rights";
import { accountQuery, accountsQuery, heldRights, roleLabel } from "../../lib/account";
import { heldAcquisition } from "./act-rights";
import { requesterName } from "../../lib/co-followers";
import { followsQuery } from "./queries";
import type { Follow } from "./types";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

// What separates the parts of the verb's value: a title may carry a colon, never this.
const PART = "|";

/**
 * The accounts that SEE an acquisition (M9).
 *
 * @param roster Every account.
 * @param requesters Who asked for the acquisition.
 * @returns The accounts it could be handed to.
 */
export function eligibleAccounts(
  roster: Schemas["Roster"],
  requesters: readonly { id: string }[],
): Schemas["AccountSummary"][] {
  return roster.accounts.filter((one) =>
    requesters.some((requester) => requester.id === one.id)
    || rightsOf({ ...one, avatar: "", language: "en", forbiddenWrites: [] }).holds("acquisition.see.others"));
}

/**
 * Whose request moves: a removed account's first — nobody is left to act on it —, else the first to have asked.
 *
 * @param requesters Who asked for the acquisition.
 * @returns The requester, or undefined when nobody asked.
 */
function movedOff<Asker extends { removed?: boolean }>(requesters: readonly Asker[]): Asker | undefined {
  return requesters.find((one) => one.removed) ?? requesters[0];
}

/**
 * The accounts an acquisition could be handed to: those that see it, but for the one that asked.
 *
 * @param roster Every account.
 * @param requesters Who asked for the acquisition.
 * @returns The accounts the chooser lists; none when nobody asked.
 */
function receivers(roster: Schemas["Roster"], requesters: readonly { id: string; removed?: boolean }[]): Schemas["AccountSummary"][] {
  const from = movedOff(requesters);
  return from === undefined ? [] : eligibleAccounts(roster, requesters).filter((one) => one.id !== from.id);
}

/**
 * Whether « Réaffecter… » has someone to hand the acquisition to.
 *
 * The act opened a chooser that said « aucun autre compte ne peut recevoir » on a household of
 * one: an act with nothing behind it. With the roster read and nobody to receive, it is not
 * offered. While the roster is not read the answer is unknown and the act stays: the chooser
 * reads it.
 *
 * @param cache What the query cache holds.
 * @param key The medium's key.
 * @param kind The medium's kind, null where nothing says it.
 * @returns False only when the roster is read and lists no receiver.
 */
export function reassignOffered(cache: PanelCache, key: string, kind: MediaKind | null = null): boolean {
  const roster = cache.held<Schemas["Roster"]>(accountsQuery.queryKey);
  if (roster === undefined) return true;
  return receivers(roster, heldAcquisition(key, kind).requesters ?? []).length > 0;
}

/** An acquisition the chooser moves, as the answer that serves it carries it. */
type Moved = { title: string; requesters?: readonly { id: string; name: string; removed?: boolean }[] };

/** The subject: what is moved, the medium's kind where its card says one, the medium's key. */
const SUBJECT = /^(follow|card):(?:(movie|show):)?([^:]+:[^:]+)$/;

/**
 * The acquisition a chooser's subject names, among the served follows and cards.
 *
 * BY SERVED IDS, NEVER BY A TITLE (served-state P2): `follow:show:tvdb:1` or `card:movie:tmdb:1`, the kind the move
 * is sent with, the medium's kind — a film and a show can share a key — and its key. A reload finds the
 * acquisition again from that alone, and its title is read off what the server serves.
 *
 * @param subject `<kind>:<movie|show>:<provider>:<providerId>`, the medium's kind left out where nothing says it.
 * @param cache What the query cache holds.
 * @returns The kind, the key and the acquisition, or null where no held answer serves it.
 */
function movedOf(subject: string, cache: PanelCache): { kind: "follow" | "card"; key: string; moved: Moved } | null {
  const named = SUBJECT.exec(subject);
  if (named === null) return null;
  const kind = named[1] as "follow" | "card";
  const medium = (named[2] ?? null) as MediaKind | null;
  const key = named[3];
  const follow: Moved | undefined = cache.held<Follow[]>(followsQuery().queryKey)
    ?.find((one) => isOfMedium(one, key, medium));
  const card: Moved | undefined = heldCardWhere(cache.held, (one) => isOfMedium(one, key, medium));
  const [own, other] = kind === "follow" ? [follow, card] : [card, follow];
  // THE ANSWER THAT NAMES WHO ASKED comes first: a card may serve no requester where its follow does.
  const moved = [own, other].find((one) => (one?.requesters ?? []).length > 0) ?? own ?? other;
  return moved === undefined ? null : { kind, key, moved };
}

/**
 * The chooser's descriptor.
 *
 * @param subject `<kind>:<movie|show>:<provider>:<providerId>` — a follow or a card, by its medium's kind and key.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the roster has not landed, and where no held answer serves the acquisition.
 */
function reassignPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const roster = cache.held<Schemas["Roster"]>(accountsQuery.queryKey);
  const named = movedOf(subject, cache);
  // NOTHING FOR AN ACCOUNT THAT MAY MOVE NO REQUEST: an address is typed by anyone, the act is offered to a few.
  if (roster === undefined || named === null || !heldRights().holds("acquisition.reassign")) return null;
  const { kind, key } = named;
  const { title } = named.moved;
  const requesters = named.moved.requesters ?? [];
  const from = movedOff(requesters);
  const translate = i18next.t.bind(i18next);
  const choices = receivers(roster, requesters);
  return {
    address: "reassign:" + subject,
    title: translate("panels.reassign.title", { title }),
    blocs: [
      { type: "note", text: from ? translate("panels.reassign.note", { name: requesterName(from) }) : translate("panels.reassign.empty") },
      choices.length
        ? {
            type: "actions",
            actions: choices.map((one) => ({
              text: one.name,
              mention: roleLabel(one.role),
              // THE MEDIUM'S KEY RIDES BESIDE THE VERB (served-state P1): the move is addressed by it, never by the title.
              target: { "reassign-to": [kind, title, from!.id, one.id].join(PART), [FOLLOW_KEY]: key },
            })),
          }
        : { type: "note", text: translate("panels.reassign.empty") },
    ],
  };
}

/**
 * What the chooser reads: the roster, and the lists its acquisition and the requesters of it are served in.
 *
 * @returns The reads, under the world in force.
 */
const chooserNeeds = () => [accountsQuery, accountQuery, followsQuery(), currentQueueQuery(), currentStagingQuery()];

registerProducer("reassign", {
  followsEvents: false, because: CHOICES_STAND,
  produce: reassignPanel,
  needs: chooserNeeds,
  // HELD WHEN A SERVED FOLLOW OR CARD CARRIES THE KEY; reads still out are waited for by the host.
  holds: (subject, cache) => movedOf(subject, cache) !== null,
});

/**
 * The act that opens the chooser, for a panel to carry.
 *
 * @param kind A follow or a card.
 * @param followKey The acquisition's medium key (K3-G4), which the chooser and the move are addressed by; the
 *   caller offers the act only where it holds one.
 * @param mediumKind The medium's kind, as its follow or its card serves it.
 * @returns The action.
 */
export function reassignAction(kind: "follow" | "card", followKey: string, mediumKind: string | null | undefined) {
  return {
    text: i18next.t("panels.reassign.act"),
    // THE ACT'S ICON, like its neighbours' (the person: the move is to another account).
    icone: icons.user,
    target: { panel: ["reassign", kind, asMediaKind(mediumKind), followKey].filter((part) => part !== null).join(":") },
  };
}

/**
 * Declares « reassign-to » to the tap registry.
 *
 * @param client The cache the lists are read from again once the move is answered.
 */
export function installReassignVerb(client: QueryClient): void {
  registerVerb("reassign-to", (value, element) => {
    const [kind, , from, to] = value.split(PART);
    const tappedIn = currentPanel();
    return (async () => {
      // THE ACQUISITION IS NAMED BY ITS MEDIUM'S KEY (K3-G4), the one the chooser carried; an act that
      // carried none is refused, never found again by the title.
      const acquisition = idOn(element, "followKey");
      if (acquisition === null) return void toast?.show({ message: i18next.t("verbs.reassign.refused") });
      const sent = await sendVerb("POST", "/api/v1/acquisition/requesters/reassign", { kind, acquisition, from, to });
      // HELD: the outbox keeps the move, the request is still where it was, and the lists are not read over it.
      if (sent.kind === "held") return void toast?.show({ message: i18next.t("verbs.acquisition.held") });
      if (sent.kind === "failed") return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
      if (sent.kind === "refused") return void toast?.show({ message: i18next.t("verbs.reassign.refused") });
      const roster = client.getQueryData<Schemas["Roster"]>(accountsQuery.queryKey);
      const name = roster?.accounts.find((one) => one.id === to)?.name ?? to;
      closePanelOf(tappedIn);
      toast?.show({ message: i18next.t("verbs.reassign.done", { name }) });
      await client.refetchQueries({ queryKey: QUEUE_KEY });
      await client.refetchQueries({ queryKey: FOLLOWS_KEY });
    })();
  });
}
