// What a tap on a rule does: ask, refuse, change, delete — each shown at the tap, sent once, its outcome said.
//
// NONE IS EVER HELD (`lib/write-holding.ts`): an ask replayed days later would download what nobody waits for any more.
import i18next from "i18next";

import { RULES_ADDRESS, followRulesQuery, type FollowRule } from "../../lib/follow-rules";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { refusalCode } from "../../lib/refusal";
import { bridge, dialog, screens, toast } from "../../lib/shell-doors";
import { neverHeldWords } from "../../lib/unsent-words";
import { registerVerb } from "../../lib/verbs";
import { PREVIEWS_KEY, ruleMatchesQuery, type RuleMatch, type RuleMatches } from "./queries";
import { isSaving, requestingOf, sayRequesting, saySaving } from "./requesting";
import { REQUESTS_PER_CALL, estimateLine } from "./rule-words";

type Outcome = Schemas["RuleRequestOutcome"];
type State = RuleMatch["state"];

const say = (key: string, values?: Record<string, unknown>): string => i18next.t(`verbs.rules.${key}`, values);

/**
 * Splits what an act's attribute carries.
 *
 * @param value `<rule>|<title>`.
 * @returns The rule and the title.
 */
function targetOf(value: string): { ruleId: number; matchId: string } {
  const cut = value.indexOf("|");
  return { ruleId: Number(value.slice(0, cut)), matchId: value.slice(cut + 1) };
}

/** A rule's titles, as held. */
const heldMatches = (ruleId: number): RuleMatches | undefined =>
  sharedQueryClient?.getQueryData(ruleMatchesQuery(ruleId).queryKey);

/**
 * The title of one of a rule's matches.
 *
 * @param ruleId The rule.
 * @param matchId The match.
 * @returns Its title.
 */
const titleOf = (ruleId: number, matchId: string): string =>
  heldMatches(ruleId)?.matches.find((one) => one.id === matchId)?.title ?? "";

/**
 * Moves titles to another state where they are drawn, their counts and their estimate with them.
 *
 * @param ruleId The rule.
 * @param ids The titles.
 * @param state Where they now stand.
 */
function move(ruleId: number, ids: readonly string[], state: State): void {
  const moved = new Set(ids);
  sharedQueryClient?.setQueryData(ruleMatchesQuery(ruleId).queryKey, (held: RuleMatches | undefined) => {
    if (held === undefined) return held;
    const matches = held.matches.map((one) => (moved.has(one.id) ? { ...one, state, waiting: false, seasonsBeyond: null, autoFailure: null } : one));
    const proposed = matches.filter((one) => one.state === "proposed");
    const count = (of: State) => matches.filter((one) => one.state === of).length;
    return {
      matches,
      rule: {
        ...held.rule,
        counts: { proposed: proposed.length, requested: count("requested"), held: count("held"), refused: count("refused") },
      },
      estimate: {
        bytes: proposed.reduce((sum, one) => sum + (one.estimatedBytes ?? 0), 0),
        unknown: proposed.filter((one) => one.estimatedBytes === null).length,
      },
    };
  });
}

/** The first status by which a server says IT failed, maybe after it wrote. */
const SERVER_ERROR = 500;

/**
 * Whether the server answered that it wrote nothing.
 *
 * @param failure What `send()` threw.
 * @returns True for its refusal; false when no answer came or it broke down: what it did is not known.
 */
function isRefusal(failure: unknown): boolean {
  const status = (failure as { status?: unknown } | null | undefined)?.status;
  return typeof status === "number" && status < SERVER_ERROR;
}

/**
 * Forgets a rule whose last write is not known to have been done, and reads it again.
 *
 * NOTHING OF IT IS DRAWN UNTIL IT IS READ: the rule as it was would show « Demander automatiquement » off while it is
 * on. A read that fails too leaves the screen saying so, with its retry.
 *
 * @param ruleId The rule.
 */
async function forget(ruleId: number): Promise<void> {
  await Promise.all([ruleMatchesQuery(ruleId).queryKey, followRulesQuery.queryKey].map(
    (queryKey) => sharedQueryClient?.resetQueries({ queryKey, exact: true })));
}

/** Forgets the account's rules and every preview, and reads them again: whether a rule stands is not known. */
async function forgetWhichStand(): Promise<void> {
  await Promise.all([
    sharedQueryClient?.resetQueries({ queryKey: followRulesQuery.queryKey, exact: true }),
    sharedQueryClient?.resetQueries({ queryKey: [PREVIEWS_KEY] }),
  ]);
}

