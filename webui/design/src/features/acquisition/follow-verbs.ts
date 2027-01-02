// THE FOLLOWS' VERBS, answered here rather than by the dying engine.
//
// « Ajouter » / « Suivre la série » is the acquisition's act: it puts a medium
// into what the operator is waiting for. Its EMITTERS were React already — a
// suggestion's panel and a medium's own sheet — and what moves here is the
// READER. The engine's branch and its body are deleted in the same commit; the
// engine dies by SUBTRACTION (D5) and the size ledger refuses it upward.
//
// TWO EMITTERS, ONE ACT, AND THEY DIFFER BY WHAT THEY CARRY BESIDE THE NAME.
// A suggestion carries `sugid`, its card's handle in the reserve; a sheet carries
// `fkind`, the medium's KIND — spelled here as the emitters spell them, since
// the prefixed form is a name and this file is not where either is coined. The handle is what lets the deck
// know the card is spent — following something is answering the question the
// deck asked — and the kind is what decides which sentence the act says, since
// §5 has a film ADDED and a series FOLLOWED: the one has an end and the other
// does not.
//
// THE BUMP IS EXPLICIT, twice, and it was the engine's reason as much as ours.
// `add` writes the follows cache IN PLACE and no re-render follows on this
// path: the sheet's button becomes « done » only if React is told, and the
// dismissed suggestion leaves the deck only if it is told again. A `write`
// would have given both for free; a Set mutated in place does not.
import i18next from "i18next";
import { profileWords, sameOverride } from "../../lib/profile-override";
import { refusalCode, refusalKey, refusalWords } from "../../lib/refusal";
import type { ActOutcome, Follow, FollowOutcome } from "./types";
import type { Schemas } from "../../lib/contract-schemas";
import { registerVerb } from "../../lib/verbs";
import { store } from "../../lib/store-access";
import { forgetDraft } from "../../lib/screen-draft";
import { panel, toast } from "../../lib/shell-doors";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { undoable, type Undoable } from "../../lib/undo";
import { followActions, suggestions, suggestionsQuery } from "./queries";
import { spend } from "./rejection-verb";
import { redrawReserve } from "./reserve-positions";
import { baseTitle } from "../../lib/titles";
import { followTurned } from "./follow-pause";
import { followedAlready, followedByOthersOnly } from "./followed-already";
import { joinedWords } from "./join-follow";
import { othersOf, stillFollowed } from "../../lib/co-followers";
import { heldRights } from "../../lib/account";
import { settleSwipeRow } from "./settle-swipe-row";
import { followKeyOf } from "../../lib/follow-key";
import { idOn } from "../../lib/act-ids";
import { addKept, addLeft, isAddKept, isAddOut, isSameMedium } from "../../lib/adds-out";
import { onceHeldSent, onReplayed, sharedQueryClient } from "../../lib/query-client";
import { sayInTurn } from "../../lib/asked-outcomes";
import { FOLLOWED, landKeptAdd, type AddBody } from "./kept-adds";

/** What a person chose of the quality profile while adding a medium. */
type ChosenProfile = Schemas["ChosenProfile"];

/** A suggestion as the reserve holds it — the two fields this act reads. */
type Suggestion = Pick<Schemas["Suggestion"], "id" | "title" | "kind" | "why"> & { ids?: Follow["ids"] | null };

/**
 * The identity an emitter wrote onto the element the act was taken on.
 *
 * THE THIRD EMITTER CARRIES ITS OWN. A suggestion is found by its HANDLE in the
 * reserve and a search result by the visit that holds it, but a medium's sheet
 * is reached from anywhere and has no list behind it — so it writes what it
 * knows on the element, exactly as it writes the kind.
 *
 * Args:
 *     element: The element the tap was answered on.
 *
 * Returns:
 *     What it carries, or null when it carries nothing readable — an absent
 *     attribute and an unreadable one are the same answer here, because both
 *     mean the act has no identity to send.
 */
function identityOn(element: HTMLElement): Follow["ids"] | null {
  const written = element.dataset.followIds;
  if (written === undefined || written === "") return null;
  try {
    return JSON.parse(written) as Follow["ids"];
  } catch (unreadable) {
    return null;
  }
}

