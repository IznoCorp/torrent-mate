// What Système has to say — the number the menu button and the drawer's entry
// carry.
//
// TWO FAMILIES, BOTH COUNTED. The maintenance facts the locks read names — a
// lock whose process is gone, a sweep that has not finished, temporary entries
// a crash left behind — AND the machine's faults: a service that stopped
// answering, a dependency that is down. Counting the first alone would keep
// the badge to what one can DO from Maintenance and stay silent on a machine
// that is unwell, which is the reading that was refused.
//
// ONE DERIVATION WITH THE PAGE, whose first block draws one row for each thing counted (`./attention`). The answers are the ones the page draws, from
// the same cache, and the simulated fault is replayed through the same words
// the page replays it with (`./fault`): what the page shows in alert is what
// the badge counts.
//
// IT COUNTS WITHOUT RIGHTS. No right exists yet; when one does, a term counts
// only for an account the right opens its page to — the machine's faults under
// Système's, the maintenance facts under Maintenance's — and a row the account
// cannot open adds nothing and asks for nothing.
import type { components } from "../../contract/types";
import type { Schemas } from "../../lib/contract-schemas";
import { sharedQueryClient } from "../../lib/query-client";
import i18next from "i18next";
import { store } from "../../lib/store-access";
import type { FactRow } from "../../ui/fact-rows";
import { dependencyRow, dependencyRows, diskRow, indexRow, deletionsRow, leftoversRow, serviceRow, staleLockRow, unavailableRow } from "./compose";
import { servicesDown } from "./fault";
import { useLocks } from "./locks-queries";
import { useDependencies, useDisks, useIndexHealth, useServices } from "./queries";
import { factTone } from "./state-words";
import { DEPENDENCIES_KEY, DISKS_KEY, INDEX_HEALTH_KEY, LOCKS_KEY, SERVICES_KEY } from "../../lib/query-keys";

type Fact = Schemas["ServiceFact"] | Schemas["DependencyFact"] | Schemas["DiskFact"] | Schemas["IndexFact"];
type Locks = components["schemas"]["Locks"];

// The contract's tone for a fact that is wrong, and its sweep status for « not
// counted yet ».
const WRONG_TONES: readonly (string | undefined)[] = ["alert", "warning"];
const SWEEP_PENDING = "pending";

/**
 * One thing the badge counts: the section of the page it stands in, none where Maintenance draws it, its row, and the
 * page that holds what it counts where that is another one.
 */
export type Attention = { section: string | null; row: () => FactRow; page?: string };

/** The figures of the index whose media another page lists: the library's « Sans identité » lines. */
const LISTED_ON: Readonly<Record<string, string>> = { unidentified: "lib" };

/**
 * What Système has to say, one entry a thing: the badge counts them, the page's first block draws them.
 *
 * SYNCHRONOUS, over the query cache, as every badge is: the frame reads it at
 * render time, and `useSystemBadgeReads` is what keeps the answers observed.
 * THE ROWS ARE COMPOSED ONLY WHEN DRAWN: the frame counts them at every render.
 *
 * @returns The maintenance facts, then the machine's faults; none when nothing is wrong or nothing has answered yet.
 */
