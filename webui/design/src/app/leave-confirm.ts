// LEAVING A PAGE WITH EDITS WAITING — asked once, whichever way one leaves.
//
// The operator, 2026-09-29 (C1): « Si on veux quitter réglages un message de
// confirmation s'affiche, avec enregistrer, abandonné les modif, ou fermer
// rester sur réglages » — and on Trackers: « Oui ». A page that holds the
// settings' pending edits (`holdsEdits`, `app/navigation.ts`) is left by the
// bar, the menu, a link, or Retour; the first three are the frame's three page
// verbs (`app/frame-verbs.ts`), Retour is the ladder (`app/layers.ts`). Each asks
// HERE before it leaves, so the confirmation is one, and no emitter asks it.
//
// WHAT WAITS IS THE PENDING EDITS' OWN ANSWER (`lib/pending-edits-door.ts`), the
// table the save bar counts: there is no second dirty-tracker. A SCREEN drawn over
// a page holds its own (`lib/screen-draft.ts`) — a follow's quality, the ranking's
// weights — and leaving it asks the same question (played on dev, 2026-12-26).
import i18next from "../i18n";
import { pendingEdits } from "../lib/pending-edits-door";
import { draftsHeld, draftSteppedOff, everyDraft, type DraftsLeft } from "../lib/screen-draft";
import { bridge, dialog } from "../lib/shell-doors";
import { store } from "../lib/store-access";
import { rowFor } from "./navigation";
import { walk } from "./page-switch";

/** The page drawn now. */
function currentPage(): string {
  return String(store.read().state.page ?? "");
}

/** The address the reader is at, decoded: what a screen's draft is kept under. */
function addressDrawn(): string {
  return decodeURIComponent(location.pathname);
}

/**
 * Whether leaving a page for another must ask first.
 *
 * @param from The page being left.
 * @param to The page the leave lands on.
 * @returns True when `from` holds edits, some wait, and `to` is another page.
 */
function askFirst(from: string, to: string): boolean {
  if (walk.driven || from === to || rowFor(from)?.holdsEdits !== true) return false;
  return (pendingEdits()?.waiting() ?? 0) > 0;
}

/**
 * What the pending edits hold, as the question asks about it.
 *
 * @param page The page the words name: the one that holds them.
 * @returns What waits; null when nothing does.
 */
function editsLeft(page: string): DraftsLeft | null {
  const edits = pendingEdits();
  if (edits === undefined || edits.waiting() === 0) return null;
  return {
    nameKey: rowFor(page)?.labelKey ?? "navigation.pages.cfg",
    waiting: edits.waiting(),
    save: () => edits.save().then(() => edits.waiting() === 0),
    drop: edits.drop,
  };
}

/**
 * Opens the three-choice confirmation over the page being left.
 *
 * « Enregistrer » writes, then leaves — and a write that failed keeps its edits
 * and stays, where the failure is drawn; « Abandonner les modifications » drops
 * them, then leaves; « Rester sur … » closes the confirmation AND the layer the
 * leave was asked from — the menu, the account sheet — so the page is given back
 * bare: the operator's « fermer, rester sur réglages » (C1's reader, 2026-09-30).
 *
 * THE LEAVE WAITS FOR THE CONFIRMATION'S OWN ENTRY TO BE GONE. Closing the
 * dialog pops the entry it pushed, and that pop is asynchronous: a leave written
 * in the same task would land first and the pop would undo it. So the leave is
 * handed to the ladder's latch (`walk.afterUnwind`), which fires it once the pop
 * has landed — the dialog's close issues the pop before the choice runs.
 *
 * @param from The page being left — its name is in the words.
 * @param leave What leaves, once the choice allows it.
 * @param stay What « Rester » closes besides the confirmation, if anything.
 */
function askToLeave(from: string, leave: () => void, stay?: () => void): void {
  const left = editsLeft(from);
  if (left === null) {
    leave();
    return;
  }
  askBeforeLeaving(left, leave, stay);
}

/**
 * Opens the same confirmation over what a page or a screen holds unsaved.
 *
 * @param left What waits, what it is called, how it is saved and how it is dropped.
 * @param leave What leaves, once the choice allows it.
 * @param stay What « Rester » closes besides the confirmation, if anything.
 */