/**
 * What the act changes in the quality profile for the medium, as its page wrote it beside the identity.
 *
 * @param element The element the tap was answered on.
 * @returns The choices, or undefined: the medium then follows the profile.
 */
function profileOn(element: HTMLElement): ChosenProfile | undefined {
  const written = element.dataset.followProfile;
  return written === undefined ? undefined : (JSON.parse(written) as ChosenProfile);
}

/**
 * Drops what was ticked on the page a title's profile is chosen on before it is added.
 *
 * @param ids The title's identity; the page is addressed by one of them.
 */
function forgetAddDraft(ids: Follow["ids"] | null | undefined): void {
  for (const [provider, id] of Object.entries(ids ?? {})) forgetDraft(`/quality/${provider}:${id}`);
}

/** How long a dismissed row takes to collapse, in milliseconds. */
const COLLAPSE = 320;

/**
 * Says that a medium is followed already: the tap asked for what is there.
 *
 * @param title The medium's title.
 */
function sayFollowed(title: string): void {
  toast?.show({ message: i18next.t("verbs.follows.already", { title }) });
}

/**
 * Takes a suggestion out of the deck, with the collapse the row is drawn for.
 *
 * The row is collapsed by hand because the list is not rebuilt on this path: a replaced node cannot animate. A PILE
 * HAS NO ROW to collapse and is drawn again: its top card stood there after « Ajouter », offered a second time.
 *
 * Args:
 *     id: The suggestion.
 *     position: Its index into the reserve.
 */
function takeSuggestionOutOfTheDeck(id: string, position: number): void {
  spend(id, true);
  const row = document.querySelector<HTMLElement>(`[data-dismissable="${position}"]`);
  if (!row) return redrawReserve();
  row.style.height = `${row.getBoundingClientRect().height}px`;
  requestAnimationFrame(() => row.classList.add("gone"));
  setTimeout(() => row.remove(), COLLAPSE);
}

/**
 * What is said when the medium was already asked for and keeps the profile it had.
 *
 * WHOSE IT IS IS NEVER SAID: the account may not see who asks for what. Which profile applies is, since the choices
 * just made do not.
 *
 * @param title The medium.
 * @param sent What the add chose, if anything.
 * @param now The follow the server answered.
 * @returns The sentence, or undefined when the choices were taken, or none was made.
 */
function profileKept(title: string, sent: ChosenProfile | undefined, now: Partial<Follow> | undefined): string | undefined {
  if (sent === undefined || now === undefined) return undefined;
  const overrides = sent.override === undefined || sameOverride(sent.override, now.profileOverride ?? {});
  const excepts = sent.subtitlesAccepted === undefined || sent.subtitlesAccepted === (now.subtitlesAccepted === true);
  if (overrides && excepts) return undefined;
  // THE FLOOR IN FORCE IS OF THE PROFILE TOO: « celui par défaut » was said beside a 1080p another account asked.
  const changes = profileWords({
    floor: now.quality ?? null, subtitlesAccepted: now.subtitlesAccepted === true, override: now.profileOverride ?? {},
  }, i18next.t);
  return changes === "" ? i18next.t("verbs.follows.profileKeptPlain", { title })
    : i18next.t("verbs.follows.profileKept", { title, changes });
}

/**
 * What is said of an add the server took.
 *
 * @param title The medium.
 * @param film Whether it is a film: it is added, a series is followed.
 * @param profile What the add chose of its quality profile, if anything.
 * @param now The follow the server answered.
 * @returns The sentence.
 */
function addedWords(title: string, film: boolean, profile: ChosenProfile | undefined, now: Partial<Follow> | undefined): string {
  return profileKept(title, profile, now) ?? i18next.t(film ? "verbs.follows.added" : "verbs.follows.followed", { title });
}

