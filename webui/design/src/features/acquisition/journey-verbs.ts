// The tunnel's own verbs — « Remettre en file » and « Re-scraper » (B-302).
//
// §20: a blocked tunnel « reprend là où il s'est arrêté, par l'opérateur ». The
// journey sheet IS the tunnel as the operator sees it, and until this file it
// offered one action — « Voir la fiche » — while both operations went uncalled.
//
// A FILE OF ITS OWN beside the producer, never a growth of `panel-journey.ts`:
// a verb is behaviour and a producer is a function from the cache to a
// descriptor. What the producer gains is two entries in its `actions` block.
//
// ⚠ « RE-SCRAPER » IS NOT THE MEDIA SHEET'S METADATA RE-SCRAPE. The resources
// carry « Re-scraper les métadonnées » already, and that is another subject: it
// asks the providers again about a WORK. This one re-runs the tunnel's own
// scrape for one tracked staging item, which is why its sentence names the
// passage and not the metadata.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { dialog, panel, toast } from "../../lib/shell-doors";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { journeyAddress, servedCardOfJourney } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import { stoppedAt } from "./todo-order";
import { watchPlexCheck } from "./plex-check-watch";
import { watchRelaunch } from "./relaunch-watch";
import { ladderIdOf } from "../../lib/arrival-slots";
import { failureWords, refusalCode } from "../../lib/refusal";
import { FIRST_FILM_YEAR, filmYearOf, lastFilmYear } from "../../lib/film-year";
import { typedFilmYear } from "./panel-film-year";
import { asksAudio, listOf } from "../../lib/reasons";

/** What both journey operations answer, as the contract declares it. */
type JourneyAnswer = {
  queued: boolean;
  runUid: string | null;
};

/** Which sentence a verb says, keyed by what it is. */
type Verb = "requeue" | "rescrape" | "year" | "keep" | "replace";

/** The verbs that answer the question a journey stops on, all sent to its one address. */
const AUDIO_ANSWERS: readonly Verb[] = ["keep", "replace"];

/**
 * Asks the backend to resume one tunnel, one way or the other.
 *
 * WHAT IT SAYS COMES FROM WHAT CAME BACK. An ask that arrives while the machine
 * is working is QUEUED — « en file — pipeline en cours », DOIT-4's own words —
 * and never « occupé »; the backend answers 409 for that case and
 * NE-DOIT-PAS-3 forbids the interface showing it, which is why the contract
 * declares a queued 202 and the difference is a demand rather than a shape to
 * reconcile.
 *
 * THE STAGES ARE RE-READ AFTERWARDS, because that is where the operator sees
 * the tunnel resume: the producer takes its stages from the query cache, so an
 * answer nobody invalidates leaves the sheet showing the passage that was
 * blocked. §20's « reprend là où il s'est arrêté » is a thing one WATCHES, not
 * a thing one is told.
 *
 * Args:
 *     verb: Which of the two was asked for.
 *     subject: The acquisition, as this interface names it — for the words of
 *         what is said, never to find the tunnel.
 *     journeyId: The journey's key the tapped act carried — its card's own
 *         (K4b-G1), read off the card, never composed and never found by the
 *         subject's title.
 *     body: What the verb sends besides, for the ones that send something.
 *     tappedIn: The panel to close once the ask is taken, for a verb that leaves nothing to offer there.
 */