/**
 * Says why a rule was not created, or that it is not known whether it was.
 *
 * THE FORM'S BUTTON CLOSES UNTIL ITS PREVIEW IS READ AGAIN, which says whether the account now has the rule.
 *
 * @param failure What `send()` threw.
 * @returns The words for the form, and whether it is known that nothing was created.
 */
export async function creationFailure(failure: unknown): Promise<{ words: string; known: boolean }> {
  if (isRefusal(failure)) return { words: neverHeldWords(failure, "verbs.rules.refused"), known: true };
  await forgetWhichStand();
  return { words: say("createUnknown"), known: false };
}

/** Reads again what an answer to a proposal changed: the rules, the follows, the queue and the suggestions. */
function readAgain(): Promise<unknown> | undefined {
  return sharedQueryClient?.invalidateQueries({
    predicate: ({ queryKey: [address] }) => typeof address === "string" && address.startsWith("/api/v1/acquisition/")
      // A PREVIEW AND A NAME'S SUBJECTS ask the provider: an answer to a proposal changes neither.
      && !address.startsWith(`${RULES_ADDRESS}/`),
  });
}

/**
 * Asks for some proposals of a rule, one call.
 *
 * @param ruleId The rule.
 * @param matchIds The proposals.
 * @returns What each came to.
 */
async function ask(ruleId: number, matchIds: readonly string[]): Promise<Outcome[]> {
  const answer = await send<Outcome[]>("POST", `${RULES_ADDRESS}/${ruleId}/requests`, { matchIds });
  const outcomes = answer === HELD || answer === undefined ? [] : answer;
  const became = (...results: Outcome["result"][]) => outcomes.filter((one) => results.includes(one.result)).map((one) => one.id);
  move(ruleId, became("requested", "already_requested"), "requested");
  move(ruleId, became("held"), "held");
  return outcomes;
}

/**
 * Asks for one proposal, and says what came of it.
 *
 * @param ruleId The rule.
 * @param matchId The proposal.
 */
async function requestOne(ruleId: number, matchId: string): Promise<void> {
  const title = titleOf(ruleId, matchId);
  try {
    const [outcome] = await ask(ruleId, [matchId]);
    toast?.show({ message: say(`one.${outcome?.result ?? "failed"}`, { title }) });
  } catch (failure) {
    const known = isRefusal(failure);
    toast?.show({ message: known ? neverHeldWords(failure, "verbs.rules.refused") : say("one.unknown", { title }) });
    if (!known) await forget(ruleId);
  }
  void readAgain();
}

/**
 * Asks for every proposal of a rule, a few at a time, and says how many were asked for.
 *
 * A CALL THAT FAILS ENDS IT: what was asked for before it stays asked for, and the sentence counts both. WHAT WAS NOT
 * ASKED FOR IS NOT COUNTED SO: a title the library holds by now, or asked for elsewhere meanwhile, is told apart; and
 * the titles of a call whose answer was lost are said not known, then read again.
 *
 * @param ruleId The rule.
 * @param matchIds The proposals, as they were counted in the question.
 */
export async function requestAll(ruleId: number, matchIds: readonly string[]): Promise<void> {
  if (requestingOf(ruleId) !== undefined || matchIds.length === 0) return;
  const came = { requested: 0, already_requested: 0, held: 0, failed: 0 };
  let reason: string | null = null;
  let sent = 0;
  let unknown = 0;
  sayRequesting(ruleId, { done: 0, total: matchIds.length });
  try {
    for (let from = 0; from < matchIds.length; from += REQUESTS_PER_CALL) {
      sent = Math.min(REQUESTS_PER_CALL, matchIds.length - from);
      const outcomes = await ask(ruleId, matchIds.slice(from, from + REQUESTS_PER_CALL));
      for (const { result } of outcomes) came[result] += 1;
      sayRequesting(ruleId, { done: Math.min(from + REQUESTS_PER_CALL, matchIds.length), total: matchIds.length });
    }
  } catch (failure) {
    if (isRefusal(failure)) reason = neverHeldWords(failure, "verbs.rules.refused");
    else unknown = sent;
  } finally {
    sayRequesting(ruleId, undefined);
  }
  const left = matchIds.length - came.requested - came.already_requested - came.held - unknown;
  const words = [
    came.requested === 0 ? null : say("all.done", { count: came.requested }),
    came.already_requested === 0 ? null : say("all.already", { count: came.already_requested }),
    came.held === 0 ? null : say("all.held", { count: came.held }),
    unknown === 0 ? null : say("all.unknown", { count: unknown }),
    left === 0 ? null : say("all.left", { count: left }),
    reason,
  ];
  toast?.show({ message: words.filter((one) => one !== null).join(" ") });
  if (unknown > 0) await forget(ruleId);
  void readAgain();
}

