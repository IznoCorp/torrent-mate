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
import { digestOf, flattenSettings, savedFile, settingIdentifier, valueShown } from "./catalog";
import { store } from "../../lib/store-access";
import { sharedQueryClient } from "../../lib/query-client";
import { secretsQuery, settingsQuery } from "./queries";
import { missingKeyOf } from "./provider-keys";
import { askToRestart } from "./restart-question";
import { restartService } from "./restart";
import { saveEdits, saveSetting } from "./save-edits";
import type { Secret, Setting, SettingsTopic } from "./types";
import { panel, toast, redraw, icons } from "../../lib/shell-doors";
import { emptiedNote, settingLabels, settingNote, settingSaid } from "./labels";
import { followHeldSave, saveWaitsWith } from "./held-save";
import { addListItem, fileDraft, sameValue } from "./pending-edits";
import { sayRefusal } from "./refusal-toast";
import { SETTINGS_STATE, fileName } from "./state";
import { fileTypedText } from "./typed-commit";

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

// The ranking's criteria, edited on a screen of their own (`ranking-screen.tsx`).
const RANKING_CRITERIA = "ranking.criteria";

/**
 * Whether a setting is one of RWK's bounds: read on its page, changed there, and saved there in one step, as its mode
 * and its trackers' switches are. « Valider » left it waiting for a second act, at the bottom of a page about torrents.
 *
 * @param setting The setting.
 * @returns True for its amounts and its folder.
 */
function savedAtOnce(setting: Setting): boolean {
  return setting.key.startsWith("rwk.") && (setting.type === "number" || setting.type === "path");
}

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
  const words = (value: unknown): string => settingSaid(setting, value, true);
  const note = settingNote(setting.key);
  // DOIT-2: a provider that lacks its key says it cannot run, here as on the row.
  const lacks = missingKeyOf(
    setting,
    cache.held<Secret[]>(secretsQuery.queryKey) ?? [],
  );
  // THE MASTER AND THE LOCAL OVERRIDE are no file a save writes: no field is offered.
  const byHand = !savedFile(setting.file);
  const ranking = setting.key === RANKING_CRITERIA;
  return {
    address: "setting:" + identifier,
    title: settingLabels.label(setting),
    // RWK's bounds are tapped from its own page: a file and a key name would say nothing there.
    meta: setting.key.startsWith("rwk.") ? [] : [{ m: `${setting.file}.json5 · ${setting.key}` }],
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
      // THE NAMES A LIST CAN HOLD, said before one is typed: the catalogue serves them, and another is refused. A
      // text chooses among them in its field.
      setting.choices === undefined || setting.type !== "list" || readOnly || byHand ? null : {
        type: "note",
        text: setting.choices.length === 0
          ? translate("panels.setting.noChoices")
          : translate("panels.setting.choices", { names: setting.choices.join(", ") }),
        spacedAbove: true,
      },
      // THE CRITERIA HAVE A SCREEN that names and weighs them: the panel sends there, never to the file, whose raw
      // code it drew (preprod reading, 2026-12-27).
      ranking ? { type: "note", text: translate("panels.setting.rankingElsewhere"), spacedAbove: true } : null,
      readOnly || byHand || ranking ? null : { type: "field", setting },
      // WHAT AN EMPTIED FIELD REMOVES is said before it is emptied, where the setting may hold nothing: a ceiling or a
      // floor that goes is a guard on the ratio that goes. A default no file writes is called by its name, as its fact is.
      readOnly || byHand || !["number", "duration"].includes(setting.type) || setting.required === true
        || setting.raw === null || setting.raw === undefined || setting.raw === "" ? null : {
        type: "note",
        text: emptiedNote(setting.key)
          ?? translate(setting.written === false ? "panels.setting.emptyDropsDefault" : "panels.setting.emptyRemoves", { value: words(setting.raw) }),
        spacedAbove: true,
      },
      // THE WAY BACK TO THE DEFAULT, which an emptied field is not: it holds nothing.
      readOnly || byHand || setting.defaultNumber === undefined || setting.written === false ? null : {
        type: "note",
        text: translate("panels.setting.backToDefault", { value: words(setting.defaultNumber) }),
        spacedAbove: true,
      },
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
          ranking ? { text: translate("screens.ranking.title"), icone: icons.right, ton: "primary", target: { "ranking-editor": "" } } : null,
          readOnly && !ranking
            ? {
                text: translate("panels.setting.readOnly"),
                icone: icons.x,
                desactive: true,
              }
            : null,
          // « VALIDER » — THE ONE CONTROL THAT FILES (B-341). The field also filed as the focus left it, so
          // « Fermer » and a tap outside made pending a value nobody had validated; nothing else files now.
          //
          // IT ENDS THE ACT WHERE THE SAVE IS (`commitEdit`): a value taken closes the panel onto the page and
          // its save bar. So it is offered wherever an edit waits or can be made: a field the reader types
          // into, a list whose new row is open, a switch or a list once changed here or waiting to be saved.
          readOnly || byHand || !(TYPED_FIELDS.has(setting.type) || SETTINGS_STATE.adding === identifier
            || SETTINGS_STATE.draft?.identifier === identifier || changed)
            ? null
            : {
                text: translate(savedAtOnce(setting) ? "panels.setting.saveNow" : "panels.setting.commit"),
                icone: icons.check,
                ton: "primary",
                target: { commitsetting: identifier },
                // THE PRESS LEAVES THE FIELD ITS FOCUS: a value refused is typed again with the keyboard still up,
                // and nothing moves under the finger between the press and its click.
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
          // It keeps the focus too: the keyboard leaves with the panel, never between the press and its click.
          { text: translate("panels.setting.close"), target: { closesetting: identifier }, keepsFocus: true },
        ],
      },
      // NO SAVE IS PROMISED WHERE NOTHING CAN BE EDITED: a structure has no field here.
      byHand || setting.type === "structure" ? null : {
        type: "note",
        text: translate(savedAtOnce(setting) ? "panels.setting.savedNow" : "panels.setting.nothingWritten"),
      },
    ],
  };
}