// AN ADD MADE OFFLINE IS ANSWERED ONCE THE NETWORK IS BACK, the page loaded again meanwhile or not: that it was taken,
// or refused and why, is said from the write itself, which outlives the page that made it. So is a profile another
// account keeps, the choices sent with the add being lost.
onReplayed((replayed) => {
  if (replayed.path !== FOLLOWED) return false;
  const { title, kind, profile } = replayed.body as AddBody & { profile?: ChosenProfile };
  const { answer, failure } = replayed;
  if (failure !== undefined) {
    sayInTurn(() => i18next.t("verbs.follows.refused", { title }));
    return true;
  }
  landKeptAdd(replayed, async (follow) => followActions?.adopt(follow));
  sayInTurn(() => addedWords(title, isFilmKind(kind), profile, answer as Partial<Follow> | undefined));
  return true;
});

/**
 * Whether a kind, as its emitter wrote it, is a film's.
 *
 * @param kind The kind an element or a card carries.
 * @returns True for a film.
 */
function isFilmKind(kind: string | undefined): boolean {
  // french-ok: an attribute VALUE, frozen with the DOM contract `media-details.tsx`
  // emits — the same literal, compared where it arrives; a suggestion and a
  // search result carry the contract's own value (K3-G7, K3-G8)
  return kind === "Film" || kind === "movie";
}

/**
 * Follows a medium, and says which of the two things it did.
 *
 * IT RETURNS EARLY ON A MEDIUM ALREADY FOLLOWED, and says that: nothing was
 * asked of the server, and a tap answered by silence reads as a broken button.
 *
 * Args:
 *     title: The medium's title.
 *     kind: What the emitter said it is — the suggestion's `k`, or the sheet's
 *         `fkind`. ANYTHING THAT IS NOT A FILM IS A SERIES, which is the
 *         engine's own default and the safe one: a series is followed
 *         indefinitely and a film is not, so a kind nobody supplied errs
 *         towards the state that keeps looking.
 *     ids: The medium's provider identifiers, when the emitter holds them.
 *     profile: What was chosen of its quality profile, sent with the create.
 *
 * Returns:
 *     What became of the create, or « already » when nothing was asked.
 */
