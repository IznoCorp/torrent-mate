// The acts asked by hand that wait their turn, as the server's queue keeps them (`readQueuedActs`).
//
// AN ACT RUNS WHEN NOTHING HOLDS IT ANY MORE, and the layer has no clock: each read of the queue looks whether what
// held an act has let go, and runs it then, as the supervisor would have. One act per medium, whatever the asks.
import { DELETE, GET, route } from "./shared";
import { mockState } from "../state";
import { answeredWith, refused, type Chosen, type MockRoute } from "../router";
import { pageNow } from "../../lib/clock";
import type { components } from "../../contract/types";

/** One act on the wire. */
export type QueuedAct = components["schemas"]["QueuedAct"];
/** How an act ended, or nothing beside « done ». */
type End = Partial<Pick<QueuedAct, "outcome" | "reason" | "owedUntil" | "tracker" | "foldersDeleted" | "foldersPartlyDeleted" | "decisionId">>;
/** What a handler queues. */
export type Asked = Pick<QueuedAct, "verb" | "title"> & Partial<Pick<QueuedAct, "ref" | "folder" | "entry" | "mediaId" | "journeyId">> & {
  /** What the act is about: a second ask on it joins the first. */
  subject: string;
  /** Whether something still holds it. */
  held: () => boolean;
  /** Why it waits. */
  waitReason: QueuedAct["waitReason"];
  /** Does it, judged again then. */
  run: () => End;
};

type Held = { act: QueuedAct; asked: Asked | null };

/** How many acts were queued since the page loaded: a uid never names two of them, one taken back included. */
let asks = 0;

const queues = new WeakMap<ReturnType<typeof mockState>, Held[]>();

/** The queue of the layer's current state: a reset forgets it with everything else. */
function queue(): Held[] {
  const state = mockState();
  let held = queues.get(state);
  if (held === undefined) {
    held = [];
    queues.set(state, held);
  }
  return held;
}

/** The one line of the list no hand act makes: a library folder being corrected. */
const CORRECTION: QueuedAct["verb"] = "correct_identity";

/** The instant an act is dated with, epoch seconds. */
const now = () => pageNow().getTime() / 1000;

/** What an act says before anything is known of it. */
const BLANK = {
  state: "queued", settledAt: null, waitReason: null, outcome: null, reason: null, correctionBlock: null, owedUntil: null, tracker: null,
  foldersDeleted: 0, foldersPartlyDeleted: 0, videosLeft: null, videosBefore: null, foldersLeft: [] as string[], folderKept: null, filedAgain: false, plexFollows: false, ref: null, folder: null, entry: null, mediaId: null, journeyId: null, decisionId: null, cancellable: true, mine: true,
} as const;

/** Runs every act nothing holds any more. */
function runTheFree(): void {
  for (const one of queue()) {
    if (one.asked === null || one.act.state !== "queued" || one.asked.held()) continue;
    one.act = { ...one.act, state: "settled", settledAt: now(), waitReason: null, cancellable: false, outcome: "done", ...one.asked.run() };
  }
}

/**
 * Queues an act, or joins the one that waits on the same subject.
 *
 * @param asked The act.
 * @returns What names it.
 */
export function queueAct(asked: Asked): string {
  const same = queue().find(({ act, asked: other }) =>
    act.state === "queued" && other?.subject === asked.subject && act.verb === asked.verb);
  if (same !== undefined) return same.act.uid;
  asks += 1;
  const uid = `act-${asks}`;
  const { verb, title, ref = null, folder = null, entry = null, mediaId = null, journeyId = null, waitReason } = asked;
  queue().push({ asked, act: {
    ...BLANK, uid, verb, title, ref, folder, entry, mediaId, journeyId, waitReason, askedAt: now(), cancellable: verb !== CORRECTION,
  } });
  return uid;
}

/**
 * Whether an act waits on a subject.
 *
 * @param verb The act.
 * @param subject What it is about.
 * @returns True until it runs.
 */
export function waits(verb: QueuedAct["verb"], subject: string): boolean {
  return queue().some(({ act, asked }) => act.state === "queued" && act.verb === verb && asked?.subject === subject);
}

/**
 * The 202 of an act that waits its turn.
 *
 * @param asked The act.
 * @returns The answer.
 */
export function answerQueued(asked: Asked): Chosen {
  return answeredWith(202, { act: queueAct(asked) });
}

/** Every route this subject answers. */
export function queuedActRoutes(): MockRoute[] {
  return [
    route("readQueuedActs", GET, "/acts", () => {
      runTheFree();
      // A CORRECTION LEAVES THE LIST ONCE DONE: its journey says how it ended.
      const acts = queue().map((one) => one.act).filter((act) => act.verb !== CORRECTION || act.state !== "settled");
      return { acts: [...acts.filter((act) => act.state !== "settled"), ...acts.filter((act) => act.state === "settled").reverse()] };
    }),
    route("cancelQueuedAct", DELETE, "/acts/{uid}", (request) => {
      runTheFree();
      const found = queue().find((one) => one.act.uid === request.parameters.uid);
      if (found === undefined) return refused(404, "no act has this uid", "act.unknown");
      if (found.act.state !== "queued") return refused(409, "the act has started", "act.started");
      queue().splice(queue().indexOf(found), 1);
      return { ok: true };
    }),
  ];
}
