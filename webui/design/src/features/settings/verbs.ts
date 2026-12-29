// The settings feature's tap verbs — what its rows, its fields, its search and
// its banners emit.
//
// ONE REGISTRY ANSWERS THEM (`lib/verbs.ts`), and this module is named once in
// `app/panel-contributions.ts`, the boot's list of feature side effects. The
// panels they raise and the acts they forward to stay where they are drawn —
// `panel-setting.ts`, `panel-secret.ts`, `panel-field.tsx` — so this file grows
// no producer and imports no other feature.
import { fillPendingEditsDoor } from "../../lib/pending-edits-door";
import i18next from "i18next";
import { panel } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { registerVerb } from "../../lib/verbs";
import { settingIdentifier } from "./catalog";
import { settingsVerbs } from "./panel-setting";
import { addListItem, changeSetting, draftSetting, drawnValue } from "./pending-edits";
import { heldSettings, renewPins } from "./queries";
import { sayRefusal } from "./refusal-toast";
import type { Setting } from "./types";
import { SETTINGS_STATE } from "./state";

/**
 * Finds one setting among those the layer answered.
 *
 * Args:
 *     identifier: `<file>:<key>`.
 *
 * Returns:
 *     The setting, or undefined when the layer does not carry it.
 */
function heldSetting(identifier: string): Setting | undefined {
  return heldSettings().find((one) => settingIdentifier(one) === identifier);
}

/**
 * Changes the list a setting's panel draws, and re-produces the panel: « Valider » files it.
 *
 * Args:
 *     identifier: The list setting's `<file>:<key>`.
 *     change: What happens to the list's items, in place.
 */
function changeList(identifier: string, change: (items: unknown[]) => void): void {
  const setting = heldSetting(identifier);
  if (setting === undefined) return;
  const drawn = drawnValue(setting);
  const items = Array.isArray(drawn) ? [...(drawn as unknown[])] : [];
  change(items);
  draftSetting(identifier, items);
  panel.produce("setting", identifier);
}

// A panel opens with no row being typed: a row left empty in another panel is not this one's.
registerVerb("setting", (identifier) => {
  SETTINGS_STATE.adding = null;
  panel.produce("setting", identifier);
});

// A secret is never shown, so its panel offers the only act that exists:
// replacing it. The producer takes the KEY and reads the layer's answer itself.
registerVerb("secret", (key) => panel.produce("secret", key));

// A switch carries the value it turns to (`data-to`) beside the setting it
// edits (`data-field`); the field alone is an input, and answers nothing here.
// Nothing is filed: the panel draws it turned, and « Valider » files it.
registerVerb("to", (target, element) => {
  const identifier = element.dataset.field ?? "";
  if (heldSetting(identifier) === undefined) return;
  draftSetting(identifier, target === "oui");
  panel.produce("setting", identifier);
});

registerVerb("deletefield", (identifier, element) =>
  changeList(identifier, (items) => {
    items.splice(Number(element.dataset.index), 1);
  }));

// ONE PLACE UP OR DOWN (`data-by`): an order list is reordered where it is read, never by removing and re-adding.
// A move past either end is no move, and files nothing.
registerVerb("movefield", (identifier, element) => {
  const from = Number(element.dataset.index);
  const to = from + Number(element.dataset.by);
  const setting = heldSetting(identifier);
  const drawn = setting === undefined ? undefined : drawnValue(setting);
  if (!Array.isArray(drawn) || to < 0 || to >= drawn.length || from < 0 || from >= drawn.length) return;
  changeList(identifier, (items) => {
    items.splice(to, 0, ...items.splice(from, 1));
  });
});

// « AJOUTER » OPENS AN EMPTY ROW, and files nothing: the value is the person's to type. It used to push the words
// « valeur N » into the list, which the save then wrote into the configuration. With a row open, it takes the row's
// value into the list drawn and opens the next one; a value refused keeps its row (`addListItem` says why).
registerVerb("addfield", (identifier) => {
  if (heldSetting(identifier) === undefined) return;
  if (SETTINGS_STATE.adding === identifier) {
    const row = document.querySelector<HTMLInputElement>(
      `#sheetin [data-part="field/list-input"][data-field="${CSS.escape(identifier)}"]`);
    if (row !== null && row.value.trim() === "") {
      return sayRefusal(identifier, i18next.t("settings.field.emptyRow"));
    }
    if (row !== null && !addListItem(identifier, row.value)) return;
  }
  SETTINGS_STATE.adding = identifier;
  panel.produce("setting", identifier);
});

registerVerb("cancelsetting", (identifier) => settingsVerbs.cancelEdit(identifier));

// The save ASKS THE LAYER (B-299): a conflict is the layer's answer, never a
// banner raised on the strength of the tap.
registerVerb("save", () => {
  return settingsVerbs.save();
});

registerVerb("reloadsettings", () => settingsVerbs.reload());

// A restart cuts the service for every account of the household (B-300, §17),
// so the tap ASKS, and only the confirmation restarts. The tap is held while the server says what is under way.
registerVerb("restart", () => settingsVerbs.askToRestart());

registerVerb("confirmrestart", () => {
  void settingsVerbs.restart();
});

// The search filters the rows in place; the store's version bump is what
// redraws them.
registerVerb("qsettings", (query) => {
  SETTINGS_STATE.q = query;
  store.touch();
});

/* THE SAME TABLE, OFFERED TO ANOTHER DOOR: a setting a page draws beside its
   subject — a tracker's activation, on its roster row — is filed here, counted
   in the same save bar and written by the same save. Filing it again forgets
   the refusal its last write earned. And the frame asks it, before a page with
   edits waiting is left (C1): how many wait, the save, and the drop. */
fillPendingEditsDoor({
  pending: (identifier) =>
    SETTINGS_STATE.modifs.has(identifier) ? { value: SETTINGS_STATE.modifs.get(identifier) } : undefined,
  file: (identifier, value, kept) => changeSetting(identifier, value, kept),
  // A refusal of the file's configuration as a whole is every one of its waiting edits'.
  refusal: (identifier) => SETTINGS_STATE.refused.get(identifier)
    ?? (SETTINGS_STATE.modifs.has(identifier)
      ? SETTINGS_STATE.refused.get(`${identifier.split(":")[0]}:`) : undefined),
  conflicted: (identifier) => SETTINGS_STATE.conflictFiles.includes(identifier.split(":")[0]),
  held: (identifier) => SETTINGS_STATE.sent.get(identifier.split(":")[0])?.values.has(identifier) === true,
  waiting: () => SETTINGS_STATE.modifs.size,
  save: () => settingsVerbs.save(),
  written: (file, over) => renewPins(file, over),
  drop: () => {
    SETTINGS_STATE.modifs.clear();
    store.touch();
  },
});
