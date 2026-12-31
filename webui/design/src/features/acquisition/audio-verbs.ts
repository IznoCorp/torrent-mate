// The answers to « the audio asked is not in the file » or « the video is broken » — « Garder tel quel », « Chercher une
// autre version » and, for a pack, « Ranger les autres épisodes ». Of a film far too short, the second alone.
//
// A FILE OF ITS OWN beside the tunnel's other verbs (`journey-verbs.ts`): an answer is no relaunch. Kept, or its other
// episodes filed, the journey goes
// on and its end is watched as a relaunch's is; set aside, its card leaves, and the search it asks is what is watched for.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { dialog, panel, toast } from "../../lib/shell-doors";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { journeyAddress, servedCardOfJourney } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import { ladderIdOf } from "../../lib/arrival-slots";
import { failureWords, refusalCode } from "../../lib/refusal";
import { asksAnother, asksAudio, listOf, otherEpisodes } from "../../lib/reasons";
import { stoppedAt } from "./todo-order";
import { stopOf, watchRelaunch } from "./relaunch-watch";
import { followReplacement } from "./replace-watch";
import { keepAsked } from "../../lib/asked-outcomes";
import { JOURNEYS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** What a person answers. */
type Answer = "keep" | "replace" | "leave";

/**
 * Sends an answer, and says what became of it.
 *
 * @param client The cache the surfaces read.
 * @param answer What is answered.
 * @param subject The medium, for the words of what is said.
 * @param journeyId The journey's key the tapped act carried.
 * @param tappedIn The panel the act was tapped in.
 */
async function sendAnswer(
  client: QueryClient, answer: Answer, subject: string, journeyId: string | null, tappedIn: number | null,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.audio.${key}`);
  try {
    // AN ACT THAT CARRIED NO JOURNEY has none to answer: said as a refusal, never sent to a guess.
    if (journeyId === null) throw new Error("no journey answers to that act");
    const before = await servedCardOfJourney(journeyId);
    const asked = Math.floor(Date.now() / 1000);
    const answered = await send<{ queued: boolean }>("POST", journeyAddress(journeyId, "audio"), { answer });
    if (answered === HELD) return void toast?.show({ message: say(answer + "Held") });
    const queued = (answered as { queued: boolean } | undefined)?.queued === true;
    toast?.show({ message: queued ? say(answer + "Queued") : say(answer + "Asked") });
    if (answer !== "replace") {
      watchRelaunch(client, journeyId, before === undefined ? asked : (stoppedAt(before) ?? asked), before?.title ?? subject, before);
      const ladderId = before === undefined ? journeyId : (ladderIdOf(before) ?? journeyId);
      await client.refetchQueries({ queryKey: [...JOURNEYS_KEY, ladderId] });
      panel?.redraw();
      return;
    }
    // ITS FILES ARE SET ASIDE, THEN ANOTHER IS SEARCHED: what is watched for is that search. Its card leaves, and the
    // sheet the answer was given in goes with it, its choices answered.
    const after = before === undefined ? asked : (stoppedAt(before) ?? asked);
    const owed = { kind: "replace" as const, after, title: before?.title ?? subject, was: stopOf(before) };
    keepAsked(journeyId, owed);
    followReplacement(client, journeyId, owed, false);
    await client.refetchQueries({ queryKey: QUEUE_KEY });
    closePanelOf(tappedIn);
  } catch (failure) {
    // SAID AS A REFUSAL, in the server's own cause where it gives one.
    const why = refusalCode(failure) === undefined ? undefined : failureWords(failure);
    toast?.show({ message: why ?? say(answer + "Refused") });
  }
}

/**
 * Asks before a release is set aside for another: which files go, where, and what is searched.
 *
 * NOTHING LEAVES AND NOTHING IS SEARCHED BEFORE IT IS CONFIRMED.
 *
 * @param client The cache the surfaces read.
 * @param subject The medium, for the words of what is said.
 * @param journeyId The journey's key the tapped act carried.
 */
async function confirmReplace(client: QueryClient, subject: string, journeyId: string | null): Promise<void> {
  const tappedIn = currentPanel();
  const reason = journeyId === null ? undefined : (await servedCardOfJourney(journeyId))?.failedReason;
  // ANSWERED ELSEWHERE SINCE THE PANEL OPENED: there is nothing left to choose, and the refusal's own words say it.
  if (!asksAudio(reason) && !asksAnother(reason)) return void toast?.show({ message: i18next.t("refusals.journey.audio_not_awaited") });
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`verbs.audio.${key}`, facts);
  const episodes = listOf(reason?.params.episodes).join(", ");
  const line = (text: string) => ({ type: "paragraph" as const, runs: [{ text }] });
  dialog?.open({
    heading: say("replaceHeading", { title: subject }),
    body: [
      line(episodes === "" ? say("replaceFiles") : say("replaceEpisodes", { episodes })),
      ...(otherEpisodes(reason) ? [line(say("replaceOthers"))] : []),
      line(say("replaceNext", { release: String(reason?.params.release ?? subject) })),
    ],
    actions: [
      { text: say("replaceConfirm"), tone: "primary", run: () => sendAnswer(client, "replace", subject, journeyId, tappedIn) },
      { text: say("replaceCancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares the answers to the tap registry.
 *
 * @param client The cache the surfaces read.
 */
export function installAudioVerbs(client: QueryClient): void {
  // EACH HANDS ITS PROMISE BACK: the control tapped is held until the server answered (`runVerb`).
  registerVerb("audio-keep", (subject, element) => sendAnswer(client, "keep", subject, idOn(element, "journeyId"), null));
  registerVerb("audio-leave", (subject, element) => sendAnswer(client, "leave", subject, idOn(element, "journeyId"), null));
  registerVerb("audio-replace", (subject, element) => confirmReplace(client, subject, idOn(element, "journeyId")));
}
