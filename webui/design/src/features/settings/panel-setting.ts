// One setting's panel — what a row of a Configuration rubric raises.
//
// It lives with Configuration because that is what makes it change: the
// setting's own schema, the edit pending on it, and whether this instance may
// write at all. The FIELD it draws is already this feature's — `panel-field.tsx`
// registers the `field` block — and what this producer does is build the
// descriptor that names it.
//
// A PRODUCER IS NOT A HOOK: it is called from the click delegation and from the
// addressed-panel table on a cold load at `?panel=setting:<file>:<key>`, so it
// reads the query cache synchronously (invariant 10).
import { accountQuery, heldRights } from "../../lib/account";
import i18next from "i18next";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { registerVerb } from "../../lib/verbs";
import { flattenSettings, savedFile, settingIdentifier, valueShown } from "./catalog";
import { sharedQueryClient } from "../../lib/query-client";
import { secretsQuery, settingsQuery } from "./queries";
import { missingKeyOf } from "./provider-keys";
import { askToRestart, restartService } from "./restart";
import { saveEdits } from "./save-edits";
import type { Secret, Setting, SettingsTopic } from "./types";
import { panel, toast, redraw, icons } from "../../lib/shell-doors";
import { settingLabels, settingNote } from "./labels";
import { settingInWords } from "../../lib/setting-words";
import { addListItem, sameValue } from "./pending-edits";
import { followHeldSave, saveWaitsWith } from "./held-save";
import { SETTINGS_STATE, fileName, refusalOf } from "./state";
import { commitRenewal, fileTypedText } from "./typed-commit";

// THE ICONS COME THROUGH THE ENGINE'S DRAWING SLICE, not by importing
// `app/icons.ts`, and it is invariant 8 that decides. `app/icons.ts` is outside
// `ui/` and `lib/`, so the fan-in ceiling applies to it — four features — and a
// producer per feature importing it directly walked it to five in one phase,
// which is « no god module » arriving exactly where the guard was aimed. Every
// other drawing helper in this tree comes through the same door
// (`lib/engine-drawing.ts`), it is the SAME object either way, and it dies with
// the engine — at which point `app/icons.ts` is the durable home and this line
// is the one that changes.

// The value kinds the reader TYPES, as `panel-field.tsx` draws them: every kind
// that is not a switch, a list or an unbuildable structure ends up in the same
// `<input>`. Kept as the set of what IS typed rather than as the set of what is
// not, so a kind added to the schema has to be named before it gains a control.
const TYPED_FIELDS = new Set(["text", "path", "number", "duration", "schedule"]);

/**
 * Finds one setting among those the layer answered.
 *
 * Args:
 *     identifier: `<file>:<key>`, as the address and the row both spell it.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The setting, or null when the layer has not answered or does not carry it.
 */
function settingOf(identifier: string, cache: PanelCache): Setting | null {
  const topics = cache.held<SettingsTopic[]>(settingsQuery.queryKey);
  if (topics === undefined) return null;
  return flattenSettings(topics).find(
    (setting) => settingIdentifier(setting) === identifier) ?? null;
}

/**
 * What the value a setting holds is CALLED: « stored » when its file writes the key, « default » when no file
 * does and the server answers what applies. « Valeur enregistrée 1,0 » over a key absent from the file said
 * somebody wrote it (preprod reading, 2026-12-26).
 *
 * @param setting The setting, as the catalogue serves it.
 * @returns The label's key.
 */
export function heldValueLabel(setting: { written?: boolean }): string {
  return setting.written === false ? "panels.setting.defaultValue" : "panels.setting.storedValue";
}

/**
 * Builds one setting's descriptor.
 *
 * Args:
 *     identifier: `<file>:<key>`.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null for a setting the layer does not carry — which is
 *     what the engine's producer did by returning early on `!setting`.
 */
