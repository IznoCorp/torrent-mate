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
import { HELD, isRequestFailure, send, sharedQueryClient } from "../../lib/query-client";
import { configurationStatusQuery, heldDigest, settingsQuery, writeConfigurationFile } from "./queries";
import type { Setting, SettingsTopic } from "./types";
import { dialog, panel, toast, redraw, icons } from "../../lib/shell-doors";
import { settingLabels, settingNote } from "./labels";
import { settingInWords } from "../../lib/setting-words";
import { refusalWords } from "../../lib/refusal";
import { changeSetting } from "./pending-edits";
import { SETTINGS_STATE, changedFiles, fileName, typedValue } from "./state";
import { editsWritten } from "../../lib/pending-edits-door";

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
const TYPED_FIELDS = new Set(["text", "path", "number", "duration"]);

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
  const words = (value: unknown): string => settingInWords(setting.type, value, setting.precision);
  const note = settingNote(setting.key);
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
      byHand ? { type: "note", text: translate("panels.setting.notSavedHere", { file: fileName(setting.file) }), spacedAbove: true } : null,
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
            c: translate(changed
              ? "panels.setting.pendingValue"
              : "panels.setting.storedValue"),
            // What is not yet written is said as the saved value is: a flipped
            // switch in the switch's word, never « true ».
            v: words(shown),
          },
          ...(changed
            ? [{
                c: translate("panels.setting.storedValue"),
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
          // OFFERED FOR THE FIELDS THAT HAVE A PENDING VALUE TO FILE, which is
          // the ones the reader TYPES into. A switch and a list file their
          // edit on the tap that changes them, so there is nothing held back
          // for a « Valider » to release, and a button that files what is
          // already filed is a button that teaches the wrong thing.
          readOnly || byHand || !TYPED_FIELDS.has(setting.type)
            ? null
            : {
                text: translate("panels.setting.commit"),
                icone: icons.check,
                ton: "primary",
                target: { commitsetting: identifier },
              },
          changed
            ? {
                text: translate("panels.setting.cancelEdit"),
                icone: icons.x,
                target: { cancelsetting: identifier },
              }
            : null,
        ],
      },
      byHand ? null : { type: "note", text: translate("panels.setting.nothingWritten") },
    ],
  };
}

/* « ANNULER LA MODIFICATION » — the verb this panel offers, living beside the
   panel that offers it. It was the `data-cancelsetting` branch of
   `engine/legacy.js@c0a5062ac`, and it moved here because a producer owns the verbs its own surface carries
   (`frame-model.md` Part 12). Its rule was written FIRST, against the engine's
   branch, and seen red under a mutation of it — `harness/settings.py`'s
   « cancelling drops that edit », « and leaves every other edit standing »,
   « and the panel is gone ».

   THE MAP IT WRITES IS STILL THE ENGINE'S. `SETTINGS_STATE` is not server state
   and does not move in this lot; what moved is the DECISION about it, which is
   this feature's. So is the redraw and the sentence that follows — both through
   seams that die with the engine.

   The panel closes, and the page is redrawn and the message said in the same
   tap: the layer's own exit animates while the page under it changes. */
function cancelEdit(identifier: string): void {
  SETTINGS_STATE.modifs.delete(identifier);
  panel.close();
  redraw();
  toast?.show({
    message: i18next.t("panels.setting.cancelledToast"),
  });
}