export function systemAttention(): Attention[] {
  // WHAT IS NOT AN ANSWER COUNTS NOTHING. The frame reads these on every
  // page, and a cache entry may hold something other than the contract's shape
  // — a marker written over a read still pending — which a page that draws the
  // answer never meets, because it waits for the read first.
  const held = sharedQueryClient?.getQueryData<Partial<Locks>>(LOCKS_KEY);
  const locksUnread = sharedQueryClient?.getQueryState(LOCKS_KEY)?.status === "error";
  const locks = !locksUnread && held?.pipelineLock && held.sweep ? (held as Locks) : undefined;
  const said: Attention[] = [];
  // UNREADABLE IS ONE FAULT here too, as for the sections below; not answered yet is none.
  if (locksUnread) said.push({ section: null, row: () => ({ ...unavailableRow("locks"), label: i18next.t("navigation.pages.maint") }) });
  if (locks?.pipelineLock.stale) said.push({ section: null, row: () => staleLockRow() });
  // THE FIRST READ OF THE CLIENT IS NOTHING TO HANDLE either: it comes by itself a minute after the start.
  if (locks?.deletionsHeld && locks.deletionsHeld.cause !== "waiting")
    said.push({ section: null, row: () => deletionsRow(locks.deletionsHeld) });
  // A COUNT STILL RUNNING IS NOTHING TO HANDLE: for the minute after a restart nobody knows whether a crash left
  // anything, and a « 1 » led to a page with nothing to do. The locks block says there that it is being counted.
  if (locks !== undefined && locks.sweep.status !== SWEEP_PENDING && locks.sweep.orphans.length > 0)
    said.push({ section: null, row: () => leftoversRow(locks.sweep) });
  /* A SECTION THAT CANNOT BE READ IS ONE FAULT, as the page draws it — one row,
   * « indisponible », in the alert tone — and never « nothing to report »: the
   * badge dropped when the disks or the index could not be read. What its last
   * answer held is not counted over it, since the page does not draw it.
   */
  const add = <One extends Fact>(key: readonly string[], section: string, row: (fact: One) => FactRow,
    replayed: (facts: One[]) => One[] = (facts) => facts) => {
    if (sharedQueryClient?.getQueryState(key)?.status === "error") {
      said.push({ section, row: () => ({ ...unavailableRow(section), label: i18next.t(`screens.system.${section}`) }) });
      return;
    }
    const answer = sharedQueryClient?.getQueryData<unknown>(key);
    for (const fact of replayed(Array.isArray(answer) ? (answer as One[]) : [])) {
      if (WRONG_TONES.includes(factTone(fact))) said.push({ section, row: () => row(fact), page: LISTED_ON[fact.id] });
    }
  };
  add<Schemas["ServiceFact"]>(SERVICES_KEY, "services", serviceRow,
    (services) => (store.read().state.fault === true ? servicesDown(services) : services));
  // WHAT THE PAGE DRAWS AS WRONG COUNTS, in the warning tone as in the alert one: a disk away weighs more than one
  // nearly full, and only the second was counted. Read on the fact's own tone, never on its words: a state that mends
  // itself, or is not known yet, is given another one where it is drawn (`state-words.ts`).
  add<Schemas["DiskFact"]>(DISKS_KEY, "disks", diskRow);
  add<Schemas["IndexFact"]>(INDEX_HEALTH_KEY, "index", indexRow);
  add<Schemas["DependencyFact"]>(DEPENDENCIES_KEY, "dependencies", dependencyRow);
  // A PLEX THAT SHOWS NOTHING OF A CATEGORY has its own row on the page, and counts as one.
  if (sharedQueryClient?.getQueryState(DEPENDENCIES_KEY)?.status !== "error") {
    const answer = sharedQueryClient?.getQueryData<unknown>(DEPENDENCIES_KEY);
    for (const fact of Array.isArray(answer) ? (answer as Schemas["DependencyFact"][]) : []) {
      if ((fact.withoutSection?.length ?? 0) > 0) said.push({ section: "dependencies", row: () => dependencyRows(fact)[1] });
    }
  }
  return said;
}

/**
 * How many things Système has to say.
 *
 * @returns The maintenance facts and the machine's faults, counted; zero when nothing is wrong.
 */
export const systemBadge = (): number => systemAttention().length;

/**
 * Observes the answers `systemBadge` derives from, for as long as the
 * frame draws Système's row.
 *
 * @returns Whether one of them is on its way for the first time; one that failed, or waits for the network, is not.
 */
export function useSystemBadgeReads(): boolean {
  return [useLocks(), useServices(), useDependencies(), useDisks(), useIndexHealth()]
    .some((read) => read.isPending && read.fetchStatus === "fetching" && read.failureCount === 0);
}