async function follow(title: string, kind: string, ids?: Follow["ids"] | null, profile?: ChosenProfile,
                      offerUndo = false, quiet = false): Promise<FollowOutcome | "already"> {
  const film = isFilmKind(kind);
  const medium = { title, ids, kind: kind === "" ? null : film ? "movie" : "show" };
  // THE SAME ADD IS STILL OUT, made here or elsewhere: nothing is sent twice, and nothing is followed yet.
  if (isAddOut(medium)) {
    toast?.show({ message: i18next.t("verbs.follows.underWay", { title }) });
    return "already";
  }
  // ONE THE OUTBOX KEEPS is not followed yet, and is not sent a second time: the message says that it waits.
  if (isAddKept(medium)) {
    forgetAddDraft(ids);
    sayWriteHeld();
    return "already";
  }
  // ALREADY FOLLOWED IS NOT A REFUSAL: what the caller drew for the act stands.
  // NOR IS ONE OTHERS FOLLOW, which this account follows too: the server adds it to the same follow.
  const joined = followedByOthersOnly(followActions?.all() ?? [], medium);
  if (joined === null && followedAlready(followActions?.all() ?? [], medium)) {
    forgetAddDraft(ids);
    sayFollowed(title);
    return "already";
  }
  // THE MESSAGE FOLLOWS THE LAYER'S ANSWER, and this is the whole of the
  // repair. It was shown here, before the request left, so a create the layer
  // REFUSED was announced as a success — the exact sentence of the thing that
  // did not happen — while the list rolled back underneath it with nothing
  // said (§2, §13; §7, §8). The panel still leaves in the tap's own commit
  // (B-249, below): only the message waits, and only for as long as the
  // answer takes.
  //
  // A HELD ACT IS SAID HELD ([850]). Offline, the outbox holds the create and the
  // optimistic write stands: the operator's act has not failed, it has not
  // departed — announcing a refusal over it would be a lie (R107), and so was
  // « ajouté ».
  // THE ADD IS OUT FROM THE TAP, wherever it was made: every surface that offers this medium says so.
  const asked = { ...medium, kind: film ? "movie" : "show" };
  const answered = addLeft(asked);
  let outcome: FollowOutcome | undefined;
  let answeredFollow: Partial<Follow> | undefined;
  let failure: unknown;
  try {
    const answer = followActions?.add({
      title,
      kind: film ? "movie" : "show",
      status: "unverified",
      fresh: true,
      // THE IDENTITY TRAVELS WITH THE ACT when its caller holds one: a follow
      // with none has no sheet, and the layer refuses to record one (B-366).
      ...(ids ? { ids } : {}),
    }, profile);
    store.touch();
    const came = await answer;
    outcome = came?.came;
    answeredFollow = came?.follow;
    failure = came?.failure;
  } finally {
    answered();
  }
  // THE ADD WAS TAKEN: its choices are nobody's changes any more. Left there, the page of the title now followed offered
  // them to be saved over the profile everyone who asked for it shares. REFUSED, they stay ticked for the next try.
  if (outcome !== "refused") forgetAddDraft(ids);
  if (outcome === "refused") {
    // THE REASON, WHERE THE SERVER GAVE ONE: an ended show held whole is refused, with nothing to follow of it.
    const code = refusalCode(failure);
    toast?.show({ message: code !== undefined && i18next.exists(refusalKey(code))
      ? refusalWords(failure, "verbs.follows.refused") : i18next.t("verbs.follows.refused", { title }) });
    // AND WHAT THE ACT WROTE IN PLACE IS PUT BACK by whoever wrote it: the
    // cache is `queries.ts`'s and it has already rolled back; the visit's mark
    // is the add screen's, and this answer is how it learns.
    store.touch();
    return "refused";
  }
  if (outcome === "held") {
    const sent = addKept(asked);
    onceHeldSent(() => {
      sent();
      store.touch();
    });
    store.touch();
    sayWriteHeld();
    return "held";
  }
  store.touch();
  // THE ANSWER SAYS WHO FOLLOWS IT NOW: the others may have left since the tap.
  const shared = joined === null ? null : answeredFollow?.requesters ? answeredFollow as Follow : joined.follow;
  // A BATCH SAYS ITS OWN SENTENCE, once, over all of it.
  if (quiet) return "added";
  const message = shared !== null && othersOf(shared, heldRights()).length > 0 ? joinedWords(title, shared)
    : addedWords(title, film, profile, answeredFollow);
  // « ANNULER » WHERE THE ACCOUNT MAY TAKE IT BACK: taking a follow off asks its own right.
  toast?.show(offerUndo && heldRights().holds("acquisition.follow")
    ? undoable({ said: message, ...undoOf(() => unfollow(medium), title, "verbs.follows.removed") })
    : { message });
  return "added";
}

/**
 * Takes a follow back, found by its medium: the undo of a one-tap follow.
 *
 * Args:
 *     medium: The title, kind and ids the follow was made with.
 *
 * Returns:
 *     What the removal came to; « gone » when no follow of it is held.
 */
function unfollow(medium: Parameters<typeof isSameMedium>[1]): Promise<ActOutcome> {
  const found = (followActions?.all() ?? []).find((one) => isSameMedium(one, medium));
  const key = found === undefined ? null : followKeyOf(found);
  const answered = key === null ? undefined : followActions?.remove(key);
  store.touch();
  return answered ?? Promise.resolve("gone" as const);
}

/**
 * Stops looking for a medium, or starts again — the same act, both ways.
 *
 * IT TOGGLES, and that is why nothing here names a destination. The row and
 * the panel both offer one button whose meaning is « change this », so a
 * caller that passed a status would be deciding what the operator can only
 * have meant by pressing it once.
 *
 * WHAT A LIFTED PAUSE GOES BACK TO DEPENDS ON THE KIND, and it is §5 again: a
 * film is still being looked for, so it returns to `pending`; a series has no
 * end, so it returns to `up_to_date` and resumes watching for what comes next.
 * There is no third answer, and a status this function invented would be a
 * fact about the medium that nothing measured.
 *
 * Args:
 *     key: The follow's key (`<provider>:<providerId>`), which the row and the
 *         panel both carry beside the verb (served-state P1): two media may
 *         share a title, never a key.
 */
