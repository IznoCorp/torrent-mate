// A schedule's field: how often, at what time, and in words when that is; the cron code is its advanced entry.
//
// THE CODE WAS ALL IT OFFERED (« 0 1 * * 3 » in a text field, rehearsal of 2026-12-27), under a list that says « le
// mercredi à 01 h 00 ». The choices are `schedule-choice.ts`'s; what they stand for is said under them, for a code
// typed by hand too, before anything is validated.
//
// « VALIDER » READS ONE FIELD, this one's as any other's (`panel-setting.ts`): the input marked `field/input` holds
// the code, typed in it or kept hidden behind the choices.
import { useState, type KeyboardEvent, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { scheduleInWords, validSchedule } from "../../lib/setting-words";
import { formControl } from "../../ui/variants";
import { FieldRefusal, useFieldRefusal } from "./field-refusal";
import { dropRefusal } from "./refusal-toast";
import { SCHEDULE_KINDS, INTERVALS, choiceAs, choiceOf, codeOf, type ScheduleChoice, type ScheduleKind } from "./schedule-choice";
import { fieldInput, fieldUnit, panelField, scheduleControl, scheduleMeaning } from "./variants";

/** The days of the week, from Monday, as cron numbers them. */
const WEEKDAYS = [1, 2, 3, 4, 5, 6, 0] as const;

/**
 * The field.
 *
 * @param props.id The setting's identifier, as « Valider » finds the field.
 * @param props.label The setting's name.
 * @param props.held The code the setting holds, empty when it holds none.
 * @param props.fallback The schedule that applies when the field is emptied, as the catalogue serves it.
 * @param props.onKeyDown What a key does in a field that is typed: Enter validates.
 * @returns The field.
 */
export function ScheduleField({ id, label, held, fallback, onKeyDown }: {
  id: string;
  label: string;
  held: string;
  fallback?: string;
  onKeyDown: (event: KeyboardEvent<HTMLInputElement>) => void;
}): ReactElement {
  const { t } = useTranslation();
  const { refusal, control } = useFieldRefusal(id);
  const [code, setCode] = useState(held);
  const [choice, setChoice] = useState<ScheduleChoice | null>(() => (held === "" ? { kind: "day", time: "" } : choiceOf(held)));
  const say = (key: string, values?: Record<string, unknown>) => t(`settings.field.schedule.${key}`, values ?? {});

  /** Takes a choice: the code follows it, and the refusal of the last one leaves. */
  function choose(next: ScheduleChoice): void {
    dropRefusal();
    setChoice(next);
    setCode(codeOf(next));
  }

  /** Changes the kind: the code entry keeps the code in force, to be changed by hand. */
  function chooseKind(kind: ScheduleKind): void {
    if (kind !== "code") return choose(choiceAs(kind, choice ?? choiceOf(code)));
    dropRefusal();
    setChoice(null);
  }

  const meaning = code.trim() === ""
    ? (fallback === undefined ? say("unset") : say("unsetDefault", { words: scheduleInWords(fallback) }))
    : validSchedule(code) ? say("meaning", { words: scheduleInWords(code) }) : say("unread");

  return (
    <div className={panelField({ list: true })} data-part="field" role="group" aria-label={label}>
      <label className={scheduleControl()}>
        <span>{say("kind")}</span>
        <select className={formControl()} data-part="field/schedule-kind" value={choice?.kind ?? "code"}
          onChange={(event) => chooseKind(event.currentTarget.value as ScheduleKind)}>
          {SCHEDULE_KINDS.map((kind) => <option key={kind} value={kind}>{say(`kinds.${kind}`)}</option>)}
        </select>
      </label>
      {choice?.kind === "hours" ? (
        <label className={scheduleControl()}>
          <span>{say("every")}</span>
          <select className={formControl()} data-part="field/schedule-every" value={choice.every}
            onChange={(event) => choose({ ...choice, every: Number(event.currentTarget.value) })}>
            {INTERVALS.map((every) => <option key={every} value={every}>{say("everyHours", { count: every })}</option>)}
          </select>
        </label>
      ) : null}
      {choice?.kind === "week" ? (
        <label className={scheduleControl()}>
          <span>{say("weekday")}</span>
          <select className={formControl()} data-part="field/schedule-weekday" value={choice.weekday}
            onChange={(event) => choose({ ...choice, weekday: Number(event.currentTarget.value) })}>
            {WEEKDAYS.map((day) => <option key={day} value={day}>{t(`settingValue.days.${day}`)}</option>)}
          </select>
        </label>
      ) : null}
      {choice === null ? (
        <label className={scheduleControl()}>
          <span>{say("code")}</span>
          <input className={fieldInput({ mono: true })} data-part="field/input" data-field={id} type="text" value={code}
            autoCapitalize="off" autoCorrect="off" autoComplete="off" spellCheck={false}
            onChange={(event) => { dropRefusal(); setCode(event.currentTarget.value); }} onKeyDown={onKeyDown} {...control} />
          <span className={fieldUnit({ sentence: true })}>{t("settings.field.scheduleFormat")}</span>
        </label>
      ) : (
        <>
          <label className={scheduleControl()}>
            <span>{say(choice.kind === "hours" ? "from" : "at")}</span>
            <input className={formControl()} data-part="field/schedule-time" type="time" value={choice.time}
              onChange={(event) => choose({ ...choice, time: event.currentTarget.value })} onKeyDown={onKeyDown} {...control} />
          </label>
          <input type="hidden" data-part="field/input" data-field={id} value={code} readOnly />
        </>
      )}
      <p className={scheduleMeaning()} data-part="field/schedule-meaning" aria-live="polite">{meaning}</p>
      <FieldRefusal refusal={refusal} />
    </div>
  );
}