function askBeforeLeaving(left: DraftsLeft, leave: () => void, stay?: () => void): void {
  if (dialog === undefined) {
    leave();
    return;
  }
  const count = left.waiting;
  const page = i18next.t(left.nameKey);
  // A FORM IS NOT SAVED: what is typed in it is created by its own button, or lost.
  const { save } = left;
  const bodyKey = save === undefined ? "leaveBodyForm" : count > 1 ? "leaveBodyMany" : "leaveBodyOne";
  let entryLaid = false;
  const onceClosed = (act: () => void) => () => {
    if (!entryLaid) {
      act();
      return;
    }
    walk.afterUnwind = () => {
      act();
      return true;
    };
  };
  dialog.open({
    heading: i18next.t(save === undefined ? "screens.settings.leaveHeadingForm" : "screens.settings.leaveHeading"),
    body: [{
      type: "paragraph",
      runs: [{ text: i18next.t(`screens.settings.${bodyKey}`, { count, page }) }],
    }],
    actions: [
      ...(save === undefined ? [] : [{
        text: i18next.t("screens.settings.leaveSave"),
        tone: "primary" as const,
        run: onceClosed(() => {
          void save().then((taken) => {
            if (taken) leave();
          });
        }),
      }]),
      {
        text: i18next.t(save === undefined ? "screens.settings.leaveAbandonForm" : "screens.settings.leaveAbandon"),
        tone: "dangerOutline",
        run: onceClosed(() => {
          left.drop();
          leave();
        }),
      },
      {
        text: i18next.t("screens.settings.leaveStay", { page }),
        tone: "ghost",
        dismiss: true,
        run: stay ? onceClosed(stay) : undefined,
      },
    ],
  });
  entryLaid = Boolean(history.state && history.state.layer === "dialog");
}

/**
 * Asks before a page verb leaves a page with edits waiting.
 *
 * @param to The page the verb lands on.
 * @param leave The verb's own leave, run as it would have run.
 * @param stay What « Rester » closes besides the confirmation: the layer the
 *     verb was pressed in.
 * @returns True when the confirmation holds the leave; the caller then does
 *     nothing more.
 */
export function heldLeave(to: string, leave: () => void, stay?: () => void): boolean {
  const from = currentPage();
  // A SCREEN IS LEFT whatever page the verb lands on, the one under it included.
  const drafts = walk.driven ? null : draftsHeld(addressDrawn());
  if (drafts !== null) {
    askBeforeLeaving(drafts, () => {
      // THE PAGE UNDER THE SCREEN may hold edits of its own, asked next.
      if (!heldLeave(to, leave, stay)) leave();
    }, stay);
    return true;
  }
  if (!askFirst(from, to)) return false;
  askToLeave(from, leave, stay);
  return true;
}

/**
 * Asks before a sign-out is sent with a setting or a screen's change unsaved: the session's end loses both.
 *
 * ASKED WHATEVER PAGE IS DRAWN, unlike a page verb: every pending edit and every screen's draft goes with the
 * session.
 *
 * @param leave The sign-out.
 * @param stay What « Rester » closes besides the confirmation.
 * @returns True when the confirmation holds the sign-out; false when nothing waits.
 */
export function heldSignOut(leave: () => void, stay?: () => void): boolean {
  if (walk.driven) return false;
  const edits = editsLeft(currentPage());
  const drafts = everyDraft();
  if (edits === null && drafts === null) return false;
  const both = [drafts, edits].filter((one) => one !== null);
  const saves = both.map((one) => one.save);
  askBeforeLeaving({
    nameKey: both[0].nameKey,
    waiting: both.reduce((count, one) => count + one.waiting, 0),
    save: saves.some((save) => save === undefined) ? undefined : async () => {
      for (const save of saves) if (!(await save!())) return false;
      return true;
    },
    drop: () => both.forEach((one) => one.drop()),
  }, leave, stay);
  return true;
}

/**
 * Holds a Retour that would leave a page with edits waiting.
 *
 * The gesture has ALREADY stepped back onto the entry under the page, with the
 * page still drawn. The page's own entry is stepped forward onto again,
 * announced so the ladder does not read it, and the confirmation opens once it
 * has landed: « Rester » leaves the page exactly as it was — its entry on top,
 * so the next Retour asks again — and the two others leave by the Retour the
 * gesture asked for.
 *
 * @param to The page the Retour would give back.
 * @returns True when the Retour is held; the ladder then does nothing more.
 */
export function heldBack(to: string): boolean {
  const from = currentPage();
  if (!askFirst(from, to)) return false;
  return steppedBackOn(() => askToLeave(from, () => bridge.back()));
}

/**
 * Holds a Retour that has stepped off a screen with changes unsaved.
 *
 * Read before anything of the landing: the entry under a screen is a page's, a panel's or another screen's, and the
 * question is the same over each. The screen is drawn again from its draft, which outlives it.
 *
 * @param left The path the Retour left, as the address bar held it.
 * @returns True when the Retour is held; the ladder then does nothing more.
 */
export function heldScreen(left: string): boolean {
  const draft = walk.driven ? null : draftSteppedOff(decodeURIComponent(left), addressDrawn());
  if (draft === null) return false;
  return steppedBackOn(() => askBeforeLeaving(draft, () => bridge.back()));
}

/**
 * Steps forward again onto what a Retour has just left, then asks.
 *
 * @param ask Opens the question, once the entry has landed.
 * @returns False when the step failed: the Retour then stands.
 */
function steppedBackOn(ask: () => void): boolean {
  try {
    walk.passOverEntry();
    bridge.forward();
  } catch (error) {
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.error("heldBack: stepping back onto the page failed", error);
    return false;
  }
  walk.afterUnwind = () => {
    ask();
    return true;
  };
  return true;
}