function pause(key: string): Promise<void> | undefined {
  const found = (followActions?.all() ?? []).find(
    (follow) => followKeyOf(follow) === key);
  if (!found) return undefined;
  const before = found.status;
  // WHERE A LIFTED PAUSE GOES BACK TO: the two values `updateFollow` accepts besides
  // `disabled` (K3-G10), which is also why the undo cannot replay the status it read.
  const resumedTo = found.kind === "movie" ? "pending" : "up_to_date";
  const after = before === "disabled" ? resumedTo : "disabled";
  // THE BUMP IS EXPLICIT, and for the same reason it is in `follow`: the
  // status is written into the query cache, which moves what React observes
  // and moves nothing the engine still draws. The undo needs it just as much
  // as the act does, so both go through this one door.
  const put = (status: string) => {
    const answered = followActions?.setStatus(key, status);
    store.touch();
    return answered;
  };
  const resumed = after !== "disabled";
  return said(put(after), found.title, () => ({
    message: i18next.t(
      resumed
        ? "verbs.follows.resumed"
        : pausedKey(found),
      { title: found.title }),
    // THE UNDO MOVES WITH THE VERB IT UNDOES. It names the side the act left
    // rather than toggling again: a second toggle is the same act repeated, and
    // it would land on the wrong side of anything that moved in between. It
    // sends a value of the contract's enum, never the status the follow was
    // READ at (`acquiring`, `to_grab`…): the layer refuses those with a 400 and
    // the list is re-read against the server, which owns what the follow is
    // doing.
    undo: undoOf(() => put(after === "disabled" ? resumedTo : "disabled"), found.title,
                 resumed ? pausedKey(found) : "verbs.follows.resumed"),
  }));
}

/**
 * The sentence of a follow no longer looked for.
 *
 * @param follow The follow.
 * @returns The sentence's key: a film is no longer searched for, a series is paused.
 */
function pausedKey(follow: Follow): string {
  return follow.kind === "movie" ? "verbs.follows.searchStopped" : "verbs.follows.paused";
}

/** What is said of an undo that did not go through, by why. */
const UNDO_REFUSED = {
  forbidden: "verbs.follows.forbidden", gone: "verbs.follows.gone", refused: "verbs.follows.undoRefused",
} as const;

/**
 * Says that an act was refused because its follow is gone, and has the screens that drew it read the follows again.
 *
 * @param title The medium.
 */
function sayGone(title: string): void {
  store.touch();
  toast?.show({ message: i18next.t("verbs.follows.gone", { title }) });
}

/** An undo, as an act on a follow offers it. */
type FollowUndo = Pick<Undoable, "undo" | "undone">;

/**
 * The undo of a pause or of a removal, which says how it ended.
 *
 * @param act What undoes it.
 * @param title The medium.
 * @param undone The key of what is said once it is undone.
 * @returns The undo, for `undoable`.
 */
function undoOf(act: () => Promise<ActOutcome> | undefined, title: string, undone: string): FollowUndo {
  return {
    undone: i18next.t(undone, { title }),
    undo: async () => {
      const outcome = await act();
      if (outcome === "done" || outcome === "held") return outcome;
      return { refused: i18next.t(UNDO_REFUSED[outcome ?? "refused"], { title }) };
    },
  };
}

/**
 * Says what became of a pause or a removal — ONCE THE LAYER HAS ANSWERED.
 *
 * The row moved in the tap's own task; the sentence waits, so a refusal is
 * never announced as done first (the reader's L18 round: « retiré », then a
 * silent 403 and the row back). A HELD act says it is kept, with the undo its
 * done sentence offers: offline, the outbox holds it — it has not failed (R107)
 * and it is not done either ([850]).
 *
 * @param answered The act's outcome, once the layer answers.
 * @param title The medium, for the refusal's sentence.
 * @param done The message the act says when it stood.
 */
async function said(
  answered: Promise<ActOutcome> | undefined,
  title: string,
  done: () => { message: string; undo: FollowUndo },
): Promise<void> {
  const outcome = await answered;
  if (outcome === "forbidden") {
    toast?.show({ message: i18next.t("verbs.follows.forbidden", { title }) });
    return;
  }
  if (outcome === "refused") {
    toast?.show({ message: i18next.t("verbs.follows.actRefused", { title }) });
    return;
  }
  if (outcome === "gone") return sayGone(title);
  const { message, undo } = done();
  toast?.show(undoable({ ...undo, said: outcome === "held" ? i18next.t("verbs.acquisition.held") : message }));
}

