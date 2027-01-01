// Each requester's own quality and pause on an acquisition (§ 17; round 10 Q6).
//
// PER ACQUISITION, PER REQUESTER, AND ROLE-GATED: an account sets its own
// quality floor under `acquisition.quality.own` and its own pause under
// `acquisition.pause.own`, on an acquisition it asked for. What is IN FORCE is
// the server's answer: the highest floor among the requesters whose role holds
// the right, and « paused » only once every such requester asked for it.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";

import { sendVerb } from "./verb-outcome";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { FOLLOW_KEY, carriedId, idOn } from "../../lib/act-ids";
import { icons, panel, toast } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import type { Schemas } from "../../lib/contract-schemas";
import type { Rights } from "../../lib/rights";
import { followTurned } from "./follow-pause";
import { goesOnWords, ownPauseWords, othersOf, type Named, type Shared } from "../../lib/co-followers";
import { settleSwipeRow } from "./settle-swipe-row";
import { followsQuery, NOT_FOUND } from "./queries";

// What separates a title from the value a verb carries: a title may carry a colon, never this.
const PART = "|";

/**
 * What an account's own pause comes to: the searches go on for whoever still follows, or stop with the last one.
 *
 * @param follow The follow.
 * @returns The sentence.
 */
export function pauseComesTo(follow: Shared): string {
  const going = follow.keptGoingBy ?? [];
  return going.length > 0 ? goesOnWords(going, follow.kind) : i18next.t("panels.follow.lastToPause");
}

/**
 * The pause act a follow's panel carries, and the note that says where the pause stands.
 *
 * @param follow The follow, with its settings.
 * @param rights What the account may do.
 * @returns The act (its verb gated by `act-rights`), and the note, or null when nothing is paused.
 */
export function pauseOffer(
  follow: Pick<Schemas["Follow"], "title" | "ownPaused" | "paused"> & { ids?: Record<string, string | number> | null; kind?: string }
    & { requesters?: readonly Named[]; keptGoingBy?: readonly Named[] },
  rights: Rights,
) {
  // A PAUSE OF ONE'S OWN EXISTS ONLY UNDER THE RIGHT: a setting left from a role
  // that held it, or seeded for one that never did, counts for nothing (round
  // 10 Q6) and is never said as « notée ».
  const own = follow.ownPaused === true && rights.holds("acquisition.pause.own");
  return {
    act: {
      text: i18next.t(own ? "panels.follow.resumeOwn" : "panels.follow.pauseOwn"),
      // THE ICON FLIPS WITH THE ACT, like its label: « pause » to pause, « play » to resume.
      icone: own ? icons.play : icons.pause,
      // WHAT FOLLOWS IS SAID BEFORE THE TAP, wherever somebody else follows it (operator, 2026-12-30).
      ...(own || othersOf(follow, rights).length === 0 ? {} : { detail: pauseComesTo(follow) }),
      // THE FOLLOW'S KEY RIDES BESIDE THE VERB (served-state P1); the caller offers the act only where it holds one.
      target: { "pause-own": [follow.title, String(!own)].join(PART), [FOLLOW_KEY]: carriedId(followKeyOf(follow)) },
    },
    note: follow.paused
      ? i18next.t("panels.follow.pausedForAll")
      : ownPauseWords(follow, rights),
  };
}

/**
 * Declares « pause-own » to the tap registry.
 *
 * @param client The cache the follows are read from again once the pause is answered.
 */
export function installAcquisitionSettingVerbs(client: QueryClient): void {
  registerVerb("pause-own", (value, element) => {
    settleSwipeRow(element);
    const paused = value.slice(value.lastIndexOf(PART) + 1) === "true";
    return (async () => {
      // THE FOLLOW IS ADDRESSED BY ITS MEDIUM'S KEY (K3-G1), the one its act carried; an act that
      // carried none is refused, never found again by the title.
      const key = idOn(element, "followKey");
      if (key === null) return void toast?.show({ message: i18next.t("verbs.acquisitionSettings.refused") });
      const sent = await sendVerb<Schemas["Follow"]>("PUT", `/api/v1/acquisition/followed/${followSegment(key)}/pause`, { paused });
      // HELD: the outbox keeps the pause, the follow is not paused yet, and the list is not read over it.
      if (sent.kind === "held") return void toast?.show({ message: i18next.t("verbs.acquisition.held") });
      if (sent.kind === "failed") return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
      // THE FOLLOW IS GONE, removed from elsewhere: what offered this act goes with it, and the sentence says why.
      if (sent.kind === "refused" && sent.failure.status === NOT_FOUND) {
        await client.refetchQueries({ queryKey: followsQuery().queryKey });
        panel?.redraw();
        const title = value.slice(0, value.lastIndexOf(PART));
        return void toast?.show({ message: i18next.t("verbs.follows.gone", { title }) });
      }
      if (sent.kind === "refused") return void toast?.show({ message: i18next.t("verbs.acquisitionSettings.refused") });
      // SAID AT THE TAP, FROM THE ACT'S OWN ANSWER: the follow it returns is drawn at once, and the whole list is read
      // again behind it, never waited for (« nothing within 3 s » on a member's page).
      const answered = sent.answer;
      const held = client.getQueryData<Schemas["Follow"][]>(followsQuery().queryKey);
      if (answered !== undefined && held !== undefined) {
        client.setQueryData(followsQuery().queryKey,
          held.map((one) => (followKeyOf(one) === key ? { ...one, ...answered } : one)));
      }
      void client.invalidateQueries({ queryKey: followsQuery().queryKey });
      panel?.redraw();
      // WHAT IT CAME TO, as the server answered: the searches stop with the last one to pause, and go on otherwise.
      const noted = i18next.t(paused ? "verbs.acquisitionSettings.paused" : "verbs.acquisitionSettings.resumed");
      const now = sent.answer;
      const then = !paused || now === undefined ? null : now.paused === true ? i18next.t("verbs.acquisitionSettings.stopped")
        : (now.keptGoingBy ?? []).length > 0 ? pauseComesTo(now) : null;
      toast?.show({ message: [noted, then].filter(Boolean).join(" ") });
    })();
  }, (_value, element) => followTurned(idOn(element, "followKey")));
}
