// The editor for ONE setting, as the bottom panel draws it.
//
// It lives with Configuration because that is what makes it change: what a
// setting is, how its raw value is read, and how an edit is filed. It is drawn
// inside the bottom panel, which is a `ui/` primitive — so rather than the
// panel knowing what a setting is, this file DECLARES the block to the panel's
// contract and REGISTERS what draws it.
//
// HOW A SETTING IS NAMED is not reproduced here: `settings-labels.ts` is the
// one implementation, read by the page that lists the settings and by this
// field alike, so a curated label cannot say one thing on a row and another
// above it.
import i18next from "i18next";
import type { KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import type { Setting } from "./types";
import { drawnValue } from "./pending-edits";
import { offeredChoices } from "../../lib/animated-series";
import { SETTINGS_STATE } from "./state";
import { fileName } from "./state";
import { settingIdentifier } from "./catalog";
import { dropRefusal } from "./refusal-toast";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { settingLabel, unitOf, valueWord } from "../../features/settings/labels";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import {
  fieldInput, fieldLabel, fieldUnit, listAdd, listItem, listMove, listRemove, panelField, structureEntry, structureLine,
} from "./variants";
import { settingInWords } from "../../lib/setting-words";
import { FieldRefusal, NotSaved, useFieldRefusal } from "./field-refusal";
import { ScheduleField } from "./schedule-field";
import { formControl, ruleNote } from "../../ui/variants";
import { Switch } from "../../ui/switch";

// The kind this file adds to the panel's block map. Declared here, beside what
// draws it, so the two halves of the contract cannot drift apart.
declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    field: { setting: Setting };
  }
}

// HOW A SETTING IS NAMED is not reproduced here: `settings-labels.ts` is the
// one implementation, read by the page that lists the settings and by this
// panel alike, so a curated label cannot say one thing on a row and another
// above it.

/**
 * The entries of a structure, each as its keys and values: a list of objects is its members, an object is itself.
 *
 * @param raw The structure as the file holds it.
 * @returns The entries, each a list of key and value.
 */
function structureEntries(raw: unknown): [string, unknown][][] {
  const members = Array.isArray(raw) ? raw : raw !== null && typeof raw === "object" ? [raw] : [];
  return members
    .filter((member): member is Record<string, unknown> => member !== null && typeof member === "object")
    .map((member) => Object.entries(member));
}

// The larger unit a unit is counted in once it is whole there, and how many it takes.
const LARGER_UNIT: Readonly<Record<string, readonly [string, number]>> = { s: ["m", 60], m: ["h", 60], h: ["d", 24] };

/**
 * A count of time in the largest unit it is whole in: 336 hours are 14 days, 120 minutes are 2 hours.
 *
 * @param unit The unit it is written in: `s`, `m`, `h` or `d`.
 * @param count How many.
 * @returns It, in words.
 */
function durationSaid(unit: string, count: number): string {
  const larger = LARGER_UNIT[unit];
  return larger !== undefined && count > 0 && count % larger[1] === 0
    ? durationSaid(larger[0], count / larger[1])
    : i18next.t(`settingValue.duration.${unit}`, { count });
}

// A key that counts in a unit, by its ending: « max_age_hours », « interval_minutes ».
const COUNTED_IN: readonly (readonly [string, string])[] = [["_hours", "h"], ["_minutes", "m"], ["_days", "d"], ["_seconds", "s"]];

/**
 * The name of one key of a structure's entry, in the interface's words.
 *
 * THE FILE'S KEYS ARE NOT WORDS: a disk read « id / path / categories » and a tier « max_age_hours » (preprod
 * reading, 2026-12-26). A key nobody named is said as the file writes it, never dropped.
 *
 * @param name The key as the file writes it.
 * @returns Its label.
 */
function structureKey(name: string): string {
  return i18next.t(`settings.structure.keys.${name}`, { defaultValue: name });
}

/**
 * One value of a structure's entry, in the interface's words.
 *
 * @param name The key it is written under: it says what the value is.
 * @param value The value as the file holds it.
 * @returns A list named whole, each member in its word where it has one; a count with its unit; an object as its
 *     JSON; anything else as a setting's value is said.
 */
function structureValue(name: string, value: unknown): string {
  const word = (member: unknown): unknown => typeof member === "string"
    ? i18next.t(`settings.structure.values.${name}.${member}`, { defaultValue: member })
    : member;
  if (Array.isArray(value) && value.every((member) => member === null || typeof member !== "object"))
    // A list of values is one of names: the two animated series categories are one name, said once.
    return settingInWords("list", offeredChoices(value as string[], "").map(word), undefined, true);
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  const unit = COUNTED_IN.find(([ending]) => name.endsWith(ending))?.[1];
  if (unit !== undefined && typeof value === "number") return durationSaid(unit, value);
  return settingInWords("text", word(value));
}