/**
 * Asks before every proposal of a rule is requested, with how many they are and about what they weigh.
 *
 * @param ruleId The rule.
 */
function askBeforeAll(ruleId: number): void {
  const held = heldMatches(ruleId);
  const proposed = (held?.matches ?? []).filter((one) => one.state === "proposed").map((one) => one.id);
  if (held === undefined || proposed.length === 0) return;
  dialog?.open({
    heading: say("confirmAll.heading", { count: proposed.length }),
    body: [
      { type: "paragraph", runs: [{ text: estimateLine(held.estimate), strong: true }] },
      { type: "paragraph", runs: [{ text: say("confirmAll.body") }] },
    ],
    actions: [
      {
        text: say("confirmAll.go", { count: proposed.length }),
        tone: "primary",
        run: () => {
          dialog?.close();
          return requestAll(ruleId, proposed);
        },
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Refuses a proposal, or proposes a refused title again: moved at the tap, put back when the server refuses, read
 * again when its answer was lost.
 *
 * @param ruleId The rule.
 * @param matchId The title.
 * @param refused Whether it is refused, or proposed again.
 */
async function answer(ruleId: number, matchId: string, refused: boolean): Promise<void> {
  const title = titleOf(ruleId, matchId);
  move(ruleId, [matchId], refused ? "refused" : "proposed");
  try {
    await send(refused ? "POST" : "DELETE", `${RULES_ADDRESS}/${ruleId}/matches/${encodeURIComponent(matchId)}/refusal`);
    toast?.show(refused
      ? { message: say("refusedOne", { title }), undo: () => void answer(ruleId, matchId, false) }
      : { message: say("proposedAgain", { title }) });
  } catch (failure) {
    if (isRefusal(failure)) {
      move(ruleId, [matchId], refused ? "proposed" : "refused");
      toast?.show({ message: neverHeldWords(failure, "verbs.rules.refused") });
    } else {
      toast?.show({ message: say(refused ? "refuseUnknown" : "proposeUnknown", { title }) });
      await forget(ruleId);
    }
  }
  void readAgain();
}

/**
 * Changes a rule: drawn at the gesture, put back when the server refuses, read again when its answer was lost. ONE AT A TIME: a second is not sent while the
 * first is being written.
 *
 * @param rule The rule as it stands.
 * @param patch What changes.
 */
export async function changeRule(
  rule: FollowRule, patch: Partial<Pick<FollowRule, "kinds" | "sinceYear" | "paused" | "autoPerWeek">>,
): Promise<void> {
  if (isSaving(rule.id)) return;
  saySaving(rule.id, true);
  const draw = (drawn: FollowRule) => {
    sharedQueryClient?.setQueryData(ruleMatchesQuery(rule.id).queryKey,
      (held: RuleMatches | undefined) => (held === undefined ? held : { ...held, rule: drawn }));
    sharedQueryClient?.setQueryData(followRulesQuery.queryKey,
      (held: FollowRule[] | undefined) => held?.map((one) => (one.id === rule.id ? drawn : one)));
  };
  draw({ ...rule, ...patch });
  try {
    const written = await send<FollowRule>("PATCH", `${RULES_ADDRESS}/${rule.id}`, patch);
    if (written !== undefined && written !== HELD) draw(written);
    toast?.show({ message: say(patch.paused === undefined ? "changed" : patch.paused ? "paused" : "resumed", { label: rule.label }) });
    // WHAT IT COVERS MOVED: its titles are read again before its controls are given back.
    await sharedQueryClient?.invalidateQueries({ queryKey: ruleMatchesQuery(rule.id).queryKey });
  } catch (failure) {
    if (isRefusal(failure)) {
      draw(rule);
      toast?.show({ message: neverHeldWords(failure, "verbs.rules.refused") });
    } else {
      toast?.show({ message: say("changeUnknown", { label: rule.label }) });
      await forget(rule.id);
    }
  } finally {
    saySaving(rule.id, false);
  }
}

/** The deletions left without an answer: the rule's name, and whether it was since said deleted. */
const unanswered = new Map<number, { label: string; said: boolean }>();

/**
 * Whether a failure tells that a deletion left without an answer had gone through.
 *
 * @param ruleId The rule.
 * @param failure What the rule's read, or its deletion asked again, answered.
 * @returns True when the rule is no more and this page asked for it.
 */
export const foundDeleted = (ruleId: number, failure: unknown): boolean =>
  unanswered.has(ruleId) && refusalCode(failure) === "rule.not_found";

/**
 * Whether a rule whose deletion went unanswered was already said deleted.
 *
 * @param ruleId The rule.
 * @returns True once it was said.
 */
export const wasSaidDeleted = (ruleId: number): boolean => unanswered.get(ruleId)?.said === true;

/**
 * Says a rule deleted, and leaves nothing of it drawn.
 *
 * @param ruleId The rule.
 * @param label Its name.
 */
function closeDeleted(ruleId: number, label: string): void {
  // OFF THE LIST FIRST: the way back would otherwise draw it for the time of a read.
  sharedQueryClient?.setQueryData(followRulesQuery.queryKey,
    (held: FollowRule[] | undefined) => held?.filter((one) => one.id !== ruleId));
  // THE FORM MAY STATE IT AGAIN: a preview read before says that the account has it.
  sharedQueryClient?.removeQueries({ queryKey: [PREVIEWS_KEY] });
  if (location.pathname === `/acquisition/rules/${ruleId}`) bridge.back();
  toast?.show({ message: say("deleted", { label }) });
  sharedQueryClient?.removeQueries({ queryKey: ruleMatchesQuery(ruleId).queryKey, type: "inactive" });
}

/**
 * Says deleted, once, a rule whose deletion went unanswered and which is found to be no more.
 *
 * « Rien n'a été changé », the server's words for a rule it does not find, would be false: the deletion went through.
 *
 * @param ruleId The rule.
 * @param failure What the rule's read, or its deletion asked again, answered.
 * @returns Whether it was said now.
 */
export function settleDeletion(ruleId: number, failure: unknown): boolean {
  const lost = unanswered.get(ruleId);
  if (lost === undefined || lost.said || !foundDeleted(ruleId, failure)) return false;
  lost.said = true;
  closeDeleted(ruleId, lost.label);
  return true;
}

/**
 * Forgets a rule whose deletion went unanswered, and reads whether it still stands.
 *
 * @param ruleId The rule.
 * @param label Its name.
 */
async function readWhetherDeleted(ruleId: number, label: string): Promise<void> {
  unanswered.set(ruleId, { label, said: false });
  const query = ruleMatchesQuery(ruleId);
  const others = forgetWhichStand();
  void sharedQueryClient?.resetQueries({ queryKey: query.queryKey, exact: true });
  // READ EVEN WHEN ITS SCREEN WAS LEFT; when it is open, this joins the read the reset started.
  try {
    await sharedQueryClient?.fetchQuery(query);
  } catch (failure) {
    settleDeletion(ruleId, failure);
  }
  await others;
}

/**
 * Asks before a rule is deleted: what it asked for stays.
 *
 * @param ruleId The rule.
 */
function askBeforeDelete(ruleId: number): void {
  const label = heldMatches(ruleId)?.rule.label ?? unanswered.get(ruleId)?.label ?? "";
  dialog?.open({
    heading: say("confirmDelete.heading", { label }),
    body: [{ type: "paragraph", runs: [{ text: say("confirmDelete.body") }] }],
    actions: [
      {
        text: say("confirmDelete.go"),
        tone: "danger",
        run: async () => {
          dialog?.close();
          try {
            await send("DELETE", `${RULES_ADDRESS}/${ruleId}`);
          } catch (failure) {
            if (settleDeletion(ruleId, failure)) return;
            const known = isRefusal(failure);
            toast?.show({ message: known ? neverHeldWords(failure, "verbs.rules.refused") : say("deleteUnknown", { label }) });
            if (!known) await readWhetherDeleted(ruleId, label);
            return;
          }
          closeDeleted(ruleId, label);
        },
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

registerVerb("rules", () => screens?.rules());
registerVerb("rule-open", (value) => screens?.rule(Number(value)));
registerVerb("rule-request", (value) => {
  const { ruleId, matchId } = targetOf(value);
  return requestOne(ruleId, matchId);
});
registerVerb("rule-refuse", (value) => {
  const { ruleId, matchId } = targetOf(value);
  return answer(ruleId, matchId, true);
});
registerVerb("rule-propose-again", (value) => {
  const { ruleId, matchId } = targetOf(value);
  return answer(ruleId, matchId, false);
});
registerVerb("rule-request-all", (value) => askBeforeAll(Number(value)));
registerVerb("rule-delete", (value) => askBeforeDelete(Number(value)));
