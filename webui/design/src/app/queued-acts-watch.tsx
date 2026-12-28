// THE ACTS THAT WAIT THEIR TURN, KEPT READ BY THE FRAME, and the end of each one said.
//
// An act asked on one page ends while the reader is on another: only something mounted for the document's lifetime
// can say it. It draws nothing; the lists are `ui/queued-acts`.
import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAccount } from "../lib/account";
import { endedSince, sayEnds, useQueuedActs, type QueuedAct } from "../lib/queued-acts";

/**
 * Reads the queue, compares it with what was last read, and says what ended.
 *
 * @returns Nothing drawn.
 */
function Watch(): null {
  const client = useQueryClient();
  const { data } = useQueuedActs();
  const before = useRef<readonly QueuedAct[] | undefined>(undefined);
  useEffect(() => {
    if (data === undefined) return;
    const ended = endedSince(before.current, data.acts);
    before.current = data.acts;
    sayEnds(client, ended);
  }, [client, data]);
  return null;
}

/**
 * The watch, for a signed-in reader: without an account the read is refused, and there is no act of its own.
 *
 * @returns The watch, or nothing.
 */
export function QueuedActsWatch() {
  const { data: account } = useAccount();
  return account ? <Watch /> : null;
}