/**
 * Takes a medium out of the follows, and offers to put it back.
 *
 * THE WHOLE FOLLOW IS HELD, not its title, and the undo RESTORES rather than
 * adds. A follow rebuilt by a create comes back without its year, without
 * « suivi depuis » and without how many times it had been looked for — a
 * different medium wearing the same name, which is what this did until the
 * layer gained an operation that puts one back (B-353).
 *
 * IT RETURNS TO THE HEAD OF THE LIST rather than to the position it held.
 * That is what the act has always done and this move does not change it: the
 * follows are held as a list with no place for a position, so restoring one
 * would mean inventing where it belonged.
 *
 * Args:
 *     key: The follow's key, as its act carried it.
 */
function removeFollow(key: string): Promise<void> | undefined {
  const removed = (followActions?.all() ?? []).find(
    (follow) => followKeyOf(follow) === key);
  if (!removed) return undefined;
  // LEAVING TAKES ONLY ONESELF OFF: who still follows it is said (operator, 2026-12-30).
  const others = othersOf(removed, heldRights());
  const answered = followActions?.remove(key);
  store.touch();
  return said(answered, removed.title, () => ({
    message: others.length === 0 ? i18next.t("verbs.follows.removed", { title: removed.title })
      : `${i18next.t("verbs.follows.left", { title: removed.title })} ${stillFollowed(others, removed.kind)}`,
    undo: undoOf(() => {
      const answered = followActions?.restore(removed);
      store.touch();
      return answered;
    }, removed.title, "verbs.follows.restored"),
  }));
}

/**
 * The follows' acts, for the callers the tap registry is not.
 *
 * TWO OF THEM NOW, and they are not the same kind of caller — the door was
 * opened for the first and this says why the second uses it, since a door
 * whose reason is stale is one nobody dares close.
 *
 * · The add screen follows a medium after a confirmation it draws itself,
 *   so it reaches the act without a `data-*` ever being tapped.
 * · A swiped-open ROW's revealed action is dispatched by CLASS — the
 *   engine reads `.act` then `.pause`, and takes the subject from the
 *   row's own heading text. There is no attribute on that button for a
 *   registry to answer, and giving it one is DRAWING, which is not this
 *   lot's. So the engine's branch keeps the gesture's bookkeeping — the
 *   drawer it must collapse — and calls the act through here.
 *
 * Both callers are the engine's and die with it; until then they call
 * through this door rather than keeping a second copy of an act, which is
 * how two truths about one follow start.
 */
type FollowVerbs = {
  /** Follows a medium, and answers what became of the create: « already » when nothing was asked. */
  follow: (title: string, kind: string, ids?: Follow["ids"] | null, profile?: ChosenProfile,
           offerUndo?: boolean, quiet?: boolean) => Promise<FollowOutcome | "already">;
  /** Takes back the follow of a medium. */
  unfollow: (medium: Parameters<typeof isSameMedium>[1]) => Promise<ActOutcome>;
  pause: (key: string) => Promise<void> | undefined;
  removeFollow: (key: string) => Promise<void> | undefined;
};

// THE DECLARATION RUNS AT MODULE EVALUATION, exactly as a panel producer's
// does, and the boot names this module in `app/panel-contributions.ts` — the
// list whose job is to name what each feature contributes. It is not an
// `install…()` the shell calls: `app/shell.tsx` stood ONE LINE under a 400-line
// hard block, and two acts with an import and a call each took it over. That
// list exists so a feature's contribution costs the shell nothing.
//
// ONE VERB, TWO EMITTERS, and the element is what tells them apart — which is
// why the registry hands the element to the act rather than the value alone.
export const followVerbs: FollowVerbs = { follow, unfollow, pause, removeFollow };