async function resumeJourney(
  client: QueryClient,
  verb: Verb,
  subject: string,
  journeyId: string | null,
  body?: { year: number } | { answer: "keep" | "replace" },
  tappedIn: number | null = null,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.journey.${key}`);
  try {
    // AN ACT THAT CARRIED NO JOURNEY has none to resume: said as a refusal, never sent to a guess.
    if (journeyId === null) throw new Error("no journey answers to that act");
    const address = journeyAddress(journeyId, AUDIO_ANSWERS.includes(verb) ? "audio" : verb);
    // WHEN THE CARD WAS BLOCKED BEFORE THE ASK, so a step that blocks again is told apart from the one it was;
    // a card that carried no date is told apart by the ask's own time.
    const before = await servedCardOfJourney(journeyId);
    const asked = Math.floor(Date.now() / 1000);
    const after = before === undefined || before.closure != null ? asked : (stoppedAt(before) ?? asked);
    const answered = await send<JourneyAnswer>("POST", address, body);
    if (answered === HELD) {
      toast?.show({ message: say(verb + "Held") });
      return;
    }
    const outcome = answered as JourneyAnswer | undefined;
    const plexCheck = verb === "requeue" && before?.plexMatch !== undefined;
    const said = plexCheck ? i18next.t("verbs.journey.plexCheckBegun", { title: before.title }) : say(verb + "Asked");
    toast?.show({ message: outcome?.queued ? say(verb + "Queued") : said });
    // A STEP THAT BLOCKS AGAIN IS SAID (row 529), and so is a journey that goes through: the ask answers 202 and the
    // card goes back to what it was.
    if (plexCheck) {
      watchPlexCheck(client, journeyId, after, before.title);
      // THE CARD LEAVES « À TRAITER » WITH THE ANSWER, its acts with it, whatever the stream brings and when.
      await client.refetchQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
    } else if (verb === "replace") {
      // ITS FILES ARE SET ASIDE AND NOTHING OF IT IS FILED: no end of the journey is watched for, its card leaves.
      await client.refetchQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
      // THE SHEET IT WAS TAPPED IN GOES WITH IT: its choices are answered, and none is left to offer.
      return closePanelOf(tappedIn);
    } else watchRelaunch(client, journeyId, after, before?.title ?? subject, before);
    // THE SHEET IS RE-READ, so the stages the operator is looking at move —
    // and it is a REFETCH rather than an invalidation, which is not a
    // preference. A panel producer is a function from the cache to a
    // descriptor, not a component: NOTHING SUBSCRIBES to this key while the
    // panel is open. `invalidateQueries` refetches what is being observed and
    // merely marks the rest stale, so the cache kept the stages the operator
    // was already looking at and the sheet never moved. Measured: the rule read
    // the same five stages before and after a call that had demonstrably
    // happened.
    // BY THE ID ITS SHEET IS ADDRESSED AND CACHED BY (`ladder:<id>`, DESIGN § 3.2): its card's acquisition's,
    // else the journey's own — never the journey's alone, which caches no sheet of a card an acquisition carries.
    const ladderId = before === undefined ? journeyId : (ladderIdOf(before) ?? journeyId);
    await client.refetchQueries({
      queryKey: ["/api/v1/acquisition/journeys", ladderId],
    });
    // AND THE SHEET IS PUT BACK FROM WHAT THE REFETCH BROUGHT. The refetch
    // above moves the CACHE, and the paragraph above says why nothing
    // subscribes to it: the sheet the operator is looking at was produced once,
    // at open, and stays exactly as it was. Measured before this line existed —
    // the strip was byte-identical after a full settle, and closing and
    // reopening the same journey showed the stage that had moved. Re-reading
    // without redrawing tells everyone except the person who acted.
    panel?.redraw();
  } catch (failure) {
    // SAID AS A REFUSAL. Swallowing it would leave the operator watching a
    // tunnel that never resumed, with no reason given. A YEAR REFUSED SAYS WHY, in the server's own cause.
    // SO DOES A CHOICE.
    const why = (verb === "year" || AUDIO_ANSWERS.includes(verb)) && refusalCode(failure) !== undefined ? failureWords(failure) : undefined;
    toast?.show({ message: why ?? say(verb + "Refused") });
  }
}

/**
 * Sends the year typed for a film no source dates, once it is one a film can have.
 *
 * @param client The cache the surfaces read.
 * @param subject The film, for the words of what is said.
 * @param journeyId The journey's key the tapped act carried.
 */
async function sendYear(client: QueryClient, subject: string, journeyId: string | null): Promise<void> {
  const year = filmYearOf(journeyId === null ? "" : typedFilmYear(journeyId));
  if (year === null) {
    // SAID BEFORE ANYTHING LEAVES: what was typed stays in the field, to be corrected.
    toast?.show({ message: i18next.t("verbs.journey.yearInvalid", { first: FIRST_FILM_YEAR, last: lastFilmYear() }) });
    return;
  }
  await resumeJourney(client, "year", subject, journeyId, { year });
}

/**
 * Asks before a release is set aside for another: which files go, where, and when the search runs.
 *
 * NOTHING LEAVES BEFORE IT IS CONFIRMED, and nothing is searched by the tap itself: the request goes back to wait on a
 * search, without this release.
 *
 * @param client The cache the surfaces read.
 * @param subject The medium, for the words of what is said.
 * @param journeyId The journey's key the tapped act carried.
 */
async function confirmReplace(client: QueryClient, subject: string, journeyId: string | null): Promise<void> {
  const tappedIn = currentPanel();
  const reason = journeyId === null ? undefined : (await servedCardOfJourney(journeyId))?.failedReason;
  // ANSWERED ELSEWHERE SINCE THE PANEL OPENED: there is nothing left to choose, and the refusal's own words say it.
  if (!asksAudio(reason)) return void toast?.show({ message: i18next.t("refusals.journey.audio_not_awaited") });
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`verbs.journey.${key}`, facts);
  const episodes = listOf(reason?.params.episodes).join(", ");
  const line = (text: string) => ({ type: "paragraph" as const, runs: [{ text }] });
  dialog?.open({
    heading: say("replaceHeading", { title: subject }),
    body: [
      line(episodes === "" ? say("replaceFiles") : say("replaceEpisodes", { episodes })),
      line(say("replaceNext", { release: String(reason?.params.release ?? subject) })),
    ],
    actions: [
      { text: say("replaceConfirm"), tone: "primary",
        run: () => resumeJourney(client, "replace", subject, journeyId, { answer: "replace" }, tappedIn) },
      { text: say("replaceCancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares the two verbs to the tap registry.
 *
 * THE CLIENT IS HANDED IN, exactly as `installFollowActions` takes it: these
 * verbs are called from a tap and not from a component, so there is no hook to
 * read it from, and a module-level singleton would be a second way to reach the
 * cache in an application that already has one.
 *
 * @param client The cache the surfaces read.
 */
export function installJourneyVerbs(client: QueryClient): void {
  // EACH HANDS ITS PROMISE BACK: the control tapped is held until the server answered (`runVerb`).
  registerVerb("journey-requeue", (subject, element) => resumeJourney(client, "requeue", subject, idOn(element, "journeyId")));
  registerVerb("journey-year", (subject, element) => sendYear(client, subject, idOn(element, "journeyId")));
  registerVerb("audio-keep", (subject, element) => resumeJourney(client, "keep", subject, idOn(element, "journeyId"), { answer: "keep" }));
  registerVerb("audio-replace", (subject, element) => confirmReplace(client, subject, idOn(element, "journeyId")));
  registerVerb("journey-rescrape", (subject, element) => resumeJourney(client, "rescrape", subject, idOn(element, "journeyId")));
}