function settingPanel(identifier: string, cache: PanelCache): PanelDescriptor | null {
  const setting = settingOf(identifier, cache);
  if (setting === null) return null;
  const translate = i18next.t.bind(i18next);
  // THE PENDING EDITS AND THE INSTANCE'S RIGHTS are the engine's mutable state
  // — not server state, and not this feature's yet: they move with the last
  // delegation verb that writes them, and that is the engine's last lot. Read
  // through the same slice the settings page reads, so the panel and the page
  // cannot disagree about what has been edited.
  const { modifs: pending } = SETTINGS_STATE;
  // WRITING IS A RIGHT (`configuration.write`), subtracted by the ceiling (ruling 23).
  const readOnly = !heldRights().holds("configuration.write");
  const shown = valueShown(setting, pending);
  const changed = pending.has(identifier);
  // THE WHOLE LIST, as the field just above names it: « x265, x264, av1 +1 » under four listed members was a cut.
  const words = (value: unknown): string => settingInWords(setting.type, value, setting.precision, true);
  const note = settingNote(setting.key);
  // DOIT-2: an enabled provider that lacks its key says it cannot run, here as on the row.
  const lacks = missingKeyOf(
    setting,
    flattenSettings(cache.held<SettingsTopic[]>(settingsQuery.queryKey) ?? []),
    cache.held<Secret[]>(secretsQuery.queryKey) ?? [],
    pending,
  );
  // THE MASTER AND THE LOCAL OVERRIDE are no file a save writes: no field is offered.
  const byHand = !savedFile(setting.file);
  return {
    address: "setting:" + identifier,
    title: settingLabels.label(setting),
    meta: [{ m: `${setting.file}.json5 · ${setting.key}` }],
    ...(changed ? { puce: ["info", translate("panels.setting.edited")] } : {}),
    blocs: [
      // An edit waiting draws a chip just above: the note then keeps the panel's block gap from it.
      note === undefined ? null : { type: "note", text: note, spacedAbove: changed },
      lacks === null ? null : {
        type: "note",
        text: translate("screens.settings.cannotRun", { secret: translate(`settings.secrets.${lacks}`, { defaultValue: lacks }) }),
        spacedAbove: changed || note !== undefined,
      },
      byHand ? { type: "note", text: translate("panels.setting.notSavedHere", { file: fileName(setting.file) }), spacedAbove: true } : null,
      // THE NAMES A LIST CAN HOLD, said before one is typed: the catalogue serves them, and another is refused.
      setting.choices === undefined || readOnly || byHand ? null : {
        type: "note",
        text: setting.choices.length === 0
          ? translate("panels.setting.noChoices")
          : translate("panels.setting.choices", { names: setting.choices.join(", ") }),
        spacedAbove: true,
      },
      readOnly || byHand ? null : { type: "field", setting },
      {
        type: "faits",
        // A read-only instance draws no field, and with no note the chip is just above and carries no
        // margin: the box keeps the panel's block gap itself.
        spacedAbove: true,
        lignes: [
          // WHAT EACH LINE IS, SAID (B-341). The panel printed the PENDING
          // value under « Valeur actuelle » and the stored one under « Valeur
          // écrite », and the operator read the two the other way round —
          // rightly: what has just been typed is not current, and what is in
          // the file is not what was written by anybody. So the first line
          // only calls itself « new » when there IS something new; with no
          // pending edit it is the stored value and says so, and the second
          // line does not exist.
          {
            c: translate(changed ? "panels.setting.pendingValue" : heldValueLabel(setting)),
            // What is not yet written is said as the saved value is: a flipped
            // switch in the switch's word, never « true ».
            v: words(shown),
          },
          ...(changed
            ? [{
                c: translate(heldValueLabel(setting)),
                v: words(setting.raw),
                terne: true,
              }]
            : []),
          // The file is on the mono line above; a « Fichier » fact under it
          // says the same thing twice on a screen that has no room for it.
        ],
      },
      {
        type: "actions",
        actions: [
          readOnly
            ? {
                text: translate("panels.setting.readOnly"),
                icone: icons.x,
                desactive: true,
              }
            : null,
          // « VALIDER » — the control the field never had (B-341). The field
          // commits on the native `change` event, which fires once on BLUR;
          // on a phone the keyboard's « ✓ » does not always blur, so an edit
          // the operator had typed was simply never filed and the bottom bar
          // stayed empty. The native path STAYS — it is three measured
          // decisions, written in `panel-field.tsx` — and this is a second
          // way to the same act, never a replacement.
          //
          // IT ENDS THE ACT WHERE THE SAVE IS (`commitEdit`): a value taken closes the panel onto the page and
          // its save bar. So it is offered wherever an edit waits or can be typed: a field the reader types
          // into, a list whose new row is open, and a switch or a list ONCE CHANGED — they file on the tap that
          // changes them, and the panel then stood over the save bar with nothing saying the edit was taken.
          readOnly || byHand || !(TYPED_FIELDS.has(setting.type) || SETTINGS_STATE.adding === identifier || changed)
            ? null
            : {
                text: translate("panels.setting.commit"),
                icone: icons.check,
                ton: "primary",
                target: { commitsetting: identifier },
                // ANOTHER BUTTON AFTER EACH REFUSED TEXT (`typed-commit.ts`): one refusal for one gesture.
                renewal: commitRenewal(),
                // THE PRESS LEAVES THE FIELD ITS FOCUS: a blur filed the text and re-produced the panel between
                // the press and its click, the button moved under the finger and the click could land nowhere.
                keepsFocus: true,
              },
          changed
            ? {
                text: translate("panels.setting.cancelEdit"),
                icone: icons.x,
                target: { cancelsetting: identifier },
              }
            : null,
          // « FERMER », A CONTROL THAT CAN BE TAPPED: at phone width the panel showed only its handle to close it
          // with. On every setting's panel, read-only ones too.
          { text: translate("panels.setting.close"), target: { closesetting: identifier } },
        ],
      },
      // NO SAVE IS PROMISED WHERE NOTHING CAN BE EDITED: a structure has no field here.
      byHand || setting.type === "structure" ? null : { type: "note", text: translate("panels.setting.nothingWritten") },
    ],
  };
}