/**
 * Taps an act of the panel on the keyboard's Enter: the button's own act, held and answered as a tap's is.
 *
 * @param event The key pressed in the field.
 * @param act The button's selector.
 */
function onEnter(event: KeyboardEvent<HTMLInputElement>, act: string): void {
  if (event.key !== "Enter") return;
  event.preventDefault();
  document.querySelector<HTMLElement>(`#sheetin ${act}`)?.click();
}

function FieldBlock({
  block,
}: {
  block: { type: "field" } & PanelBlockMap["field"];
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  const { setting: setting } = block;
  const id = settingIdentifier(setting);
  // The field draws what `drawnValue` answers — what was changed in this panel,
  // else the pending edit, else the file's `brut`. Reading `.brut` alone would draw a
  // list one has just shortened at its old length, so a removal would look
  // like it did nothing. Never `.v`: that is a pre-formatted DISPLAY string
  // (a boolean's `.brut: false` reads `.v: "non"`, always truthy, which would
  // wedge the switch on).
  const v = drawnValue(setting);
  // A REFUSED TEXT SAYS SO UNDER ITS FIELD, as long as it stands there.
  const { refusal, control } = useFieldRefusal(id);

  if (setting.type === "structure")
    return (
      <div className={panelField({ list: true, readOnly: true })} data-part="field" data-read-only="">
        {/* WHAT THE STRUCTURE HOLDS, READ-ONLY: « 1 entrée » and a note sending to the file showed a disk's path and
            categories nowhere in Réglages. It is still not edited here (the note below says why). STACKED, as a
            list's rows are: laid out in the field's default row, the entries and the note ran out of the panel. */}
        {structureEntries(v).map((entry, index) => (
          <dl className={structureEntry()} data-part="field/structure-entry" key={index}>
            {entry.map(([name, value]) => (
              <div className={structureLine()} key={name}>
                <dt>{structureKey(name)}</dt>
                <dd>{structureValue(name, value)}</dd>
              </div>
            ))}
          </dl>
        ))}
        <p className={ruleNote()}>
          {t("settings.field.structureBefore")}{" "}
          <b>{t("settings.field.structureWord")}</b>{" "}
          {t("settings.field.structureAfter")}{" "}
          <code>{fileName(setting.file)}</code>.
        </p>
      </div>
    );

  if (setting.type === "boolean")
    return (
      <div className={panelField()} data-part="field">
        <Switch
          checked={Boolean(v)}
          label={settingLabel(setting)}
          data-part="field/toggle"
          data-field={id}
          data-to={v ? "non" : "oui"}
        />
        <span className={fieldLabel()}>
          {v ? t("states.active") : t("states.inactive")}
        </span>
      </div>
    );

  if (setting.type === "list") {
    const items = Array.isArray(v) ? (v as unknown[]) : [];
    return (
      <div className={panelField({ list: true })} data-part="field">
        {items.length ? (
          items.map((x, index) => (
            <div className={listItem()} data-part="field/list-item" key={index}>
              <span>{String(x)}</span>
              {/* ONE PLACE UP OR DOWN, where the list has an order to change: the ends offer no move that does nothing. */}
              {items.length > 1 ? [-1, 1].map((by) => (
                <button
                  key={by}
                  className={listMove()}
                  data-part="field/list-move"
                  data-movefield={id}
                  data-index={index}
                  data-by={by}
                  disabled={index + by < 0 || index + by >= items.length}
                  aria-label={t(by < 0 ? "settings.field.moveUpAria" : "settings.field.moveDownAria", { value: String(x) })}
                >
                  <Icon paths={by < 0 ? icons.up : icons.down} />
                </button>
              )) : null}
              <button
                className={listRemove()}
                data-part="field/list-remove"
                data-deletefield={id}
                data-index={index}
                aria-label={t("settings.field.removeAria", {
                  // french-ok: the INTERPOLATION placeholder, named by
                  // `removeAria` in fr.json — renaming this half alone
                  // leaves « Retirer {{valeur}} » on screen.
                  valeur: String(x),
                })}
              >
                <Icon paths={icons.x} />
              </button>
            </div>
          ))
        ) : (
          <p className={ruleNote()}>{t("settings.field.emptyList")}</p>
        )}
        {SETTINGS_STATE.adding === id ? (
          // THE NEW ROW IS A FIELD THE PERSON TYPES: « Ajouter » (or Enter) takes it into the list drawn and opens
          // another, « Valider » takes it and files the list. KEYED BY THE ROWS TAKEN: the next row is
          // empty, and one being typed stays as it is while another item is removed.
          <input
            key={`${id}:new:${SETTINGS_STATE.rowsTaken}`}
            className={fieldInput({ mono: false })}
            data-part="field/list-input"
            data-field={id}
            type="text"
            autoCapitalize="off"
            autoCorrect="off"
            autoComplete="off"
            defaultValue=""
            placeholder={t("settings.field.newItemPlaceholder")}
            aria-label={t("settings.field.newItemAria")}
            onInput={dropRefusal}
            onKeyDown={(event) => onEnter(event, "[data-addfield]")}
            {...control}
          />
        ) : null}
        <FieldRefusal refusal={refusal} />
        <button className={listAdd()} data-part="field/list-add" data-addfield={id} onMouseDown={(event) => event.preventDefault()}>
          <Icon paths={icons.plus} />
          {t("settings.field.add")}
        </button>
      </div>
    );
  }

  const empty = v === null || v === undefined || v === "";
  // KEYED BY THE SETTING, for the reason the input below is.
  if (setting.type === "schedule")
    return <ScheduleField key={id} id={id} label={settingLabel(setting)} held={empty ? "" : String(v)}
      fallback={setting.fallback} onKeyDown={(event) => onEnter(event, "[data-commitsetting]")} />;

  // A VALUE AMONG FEW IS CHOSEN, never typed: « nimporte » was taken for a category and « zzz » for a codec (preprod
  // reading, 2026-12-27). One the file holds and the catalogue does not know stays drawn, as the file writes it.
  if (setting.type === "text" && setting.choices !== undefined) {
    const held = empty ? "" : String(v);
    const choices = offeredChoices(setting.choices, held);
    const offered = choices.includes(held) ? choices : [held, ...choices];
    return (
      <div className={panelField({ wraps: refusal !== null })} data-part="field">
        <select key={id} className={formControl()} data-part="field/input" data-field={id} defaultValue={held}
          aria-label={settingLabel(setting)} onChange={dropRefusal} {...control}>
          {offered.map((one) => (
            <option key={one} value={one}>{one === "" ? t("settings.field.undefinedPlaceholder") : String(valueWord(setting.key, one))}</option>
          ))}
        </select>
        <FieldRefusal refusal={refusal} />
      </div>
    );
  }

  const mono = setting.type === "path";
  const numeric = setting.type === "number";
  const unit = unitOf(setting);

  return (
    <div className={panelField({ wraps: refusal !== null || (!unit && setting.type === "duration") })} data-part="field">
      <input
        // KEYED BY THE SETTING, and this is a correctness fix, not a hint.
        // `#sheetin` is a persistent node now, where the legacy layer replaced
        // its innerHTML on every open — a fresh field each time, implicitly.
        // Here the blocks are the same kinds in the same order from one panel
        // to the next, so React would REUSE this very `<input>`: once the
        // operator has typed, the DOM node carries a permanent dirty-value
        // flag, React only updates the `value` ATTRIBUTE, and the next
        // setting's panel opens showing the previous setting's text — which
        // « Valider » then files under the NEW setting's id. Keying by the
        // setting makes a different setting a different node; the panel's
        // own key (`ui/sheet.tsx`) makes the same one opened again fresh too.
        key={id}
        className={fieldInput({ mono: Boolean(mono) })}
        data-part="field/input"
        data-mono={mono || undefined}
        data-field={id}
        type={numeric ? "number" : "text"}
        inputMode={numeric ? "decimal" : undefined}
        defaultValue={empty ? "" : String(v)}
        placeholder={empty ? t("settings.field.undefinedPlaceholder") : ""}
        aria-label={settingLabel(setting)}
        // UNCONTROLLED, AND READ BY « VALIDER » ALONE (`panel-setting.ts`): nothing is filed as the focus leaves it,
        // so « Fermer » and a tap outside drop what was typed. Enter is the keyboard's own « Valider ».
        // THE REFUSAL OF THE LAST TEXT LEAVES AS THE NEXT IS TYPED: it was about a text no longer in the field.
        onInput={dropRefusal}
        onKeyDown={(event) => onEnter(event, "[data-commitsetting]")}
        {...control}
      />
      {unit ? (
        <span className={fieldUnit()}>{unit}</span>
      ) : setting.type === "duration" ? (
        <span className={fieldUnit({ sentence: true })}>{t("settings.field.durationFormat")}</span>
      ) : null}
      <FieldRefusal refusal={refusal} />
    </div>
  );
}

// Declared to the registry as this module evaluates. The shell imports this
// file at boot, before any panel can open.
registerBlock("field", (block) => (
  <>
    <FieldBlock block={block} />
    <NotSaved identifier={settingIdentifier(block.setting)} />
  </>
));