/** The verbs the settings panels offer, called by the click delegation. */
type SettingsVerbs = {
  cancelEdit: (identifier: string) => void;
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

// The status a write the engine REFUSES is answered with: a value it will not take.
const REFUSED = 422;

/* SAVING — the settings' other verb, and the one that made B-299 readable.

   IT WRITES EACH CHANGED FILE over the digest it was read at, and reads what
   comes back. A conflict does not clear that file's edits: it moved under the
   editor, so what is on screen no longer describes what is stored, and throwing
   the operator's work away on top of that would be the second loss. What the
   other files took is written, and leaves the pending edits. */
async function saveEdits(): Promise<void> {
  const pending = SETTINGS_STATE.modifs;
  const written: string[] = [];
  const conflicted: string[] = [];
  for (const file of changedFiles()) {
    const identifiers = [...pending.keys()].filter((identifier) => identifier.startsWith(file + ":"));
    const edits = Object.fromEntries(identifiers.map((identifier) => [identifier.slice(file.length + 1), pending.get(identifier)]));
    let answered;
    try {
      answered = await writeConfigurationFile(file, edits, SETTINGS_STATE.digests.get(file) ?? heldDigest(file));
    } catch (failure) {
      // A FAILED WRITE IS SAID where the setting is drawn, and kept there until
      // the setting is written again. A REFUSAL (422) is the engine's answer:
      // what the edits asked for will not happen, so they are dropped. Any other
      // failure decided nothing about the value: the edits stay, to be saved again.
      if (!isRequestFailure(failure)) throw failure;
      for (const identifier of identifiers) {
        SETTINGS_STATE.refused.set(identifier, {
          status: failure.status, detail: failure.detail, code: failure.code, params: failure.params,
        });
        if (failure.status === REFUSED) pending.delete(identifier);
      }
      continue;
    }
    for (const identifier of identifiers) SETTINGS_STATE.refused.delete(identifier);
    // A WRITE THE OUTBOX HELD, or one that answered nothing, says nothing about
    // the file: neither is a conflict.
    if (answered !== HELD && answered !== undefined && answered.conflict) {
      conflicted.push(file);
      continue;
    }
    written.push(file);
    for (const identifier of identifiers) pending.delete(identifier);
  }
  SETTINGS_STATE.conflict = conflicted.length > 0;
  SETTINGS_STATE.conflictFiles = conflicted;
  // WHAT IS ON DISK IS ASKED FOR AGAIN (B-342), after a conflict too: the rows
  // then show what the file holds now beside the edit kept.
  //
  // AND THE RESTART IS THE LAYER'S FACT (B-343): the banner reads the status.
  await sharedQueryClient?.invalidateQueries({ queryKey: settingsQuery.queryKey });
  await sharedQueryClient?.invalidateQueries({
    queryKey: configurationStatusQuery.queryKey });
  // AND WHAT A SETTING GOVERNS ELSEWHERE re-reads it: a tracker's threshold
  // moves its alert in the render that follows, whichever door saved it.
  editsWritten();
  redraw();
  if (written.length === 0) return;
  toast?.show({
    message: i18next.t("panels.setting.savedToast", {
      files: written.map(fileName).join(", "),
    }),
  });
}

/* « VALIDER » — filing the edit the field is holding, on a tap (B-341).

   THE FIELD IS READ WHERE IT IS DRAWN. The input carries the setting's own
   identity (`data-field`), so this reads the element the reader typed into
   rather than a value handed along a chain — and there is exactly one such
   element open at a time, inside the panel.

   IT RE-PRODUCES THE PANEL, as the native path does: the pending chip, the two
   value lines and the bottom bar all read the edit, and a file that landed
   without the surface moving is the species this wave exists to end. */
function commitEdit(identifier: string): void {
  const field = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="field/input"][data-field="${CSS.escape(identifier)}"]`);
  if (field === null) return;
  const setting = flattenSettings(
    (sharedQueryClient?.getQueryData<SettingsTopic[]>(settingsQuery.queryKey))
      ?? []).find((one) => settingIdentifier(one) === identifier);
  if (setting === undefined) return;
  changeSetting(identifier, typedValue(setting, field.value));
  panel.produce("setting", identifier);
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

/* RESTARTING IS ASKED BEFORE IT IS DONE (B-300, §17).

   « Redémarrer maintenant » used to restart on the tap: the flag dropped and a
   toast said « Service redémarré ». A restart cuts the service for EVERY
   account of the household — §17 — which is the case NE-DOIT-PAS-6's spirit
   covers even though nothing is destroyed, and it is the one thing the sentence
   below has to say rather than merely asking « êtes-vous sûr ? ».

   THE CONFIRMATION IS `ui/dialog`, whose paragraph colour and danger contrast
   R116 holds — so this adds no drawing primitive, only a use of
   one. Cancelling leaves the restart OWED and says nothing about one having
   happened: a confirmation that restarts anyway is a delay. */
function askToRestart(): void {
  const translate = i18next.t.bind(i18next);
  dialog?.open({
    heading: translate("screens.settings.restartConfirmHeading"),
    body: [
      {
        type: "paragraph",
        runs: [{ text: translate("screens.settings.restartConfirmBody") }],
      },
    ],
    actions: [
      {
        text: translate("screens.settings.restartConfirmGo"),
        tone: "danger",
        target: { "data-confirmrestart": "1" },
      },
      {
        text: translate("screens.settings.restartConfirmCancel"),
        tone: "ghost",
        dismiss: true,
      },
    ],
  });
}

/** Restarts, and only once the operator has said so. */
async function restart(): Promise<void> {
  dialog?.close();
  // ASKED OF THE LAYER, because that is where the fact lives now (B-343). The
  // flag used to be dropped on `SETTINGS_STATE` and the service was never told
  // anything — an interface saying a restart had happened over a call nobody
  // made, which is NE-DOIT-PAS-1 from the closest range.
  try {
    await send("POST", "/api/v1/config/restart-web");
  } catch (failure) {
    // A RESTART REFUSED IS SAID, and stays owed: nothing was asked of the service.
    toast?.show({ message: refusalWords(failure, "refusals.internal") });
    return;
  }
  await sharedQueryClient?.invalidateQueries({
    queryKey: configurationStatusQuery.queryKey });
  redraw();
  toast?.show({
    message: i18next.t("screens.settings.restartDone"),
  });
}

export const settingsVerbs: SettingsVerbs = {
  cancelEdit,
  commitEdit,
  save: saveEdits,
  reload: reloadSettings,
  askToRestart,
  restart,
};

/* THE VERB THIS PANEL'S OWN BUTTON EMITS. `ui/panel` draws a `target` map onto
   the button and attaches no handler, by contract, so a verb the dying engine
   never knew has nobody until a feature declares it — which is what
   `lib/verbs.ts` exists for, and what ARM 7 of the markup guard refuses to let
   anyone forget. */
registerVerb("commitsetting", commitEdit);

registerProducer("setting", {
  produce: settingPanel,
  needs: [settingsQuery, accountQuery],
  holds: (identifier, cache) => settingOf(identifier, cache) !== null,
});
