// What the interface says about its own connection.
//
// §8 OF THE CONSTITUTION IS THIS FILE. « Un "rien ne se passe" sans raison
// visible est un mensonge par omission. » The worst defect this lot can ship is
// not a lost event — it is a screen that looks current and is not, and that is
// exactly what the header used to do: it carried « Connecté » as a literal,
// beside a green dot, with no connection anywhere in the prototype.
//
// IT KNOWS NO DOMAIN (invariants 7 and 10). It reads a condition and draws it.
// It could not name a media item, a pipeline run or a query key.
//
// TWO PARTS, BECAUSE THEY ANSWER TWO QUESTIONS. The dot in the header answers
// « is this screen live? » at a glance, and it is the element the maquette
// already had — the operator has validated it, so it is made TRUTHFUL rather
// than replaced. The notice over the page's foot answers « then what should I
// do? », and it appears only when there is something to say: a bar that was
// always there would be chrome, and chrome is what a reader learns to stop
// seeing.
import type { ReactElement } from "react";
import { useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import i18next from "i18next";
import { useTranslation } from "react-i18next";

import { sayInTurn } from "../lib/asked-outcomes";
import { leaveEndedSession } from "../lib/query-client";
import {
  readCondition,
  subscribeToCondition,
  type RelayCondition,
} from "../lib/relay-condition";
import { timeOfDay } from "../lib/clock";
import { reconnectNow } from "../lib/relay";
import { failureWords } from "../lib/refusal";
import { restartUnderWay, subscribeToRestart } from "../lib/restart-under-way";
import { toast } from "../lib/shell-doors";
import { connectionDot, connectionMark, connectionNotice, connectionNoticeAction, connectionNoticeOverScreen } from "../ui/variants";
import {
  clearRefusedDepartures,
  departAll,
  departing,
  departureStoppedBy,
  outboxDepth,
  refusedDepartures,
  subscribeToOutbox,
  unsentDepartures,
  type UnsentDeparture,
} from "./outbox";
import { publishNoticeHeight } from "./bar-height";

/** Where the header keeps its indicator. `display: contents`, so it adds no box. */
const HEADER_ANCHOR = "connection";

/**
 * Reads the connection, and re-renders when it changes.
 *
 * `useSyncExternalStore` and NOT a `useEffect` (invariant 5): the relay is
 * installed at boot and outlives every component, so a subscription that came
 * and went with a mount would be a second lifetime nobody asked for.
 *
 * @returns What the connection is doing.
 */
function useConnection() {
  return useSyncExternalStore(subscribeToCondition, readCondition);
}

/**
 * The header's indicator: one dot, and the word for what it means.
 *
 * @returns The dot, portalled into the header the shell already draws.
 */
export function ConnectionMark(): ReactElement | null {
  const { t } = useTranslation();
  const connection = useConnection();
  // A SIGN-OUT ASKED FOR IS NO EXPIRY: the dot rests until the sign-in page covers it.
  const condition = connection.signedOut ? "connecting" : connection.condition;
  const waiting = useWaiting();
  const anchor = document.getElementById(HEADER_ANCHOR);
  if (anchor === null) return null;
  return createPortal(
    <span
      className={connectionMark()}
      title={t(`connection.${condition}.title`)}
      data-part="shell/connection-mark"
      data-connection={condition}
      {...(waiting === 0 ? {} : { "data-pending": String(waiting) })}
    >
      <span className={connectionDot({ condition })} />
      {/* ON A PHONE THE DOT IS A COLOUR ALONE: its word leaves the drawing, never what a screen reader reads. */}
      <span className="ps-dot__label max-sm:sr-only">
        {t(`connection.${condition}.short`)}
      </span>
    </span>,
    anchor,
  );
}

/**
 * Reads how many mutations are waiting to depart.
 *
 * WHY THIS FILE IS WHERE IT IS DRAWN. A mutation issued with the network gone
 * RESOLVES — rejecting would roll it back, and it has not failed — so the
 * operator sees their action land and has no way of knowing it has not left.
 * That is §8 exactly: « un "rien ne se passe" sans raison visible est un
 * mensonge par omission », read from the other end. What is waiting is said
 * here because this is already the one surface that answers « is this screen
 * telling me the truth about the server? ».
 *
 * @returns The number waiting.
 */
function useWaiting(): number {
  return useSyncExternalStore(subscribeToOutbox, outboxDepth);
}

/**
 * Reads how many queued mutations the server refused when they finally left.
 *
 * WHY THIS IS DRAWN AND NOT MERELY RECORDED. A mutation held offline resolved,
 * so the operator watched their action land; if the server then refuses it on
 * the replay, the queue empties and the notice disappears EXACTLY as it does on
 * success. The action is gone and nothing ever said so — which is the same
 * defect as the queue jamming, with the visibility removed instead of the
 * progress. §8: « un "rien ne se passe" sans raison visible est un mensonge par
 * omission. »
 *
 * @returns How many were refused.
 */
function useRefused(): number {
  return useSyncExternalStore(subscribeToOutbox, () => refusedDepartures().length);
}

/**
 * Reads the held writes that were dropped instead of sent.
 *
 * A destroying write found in the outbox at boot is not sent (`lib/write-holding.ts`); that it was
 * not is said here, once, until the reader has understood. The array is the outbox's own, replaced
 * by nothing and mutated in place, so its LENGTH is the snapshot `useSyncExternalStore` compares.
 *
 * @returns How many were dropped.
 */
function useUnsentCount(): number {
  return useSyncExternalStore(subscribeToOutbox, () => unsentDepartures().length);
}

/**
 * Names the gestures that were not sent, in the reader's words.
 *
 * @param dropped What was dropped.
 * @param say The translation.
 * @returns The gestures' names, each once, joined; an address the table does not know is named by itself.
 */
function gesturesNamed(dropped: readonly UnsentDeparture[], say: (key: string) => string): string {
  return [...new Set(dropped.map((one) => (one.gesture === undefined ? one.address : say(one.gesture))))].join(", ");
}

// WHAT THE LAST FAILED TRY SAID, so the next one replaces its own sentence and nobody else's.
let failedTry: { message: string } | null = null;

/**
 * Sends what waits, from « Envoyer maintenant », and says what came of it.
 *
 * THE TAP IS TAKEN BY THE RUN ITSELF: while one is under way the button is busy (`departing`), whichever asked for
 * it. What the notice cannot say when it is over is said here — that the ask got through and the notice is gone, or
 * that the action still waits, and whether the server answered an error or nobody answered (played on dev,
 * 2026-12-26: seven seconds with the link, the notice and the page all unchanged).
 */
export async function sendNow(): Promise<void> {
  await departAll(true);
  if (outboxDepth() > 0) {
    const said = failureWords(departureStoppedBy());
    failedTry = {
      message: said === undefined ? i18next.t("connection.stillWaiting") : i18next.t("connection.sendFailed", { reason: said }),
    };
    toast?.show(failedTry);
    return;
  }
  // WHAT WAS SENT MAY SAY ITSELF (a save names its file), and a refusal is the notice's: neither is written over.
  // This verb's own « still waiting » is: it lives five seconds, and stood over an action that had just left.
  const up = toast?.read?.();
  const ownFailure = failedTry !== null && up?.message === failedTry;
  failedTry = null;
  if (up?.shown === true && !ownFailure) return;
  if (refusedDepartures().length === 0) toast?.show({ message: i18next.t("connection.sentNow") });
  else if (ownFailure) toast?.hide();
}

/**
 * Says that what waited has left by itself, where nobody said what it came to.
 *
 * THE NOTICE THAT SAID IT WAITED LEAVES WITH IT, and an act that had been said kept was then never said gone.
 */
export function sayLeftByItself(): void {
  sayInTurn(() => i18next.t("connection.sentNow"));
}

/**
 * What the notice's one button is, decided ONCE.
 *
 * THE NAME, THE WORDS AND THE ACTION CAME FROM THREE SEPARATE LADDERS, and two
 * of them tested their conditions in a different order. On a lost connection
 * with a refusal recorded and nothing waiting, the button said « Réessayer
 * maintenant » and CLEARED the refusal instead of reconnecting: pressing the
 * reconnect button did not reconnect, and silently discarded the record the
 * repair exists to show. That is the same « lie by suggestion » the previous
 * repair was written for, reintroduced by writing the decision three times.
 *
 * @param condition What the connection is doing.
 * @param owed Whether the condition itself owes the reader an explanation.
 * @param waiting How many mutations are queued.
 * @param refused How many were refused when they finally left.
 * @returns The button's name, its words, and what it does — one decision.
 */
export function whatToOffer(
  condition: RelayCondition,
  owed: boolean,
  waiting: number,
  refused: number,
): { name: string; words: string; act: () => void } {
  if (condition === "refused") {
    return {
      name: "signin",
      words: "connection.refused.action",
      // THE GATE ITSELF, NOT ITS ADDRESS: the gate is a layer no route draws, so going to `/login` left the page
      // as it was under another address, and the button read as dead (played on dev, 2026-12-26).
      act: () => void leaveEndedSession(),
    };
  }
  // THE CONNECTION FIRST — and NOT because a queued mutation cannot depart over
  // a dead socket, which is false: a departure goes over `fetch`, and this same
  // file says so forty lines down («  A mutation can be held while the stream is
  // perfectly healthy »). The reason is that a dead relay is the thing the
  // operator can act on, and reconnecting reaches the queue anyway — the
  // connected edge is what `onReconnection` waits for.
  if (owed) {
    return {
      name: "retry",
      words: `connection.${condition}.action`,
      act: () => reconnectNow(),
    };
  }
  if (waiting > 0) {
    return { name: "send", words: "connection.send", act: () => void sendNow() };
  }
  return {
    name: "acknowledge",
    words: "connection.acknowledge",
    act: () => clearRefusedDepartures(),
  };
}

/** The conditions that owe the reader more than a word. */
const NOTICE_CONDITIONS: readonly RelayCondition[] = ["lost", "refused"];

/**
 * The notice: what is wrong, since when, and what to do about it.
 *
 * `data-since` CARRIES THE INSTANT THE COPY WAS DERIVED FROM, so a rule can
 * check the DERIVATION rather than the rendering. A time formatted to the
 * minute cannot distinguish `new Date(currentSince)` from `new Date()` inside a
 * test that runs in one second — and what was really wrong was drift, not
 * substitution: the instant was written at the handshake, so the notice
 * announced the session's start as the age of the data.
 *
 * SINCE WHEN IS THE PART THAT MATTERS. « Reconnexion… » tells a reader to wait;
 * « les informations datent de 14:32 » tells them what they are looking at.
 * NE-DOIT-PAS-5 asks for the real reason, never a code — so `refused` says the
 * session is over, and offers the way back rather than a number.
 *
 * @returns The bar, or nothing at all while the connection is good.
 */
export function ConnectionNotice(): ReactElement | null {
  const { t } = useTranslation();
  const { condition, currentSince, signedOut } = useConnection();
  const waiting = useWaiting();
  const refused = useRefused();
  const unsent = useUnsentCount();
  const sending = useSyncExternalStore(subscribeToOutbox, departing);
  const restarting = useSyncExternalStore(subscribeToRestart, restartUnderWay);
  // A CONNECTION LOST TO THE RESTART THE READER ASKED is that restart, already said where it was asked: one message.
  // A session refused is another fact, and stays; but for the one the person has just closed.
  const owed = NOTICE_CONDITIONS.includes(condition) && !(restarting && condition === "lost") && !signedOut;
  // SOMETHING WAITING IS ENOUGH ON ITS OWN. A mutation can be held while the
  // stream is perfectly healthy — a request refused by a network the socket
  // survived — and that is the case where saying nothing is worst: the screen
  // looks entirely current and one of the operator's actions has not left.
  if (!owed && waiting === 0 && refused === 0 && unsent === 0) return null;
  const since = currentSince === null
    ? null
    : timeOfDay(currentSince / 1000);
  const offer = whatToOffer(condition, owed, waiting, refused);
  const said = (key: string) => t(key);
  return (
    <div
      ref={publishNoticeHeight}
      className={`${connectionNotice({ condition })} ${connectionNoticeOverScreen()}`}
      role="status"
      data-part="shell/connection-notice"
      data-connection={condition}
      {...(waiting === 0 ? {} : { "data-pending": String(waiting) })}
      {...(refused === 0 ? {} : { "data-refused": String(refused) })}
      {...(unsent === 0 ? {} : { "data-unsent": String(unsent) })}
      {...(currentSince === null ? {} : { "data-since": String(currentSince) })}
    >
      <span>
        {owed ? t(`connection.${condition}.body`) : ""}
        {owed && since !== null ? ` ${t("connection.since", { time: since })}` : ""}
        {waiting === 0 ? "" : `${owed ? " " : ""}${t("connection.waiting", { count: waiting })}`}
        {refused === 0 ? ""
          : `${owed || waiting > 0 ? " " : ""}${t("connection.refusedOnSending", { count: refused })}`}
        {unsent === 0 ? ""
          : `${owed || waiting > 0 || refused > 0 ? " " : ""}${t("connection.unsent", {
            count: unsent, gesture: gesturesNamed(unsentDepartures(), said), gestures: gesturesNamed(unsentDepartures(), said),
          })}`}
      </span>
      <button
        type="button"
        className={connectionNoticeAction()}
        data-connection-action={offer.name}
        onClick={offer.act}
        // THE RUN UNDER WAY IS SAID ON THE BUTTON THAT ASKS IT, which can ask nothing twice meanwhile.
        disabled={offer.name === "send" && sending}
        aria-busy={(offer.name === "send" && sending) || undefined}
      >
        {t(offer.name === "send" && sending ? "connection.sending" : offer.words)}
      </button>
    </div>
  );
}