registerVerb("follow", (title, element) => {
  const id = element.dataset.sugid;
  const reserve = (suggestions?.() ?? []) as Suggestion[];
  const at = id === undefined ? -1 : reserve.findIndex((one) => one.id === id);
  const suggestion = reserve[at] ?? null;
  // THE PANEL LEAVES FIRST, in the tap's own commit. The act happens beside
  // it rather than after a wait: the 240 ms the engine spent here is B-249's
  // shape, and a panel that is still on screen while the follows move is a
  // reader watching two things happen in the wrong order.
  // A FOLLOW JOINED FROM ITS OWN PANEL KEEPS IT OPEN, drawn again: it is where the person sees that they follow it.
  const kind = isFilmKind(element.dataset.fkind) ? "movie" : "show";
  const joins = suggestion === null && followedByOthersOnly(followActions?.all() ?? [], { title, ids: identityOn(element), kind }) !== null;
  if (!joins) panel.close();
  // A TITLE OF THE READER'S PLEX LIST STAYS ON IT: the reader chose it, and the server then says what stands of it.
  const stays = suggestion?.why?.code === "on_plex_watchlist";
  if (suggestion !== null && !stays) takeSuggestionOutOfTheDeck(suggestion.id, at);
  // AN ABSENT KIND IS SPELLED AS ONE, not as the series' own word: the test
  // below asks whether it is a film, so the empty string answers « series »
  // without this file holding a second interface word to keep in step.
  const followed = follow(title, suggestion?.kind ?? element.dataset.fkind ?? "",
              suggestion?.ids ?? identityOn(element), profileOn(element))
    // A REFUSED « AJOUTER » BRINGS ITS CARD BACK: the medium is not followed, and the card gone took it out of reach
    // until the page was loaded again.
    .then((outcome) => {
      const stood = outcome !== "refused";
      if (joins) panel.redraw();
      if (!stood && suggestion !== null && spend(suggestion.id, false)) redrawReserve();
      // READ AGAIN FOR ITS WORDS: no event of a film's add need reach this page before the card is looked at.
      if (stood && stays) void sharedQueryClient?.invalidateQueries({ queryKey: suggestionsQuery.queryKey });
      return stood;
    });
  // AND THE STORE IS TOUCHED AGAIN, for the sheet's own button: `add` writes
  // the cache in place, so without this the button never learns the follow
  // happened and stays « Suivre » under the finger that pressed it.
  store.touch();
  if (joins) panel.redraw();
  return followed;
}, (_title, element) => followTurned(followKeyOf({ ids: identityOn(element), kind: isFilmKind(element.dataset.fkind) ? "movie" : "show" })));

// THE PANEL'S OWN ACT, whose target is `data-pause`. Only the panel emits it:
// the row's button carries a class instead, and is dispatched above through
// `__followVerbs`.
//
// THE PANEL LEAVES FIRST, in the tap's own commit, and the 240 ms the engine
// waited here goes with the branch (B-249). The panel leaves inside the
// navigation's own commit, so the wait bought nothing but a state that had
// already moved being announced late.
registerVerb("pause", (title, element) => {
  settleSwipeRow(element);
  panel.close();
  // AN ACT THAT CARRIED NO KEY IS REFUSED AND SAID, never found again by its title.
  const key = idOn(element, "followKey");
  if (key === null) return void toast?.show({ message: i18next.t("verbs.follows.actRefused", { title }) });
  // REMOVED FROM ELSEWHERE between the drawing and the tap: said, never answered by silence.
  return pause(key) ?? sayGone(title);
}, (_title, element) => followTurned(idOn(element, "followKey")));

// THE PANEL'S OWN REMOVAL, whose target is `data-remove`. As with the pause,
// the ROW's « Retirer » carries a class instead and is dispatched through
// `__followVerbs` — and there it is one of TWO destinations, since the same
// class on a library row opens a confirmation dialog rather than removing a
// follow. That arbitration is the engine's drawing and stays with it.
registerVerb("remove", (title, element) => {
  settleSwipeRow(element);
  panel.close();
  const key = idOn(element, "followKey");
  if (key === null) return void toast?.show({ message: i18next.t("verbs.follows.actRefused", { title }) });
  return removeFollow(key) ?? sayGone(title);
});