/* « ANNULER LA MODIFICATION » — the verb this panel offers, living beside the
   panel that offers it. It was the `data-cancelsetting` branch of
   `engine/legacy.js@c0a5062ac`, and it moved here because a producer owns the verbs its own surface carries
   (`frame-model.md` Part 12). Its rule was written FIRST, against the engine's
   branch, and seen red under a mutation of it — a rule since deleted, whose holds were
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
  /** Reads the settings again after a conflict, the pending edits kept. */
  reload: () => Promise<void>;
  /** Files what the panel holds: the one act that does (B-341). */
  commitEdit: (identifier: string) => Promise<void>;
  /** Asks before cutting the service for the household (B-300, §17). */
  askToRestart: () => Promise<void>;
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
   KEEPS THE PANEL, with what was typed and the reason it was refused.
*/
async function commitEdit(identifier: string): Promise<void> {
  // A LIST'S NEW ROW goes at the list's end; left empty, it adds nothing and stays open — unless the list was
  // changed otherwise, and that change is what is validated.
  const row = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="field/list-input"][data-field="${CSS.escape(identifier)}"]`);
  if (row !== null) {
    const empty = row.value.trim() === "";
    // AN EMPTY ROW FILES NOTHING, and says so: a tap that changed nothing and said nothing read as a broken button.
    if (empty && SETTINGS_STATE.draft?.identifier !== identifier) {
      return sayRefusal(identifier, i18next.t("settings.field.emptyRow"));
    }
    // A VALUE REFUSED is said by `addListItem`, and the row keeps it.
    if (!empty && !addListItem(identifier, row.value)) return;
    fileDraft(identifier);
    closeOntoSaveBar();
    return;
  }
  const field = document.querySelector<HTMLInputElement | HTMLSelectElement>(
    `#sheetin [data-part="field/input"][data-field="${CSS.escape(identifier)}"]`);
  // NO FIELD HOLDS A TEXT: a switch or a list, changed in this panel or already waiting.
  if (field === null) {
    fileDraft(identifier);
    closeOntoSaveBar();
    return;
  }
  const setting = flattenSettings(
    (sharedQueryClient?.getQueryData<SettingsTopic[]>(settingsQuery.queryKey))
      ?? []).find((one) => settingIdentifier(one) === identifier);
  if (setting === undefined) return;
  if (!fileTypedText(setting, identifier, field.value, field.validity?.badInput === true)) return;
  // THE KEYBOARD LEAVES WITH THE PANEL.
  field.blur();
  closeOntoSaveBar();
  if (savedAtOnce(setting) && SETTINGS_STATE.modifs.has(identifier)) await saveSetting(identifier);
}

/* RELOADING after a conflict: the files' new values and versions are read, and what this person changed stays
   pending over them. A value the file already holds is no edit any more; one both changed is said with the value now
   in place (`changedElsewhere`) before it can be saved. NOTHING IS RE-PINNED ON A READ THAT FAILED: the next save
   would otherwise compare against a version nobody has seen. */
async function reloadSettings(): Promise<void> {
  let topics: SettingsTopic[];
  try {
    topics = await sharedQueryClient!.fetchQuery({ ...settingsQuery, staleTime: 0 });
  } catch {
    toast?.show({ message: i18next.t("screens.settings.reloadFailed") });
    return;
  }
  for (const file of SETTINGS_STATE.conflictFiles) {
    const digest = digestOf(topics, file);
    if (digest !== "") SETTINGS_STATE.digests.set(file, digest);
  }
  for (const setting of flattenSettings(topics)) {
    const identifier = settingIdentifier(setting);
    if (SETTINGS_STATE.conflictFiles.includes(setting.file)
      && sameValue(SETTINGS_STATE.modifs.get(identifier), setting.raw)) SETTINGS_STATE.modifs.delete(identifier);
  }
  SETTINGS_STATE.conflict = false;
  SETTINGS_STATE.conflictFiles = [];
  toast?.show({ message: i18next.t("screens.settings.reloaded") });
  store.touch();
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
// « FERMER » closes the panel and files nothing, as a tap outside does: what was typed or changed here and not
// validated is dropped (`pending-edits.ts`), an edit already waiting stays.
registerVerb("closesetting", () => panel.close());

registerProducer("setting", {
  followsEvents: false, because: "a value is being chosen: its save compares the version it was opened on",
  produce: settingPanel,
  needs: () => [settingsQuery, accountQuery],
  holds: (identifier, cache) => settingOf(identifier, cache) !== null,
});