/* « ANNULER LA MODIFICATION » — the verb this panel offers, living beside the
   panel that offers it. It was the `data-cancelsetting` branch of
   `engine/legacy.js@c0a5062ac`, and it moved here because a producer owns the verbs its own surface carries
   (`frame-model.md` Part 12). Its rule was written FIRST, against the engine's
   branch, and seen red under a mutation of it — a harness rule since deleted, whose holds were
   « cancelling drops that edit », « and leaves every other edit standing »,
   « and the panel is gone ».

   THE MAP IT WRITES IS STILL THE ENGINE'S. `SETTINGS_STATE` is not server state
   and does not move in this lot; what moved is the DECISION about it, which is
   this feature's. So is the redraw and the sentence that follows — both through
   seams that die with the engine.

   The panel closes, and the page is redrawn and the message said in the same
   tap: the layer's own exit animates while the page under it changes. */
async function cancelEdit(identifier: string): Promise<void> {
  // THE REFUSAL OF THE VALUE CANCELLED GOES WITH IT, the one of its file as a whole too: the notice stood over a
  // page that held nothing refused any more (played on dev, 2026-12-26).
  SETTINGS_STATE.refused.delete(identifier);
  SETTINGS_STATE.refused.delete(`${identifier.split(":")[0]}:`);
  // A SAVE THAT WAITS FOR THE NETWORK has not left: the setting is taken out of it, and nothing of it is sent.
  if (saveWaitsWith(identifier)) {
    panel.close();
    const taken = await followHeldSave(identifier);
    redraw();
    toast?.show({ message: i18next.t(taken ? "panels.setting.cancelledToast" : "panels.setting.cancelTooLate") });
    return;
  }
  // A VALUE WHOSE WRITE HAS LEFT is not cancelled: what was typed over it goes back to it, and it stays pending
  // until the write is answered.
  const sent = SETTINGS_STATE.sent.get(identifier.split(":")[0])?.values;
  const left = sent?.has(identifier) === true;
  if (!left) SETTINGS_STATE.modifs.delete(identifier);
  else if (!sameValue(SETTINGS_STATE.modifs.get(identifier), sent.get(identifier))) {
    SETTINGS_STATE.modifs.set(identifier, sent.get(identifier));
  }
  panel.close();
  redraw();
  toast?.show({
    message: i18next.t(left ? "panels.setting.cancelTooLate" : "panels.setting.cancelledToast"),
  });
}

