// Where the offline queue is joined to everything it may not import.
//
// THE QUEUE KNOWS NOTHING, ON PURPOSE (MODEL Part 13): not what a mutation
// means, not that there is a query cache, not that there is a socket. Every one
// of those facts has to reach it from somewhere, and this is that somewhere —
// the same job `shell.tsx` does for the rest of the boot, in its own file
// because it is its own subject and `shell.tsx` owns WHEN rather than WHAT.
//
// THREE JOINS, and each names the thing the outbox is forbidden to know:
//
//   THE CACHE — what a departed envelope made stale. Matched on the ADDRESS and
//       never on a domain: a query key in this tree IS an address, so comparing
//       one to the other is a string comparison and not a subject.
//   THE RELAY — the connection coming back, which `online` cannot answer: the
//       browser fires that for the network INTERFACE, not for a server becoming
//       reachable, and the outage this queue is for is most often the second.
//   THE ACCOUNT — whose session it is now: a held write leaves under its owner's.
import { onReconnection } from "../lib/relay-condition";
import { askWhoIsSignedIn } from "../lib/query-client";
import { ADDRESSES_THAT_MOVE_TOGETHER, REPLAY_REFRESHES } from "../lib/queue";
import type { QueryClient } from "@tanstack/react-query";
import { sayLeftByItself } from "./connection-notice";
import {
  departAll,
  installOutbox,
  setHolder,
  setRefresh,
  setSayLeft,
} from "./outbox";

/**
 * Joins the outbox to the cache, the relay and the account.
 *
 * @param queryClient The cache a departed envelope makes stale.
 */
export function installOutboxWiring(queryClient: QueryClient): void {
  // WHAT A DEPARTED ENVELOPE MAKES STALE, and why anything must. The optimistic
  // write that made the mutation visible lived in the PREVIOUS document's cache
  // and did not survive the reload; the cache this document booted with holds
  // pre-mutation server state, with `staleTime: Infinity`, no refetch on focus
  // and none on reconnect. Without this the queue empties, the notice says
  // everything has been sent, and the screen goes on showing the opposite of
  // what the server holds for the life of the process.
  setRefresh((path) => {
    // EVERY KEY THE PATH'S OWN SURFACE FANS OUT TO, and not only its own. A
    // staging decision writes optimistically into the staging list OR the
    // acquisition queue — the card can be in either — and the online path
    // invalidates BOTH. Matching the envelope's address alone reached one of
    // them, so a decision taken offline on a blocked acquisition card departed
    // and left that queue showing the optimistic removal for the life of the
    // process. The pairing is declared by the module that MAKES the two-key
    // write (`lib/queue.ts`), because those are domain addresses and invariant
    // 10 refuses them in the frame; this reads the list without knowing what is
    // in it, and the queue still knows nothing at all.
    // MATCHED ON EITHER END. `find(([one]) => …)` read only the pair's FIRST
    // address, so a replayed take never reached
    // staging — the same defect the pairing was written to fix, in the other
    // direction.
    const also = ADDRESSES_THAT_MOVE_TOGETHER.find(
      (pair) => pair.some((one) => path.startsWith(one)));
    // AND THE LISTS A VERB REFRESHES ONLINE THAT ARE NOT UNDER ITS ADDRESS — a
    // reassign moves the queue and the follows, a Plex answer the queue. One-way,
    // so declared apart from the pairing, in the same module and for the same
    // reason; read here without knowing what is in it.
    const alsoRefreshed = REPLAY_REFRESHES
      .filter((entry) => entry.write.test(path))
      .flatMap((entry) => entry.lists);
    void queryClient.invalidateQueries({
      predicate: (query) => {
        const key = query.queryKey[0];
        if (typeof key !== "string") return false;
        if (path === key || path.startsWith(`${key}/`)) return true;
        return (also !== undefined && also.includes(key)) || alsoRefreshed.includes(key);
      },
    });
  });
  setHolder(askWhoIsSignedIn);
  setSayLeft(sayLeftByItself);
  installOutbox();
  // AND WHENEVER THE LIVE CONNECTION COMES BACK: a server restarting behind perfectly good wifi moves no `online` event.
  onReconnection(() => void departAll());
}
