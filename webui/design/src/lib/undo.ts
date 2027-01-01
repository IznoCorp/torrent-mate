// AN UNDO IS AN ACT, said like one: taken at the tap, done or refused once the server has answered.
//
// « Annuler » was the one act of the interface that said nothing: the message left with the tap, the row came back at
// once, and a refusal took it away again in silence, seconds later, with nothing left to press. So every undo goes
// through here: the tap is answered by « Annulation : en cours… », the end by its own sentence, and a refusal by the
// server's words WITH the undo offered again, on a message of its own (an undo runs once per message).
import i18next from "i18next";

import { failureWords } from "./refusal";
import { sayWriteHeld } from "./say-write-failure";
import { toast } from "./shell-doors";
import type { Message } from "../ui/toast";

/**
 * What an undo came to: done, kept by the outbox, waiting its turn, which it said itself, refused, and why, or over:
 * another act left nothing to undo, said with no button.
 */
export type UndoEnd = "done" | "held" | "queued" | { refused: string } | { over: string };

/** An act that can be undone, as its message says it. */
export type Undoable = {
  /** What the act came to. */
  said: string;
  /** Undoes it, and answers what that came to. */
  undo: () => Promise<UndoEnd>;
  /** What is said once it is undone. */
  undone: string;
};

/**
 * Runs an undo and says each of its moments.
 *
 * @param act The act undone.
 */
async function run(act: Undoable): Promise<void> {
  toast?.show({ message: i18next.t("message.undoUnderWay"), standing: true });
  let end: UndoEnd;
  try {
    end = await act.undo();
  } catch (failure) {
    end = { refused: failureWords(failure) ?? i18next.t("verbs.acquisition.failed") };
  }
  if (end === "held") return sayWriteHeld();
  if (end === "queued") return;
  if (end === "done") return void toast?.show({ message: act.undone });
  if ("over" in end) return void toast?.show({ message: end.over });
  toast?.show(undoable({ ...act, said: end.refused }));
}

/**
 * The message of an act that can be undone.
 *
 * @param act The act: what it came to, what undoes it, what is said then.
 * @returns The message, to show.
 */
export function undoable(act: Undoable): Message {
  return { message: act.said, undo: () => void run(act) };
}