/** The verbs the settings panels offer, called by the click delegation. */
type SettingsVerbs = {
  cancelEdit: (identifier: string) => Promise<void>;
  /** Writes every changed file and reads what came back (B-299). */
  save: () => Promise<void>;
  /** Throws the stale edits away and asks for the settings again. */
  reload: () => void;
  /** Files what the field is holding, without waiting for a blur (B-341). */
  commitEdit: (identifier: string) => void;
  /** Asks before cutting the service for the household (B-300, §17). */
  askToRestart: () => void;
  /** Restarts, once the operator has said so. */
  restart: () => void | Promise<void>;
};

/** Closes the panel on the page an edit was taken from: the save bar is there, and the setting's row is marked. */
function closeOntoSaveBar(): void {
  panel.close();
  redraw();
}

/* « VALIDER » — filing the edit the field is holding, on a tap (B-341), and ending the act.

   THE FIELD IS READ WHERE IT IS DRAWN. The input carries the setting's own
   identity (`data-field`), so this reads the element the reader typed into
   rather than a value handed along a chain — and there is exactly one such
   element open at a time, inside the panel.

   A VALUE TAKEN CLOSES THE PANEL. It used to re-produce it, with a chip and one more button, over the save bar
   the foot note sent the person to: « Clic sur validé rien ne se passe on ne sait pas si ça valide » (the
   operator, preprod, 2026-12-26). The page under it shows the row marked and the bar that saves. A VALUE REFUSED
   KEEPS THE PANEL, re-produced with its refusal and another commit button (`typed-commit.ts`).
*/
function commitEdit(identifier: string): void {
  // A LIST'S NEW ROW is filed at the list's end; left empty, it files nothing and stays open.
  const row = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="field/list-input"][data-field="${CSS.escape(identifier)}"]`);
  if (row !== null) {
    if (addListItem(identifier, row.value)) {
      // RE-PRODUCED FIRST: the row filed leaves the panel, and the keyboard with it.
      panel.produce("setting", identifier);
      closeOntoSaveBar();
    }
    // AN EMPTY ROW FILES NOTHING, and says so: a tap that changed nothing and said nothing read as a broken button.
    else if (row.value.trim() === "") toast?.show({ message: i18next.t("settings.field.emptyRow") });
    return;
  }
  const field = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="field/input"][data-field="${CSS.escape(identifier)}"]`);
  // NO FIELD HOLDS A TEXT: a switch or a list filed its edit on the tap that changed it.
  if (field === null) {
    closeOntoSaveBar();
    return;
  }
  const setting = flattenSettings(
    (sharedQueryClient?.getQueryData<SettingsTopic[]>(settingsQuery.queryKey))
      ?? []).find((one) => settingIdentifier(one) === identifier);
  if (setting === undefined) return;
  const taken = refusalOf(setting, field.value) === null;
  fileTypedText(setting, identifier, field.value);
  if (!taken) return;
  // THE KEYBOARD LEAVES WITH THE PANEL, and before it: the field's own `change` files the same text again on
  // this blur and re-produces the panel, which after the close would raise it back.
  field.blur();
  closeOntoSaveBar();
}

/* RELOADING after a conflict — the only honest verb. The editor's copy is
   stale and there is nothing local worth keeping, so the pending edits go with
   the banner and the settings are asked for again. */
function reloadSettings(): void {
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.refused.clear();
  SETTINGS_STATE.conflict = false;
  SETTINGS_STATE.conflictFiles = [];
  sharedQueryClient?.invalidateQueries({ queryKey: settingsQuery.queryKey });
  redraw();
}

export const settingsVerbs: SettingsVerbs = {
  cancelEdit,
  commitEdit,
  save: saveEdits,
  reload: reloadSettings,
  askToRestart,
  restart: restartService,
};

/* THE VERB THIS PANEL'S OWN BUTTON EMITS. `ui/panel` draws a `target` map onto
   the button and attaches no handler, by contract, so a verb the dying engine
   never knew has nobody until a feature declares it — which is what
   `lib/verbs.ts` exists for, and what ARM 7 of the markup guard refuses to let
   anyone forget. */
registerVerb("commitsetting", commitEdit);
// « FERMER » closes the panel and nothing else: a pending edit stays pending, as after a tap outside.
registerVerb("closesetting", () => panel.close());

registerProducer("setting", {
  produce: settingPanel,
  needs: [settingsQuery, accountQuery],
  holds: (identifier, cache) => settingOf(identifier, cache) !== null,
});
