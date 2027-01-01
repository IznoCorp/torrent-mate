// « Classement des releases » — the ranking editor, under the settings page.
//
// IT LISTS WHAT `ranking.json5` HOLDS, read through the file's own operation —
// never a list of criteria written here: each criterion's field, its weight,
// and either its score per value or its thresholds, in the file's order.
//
// A WEIGHT IS TYPED AND SAVED through the file's own write, the one every
// setting rides, carrying the digest the read answered: a file that moved
// under the editor takes nothing, and says so in the settings' own words.
//
// THE LIST IS WRITTEN WHOLE, so while the outbox holds a write of it the screen
// stands on that one, not on the file's: composed over the file, the next save
// would undo what was held, even after the screen was left.
//
// THE VERSION THE FIRST WEIGHT WAS TYPED ON is pinned with the settings' own
// pins, so the save compares against it — a file that moved meanwhile is a
// conflict even once read again — and a write this interface made over it
// renews it like any other.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useEffect, useRef, useState, type ReactElement } from "react";
import { Icon } from "../../ui/icon";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { bridge, toast } from "../../lib/shell-doors";
import { HELD, isRequestFailure, read, useHeldEdit } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { useDraftSaid, useScreenDraft } from "../../lib/screen-draft";
import type { Schemas } from "../../lib/contract-schemas";
import { thresholdInWords } from "../../lib/setting-words";
import {
  actionButton, backAction, body, factDetail, factList, factName, factRow, factRowBody, loadError, loadErrorAction,
  ruleNote, screen, screenBar, scrollport,
} from "../../ui/variants";
import { configurationStatusQuery, writeConfigurationFile } from "./queries";
import { rankingCriterion, readAgainAction, weightField, weightInput } from "./variants";
import { RankingPreview, type RankingFileBlock } from "./ranking-preview";
import { SETTINGS_STATE } from "./state";
import { changedWeight, rankingFileQuery, reloadRanking, weightBaseKey, type TypedByCriterion } from "./ranking-reload";
import { onceAGesture } from "../../lib/one-gesture";
import { RANKING_FILE_KEY, TRACKERS_KEY } from "../../lib/query-keys";

type Criterion = Schemas["RankingCriterion"];

/**
 * The ranking the file holds.
 *
 * @returns The query, its answer the file's criteria in order.
 */
function useRankingFile() {
  return useQuery(rankingFileQuery);
}

/**
 * What a criterion scores, in words: its score per value, or its thresholds.
 *
 * @param criterion The criterion.
 * @param trackers The configured trackers' names; undefined while unread, and every name is then said.
 * @param t The interface's words.
 * @returns The line, in the file's order.
 */
function scoring(
  criterion: Criterion, trackers: ReadonlySet<string> | undefined, t: (key: string, values: Record<string, unknown>) => string,
): string {
  if (criterion.values) {
    // A TRACKER TAKEN OUT KEEPS ITS SCORE IN THE FILE, where it waits for its return, and scores nothing: it is not said.
    const counted = ([value]: [string, number]) => criterion.field !== TRACKER_CRITERION || trackers === undefined || trackers.has(value);
    return Object.entries(criterion.values).filter(counted).map(([value, score]) => `${value} ${score}`).join(" · ");
  }
  return (criterion.thresholds ?? [])
    .map((threshold) => t("screens.ranking.threshold", { at: thresholdInWords(threshold.at), score: threshold.score })).join(" · ");
}

/** The criterion whose values are trackers' names. */
const TRACKER_CRITERION = "provider";

/**
 * The criterion a file written before 2026-12-30 still holds: the size gives no point any more. It is not listed, and the
 * next save leaves it out of the file.
 */
const SIZE_CRITERION = "size";

/**
 * The names of the configured trackers.
 *
 * @returns The names, undefined while they are not read.
 */
function useConfiguredTrackers(): ReadonlySet<string> | undefined {
  const { data } = useQuery({
    queryKey: TRACKERS_KEY,
    queryFn: async () => read<Schemas["Tracker"][]>(TRACKERS_KEY[0]),
  });
  return data === undefined ? undefined : new Set(data.map((tracker) => tracker.name));
}

/**
 * The criteria that give points.
 *
 * @param criteria The file's criteria.
 * @returns Them, the size left out.
 */
function scored(criteria: readonly Criterion[]): Criterion[] {
  return criteria.filter((criterion) => criterion.field !== SIZE_CRITERION);
}

/** Nothing typed: the file's own weights are drawn. */
const UNTYPED: TypedByCriterion = {};

/** Where the editor is drawn. */
const ADDRESS = "/settings/ranking";

/**
 * Whether a typed weight is one the file can hold: a number, nothing else.
 *
 * @param typed What was typed.
 * @returns True when it reads as a finite number.
 */
function isWeight(typed: string): boolean {
  return typed.trim() !== "" && Number.isFinite(Number(typed));
}

/**
 * The file's values with the typed weights in place, every other key as read.
 *
 * @param values The file's values, as the read answered them.
 * @param typed The typed weights.
 * @returns What the save writes.
 */
function withTyped(values: Record<string, unknown>, typed: TypedByCriterion): Record<string, unknown> {
  const ranking = values.ranking as { criteria?: Criterion[] } | undefined;
  const criteria = scored(ranking?.criteria ?? []).map((criterion) =>
    criterion.field in typed ? { ...criterion, weight: Number(typed[criterion.field]) } : criterion);
  return { ...values, ranking: { ...ranking, criteria } };
}

/**
 * The ranking editor's screen.
 *
 * @returns The screen, its criteria as the file holds them.
 */
export function RankingScreen(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const { data: file, isPending, isError, error } = useRankingFile();
  const trackers = useConfiguredTrackers();
  const client = useQueryClient();
  // WHAT IS TYPED outlives the screen (`lib/screen-draft.ts`): « Retour » asks what becomes of it.
  const [typed, setTyped] = useScreenDraft(ADDRESS, UNTYPED);
  const nowTyped = useRef(typed);
  useEffect(() => { nowTyped.current = typed; });
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);
  // THE VERSION A SAVE WOULD CARRY: the one the weights were typed on, else the one read.
  const over = (Object.keys(typed).length > 0 && file !== undefined ? SETTINGS_STATE.digests.get(file.name) : undefined)
    ?? file?.digest ?? "";
  const held = useHeldEdit(file?.name, "ranking.criteria", over) as Criterion[] | undefined;
  const ranking = (file?.values as { ranking?: { criteria?: Criterion[] } } | undefined)?.ranking;
  const values = file === undefined || held === undefined ? file?.values
    : { ...file.values, ranking: { ...ranking, criteria: held } };
  const criteria = scored(held ?? ranking?.criteria ?? []);
  const saveOpen = Object.keys(typed).length > 0 && Object.values(typed).every(isWeight) && !saving;
  // A CRITERION IS NAMED IN WORDS; one nobody worded keeps its key.
  const criterionName = (field: string) => t(`screens.ranking.criteria.${field}`, { defaultValue: field });
  // THE PREVIEW SCORES WHAT IS TYPED, as far as it reads as a weight: a field
  // half-typed keeps the file's own until it does.
  const previewBlock = values === undefined ? undefined : withTyped(values,
    Object.fromEntries(Object.entries(typed).filter(([, value]) => isWeight(value)))).ranking as RankingFileBlock;

  // THE SAVE ASKS THE LAYER and draws what it answers. A write the outbox held
  // has not landed, so it keeps the edits and says it waits; a conflict keeps
  // them too — the operator's work is not thrown away on top of the surprise.
  // A REFUSAL lets the button go and SAYS it, the edits kept: « Enregistrement… »
  // never outlives the write it names.
  const write = async (): Promise<boolean> => {
    if (file === undefined || values === undefined || !Object.values(typed).every(isWeight)) return false;
    setSaving(true);
    let answered: Awaited<ReturnType<typeof writeConfigurationFile>>;
    try {
      // ONE EDIT, THE LIST OF CRITERIA, under the key the settings serve it by.
      answered = await writeConfigurationFile(
        file.name,
        { "ranking.criteria": (withTyped(values, typed).ranking as { criteria: Criterion[] }).criteria },
        SETTINGS_STATE.digests.get(file.name) ?? file.digest,
      );
    } catch (failure) {
      // A REFUSAL OF THE VALUES is said by its code, a server that broke down as such; anything else by the
      // screen's own words.
      toast?.show({
        message: isRequestFailure(failure) ? refusalWords(failure, "screens.ranking.saveRefused")
          : t("screens.ranking.saveRefused"),
      });
      return false;
    } finally {
      setSaving(false);
    }
    // A HELD WRITE IS SAID, as the save bar says it: it has not left.
    if (answered === HELD) {
      toast?.show({ message: t("panels.setting.heldToast", { files: file.name }) });
      return true;
    }
    if (answered === undefined) return false;
    if (answered.conflict) {
      setConflict(true);
      return false;
    }
    // A WEIGHT RETYPED MEANWHILE is now typed over the one just written: never another writer's.
    for (const [field, value] of Object.entries(typed)) SETTINGS_STATE.bases.set(weightBaseKey(file.name, field), Number(value));
    // ONLY WHAT WAS SENT LEAVES: a weight retyped while the write was under way waits.
    setTyped(Object.fromEntries(Object.entries(nowTyped.current).filter(([field, value]) => typed[field] !== value)));
    // SAID AT THE ANSWER: a page left while the file is read again took the sentence with it.
    toast?.show({ message: t("panels.setting.savedToast", { files: file.name }) });
    await client.invalidateQueries({ queryKey: RANKING_FILE_KEY });
    await client.invalidateQueries({ queryKey: configurationStatusQuery.queryKey });
    return true;
  };
  const save = useDraftSaid(ADDRESS, { nameKey: "screens.ranking.title", waiting: Object.keys(typed).length, save: write });
  // RE-READING after a conflict is the operator's decision, as in the settings, and keeps what was typed.
  const readAgain = async () => {
    const kept = await reloadRanking(client, nowTyped.current);
    if (kept === undefined) {
      toast?.show({ message: t("screens.settings.reloadFailed") });
      return;
    }
    setConflict(false);
    setTyped(kept);
  };
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key="ranking"
      aria-label={t("screens.ranking.title")}>
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.ranking.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          <h1 className={factName()}>{t("screens.ranking.title")}</h1>
          <p className={ruleNote()} data-part="ranking/lightest-first">{t("screens.ranking.lightestFirst")}</p>
          {/* THE READ IN FLIGHT, OR FAILED, IS SAID — never an empty list standing for either. */}
          {isPending ? <Skeletons count={4} shape="card" /> : null}
          {isError ? <SurfaceError subject={t("screens.ranking.errorSubject")} failure={error ?? undefined} /> : null}
          {conflict ? (
            <div className={loadError()} data-part="load-error">
              <b>{t("screens.settings.conflictLead")}</b>
              {t("screens.settings.conflictRest")}{" "}
              <button className={`${loadErrorAction()} ${readAgainAction()}`} data-part="ranking/read-again" onClick={() => void readAgain()}>
                {t("screens.ranking.conflictReload")}
              </button>
            </div>
          ) : null}
          {/* A SAVE STILL HELD IS SAID for as long as it waits, the screen entered again included. */}
          {held !== undefined && file !== undefined ? (
            <div data-part="ranking/held"><SurfaceError tone="info" part="notice">
              {t("panels.setting.heldToast", { files: file.name })}
            </SurfaceError></div>
          ) : null}
          <ol className={factList()} data-part="ranking/criteria">
            {criteria.map((criterion) => (
              <li key={criterion.field} className={`${factRow()} ${rankingCriterion()}`} data-part="ranking/criterion" data-field={criterion.field}>
                <span className={factRowBody()}>
                  <span className={factName()}>{criterionName(criterion.field)}</span>
                  <span className={factDetail()} data-part="ranking/scoring">{scoring(criterion, trackers, t)}</span>
                </span>
                {/* THE BOX SAYS WHAT IT HOLDS: « 4 » alone beside a criterion named nothing. */}
                <label className={weightField()}>
                  <span data-part="ranking/weight-label">{t("settings.structure.keys.weight")}</span>
                  <input className={weightInput()} data-part="ranking/weight" type="number" inputMode="decimal"
                    value={typed[criterion.field] ?? String(criterion.weight)}
                    aria-label={t("screens.ranking.weightLabel", { field: criterionName(criterion.field) })}
                    onChange={(event) => {
                      const value = event.currentTarget.value;
                      if (Object.keys(typed).length === 0 && file !== undefined) {
                        SETTINGS_STATE.digests.set(file.name, file.digest);
                      }
                      if (typed[criterion.field] === undefined && file !== undefined) {
                        SETTINGS_STATE.bases.set(weightBaseKey(file.name, criterion.field), criterion.weight);
                      }
                      setTyped({ ...typed, [criterion.field]: value });
                    }} />
                </label>
                {/* BOTH CHANGED IT: said before « Enregistrer » writes this person's over it. */}
                {file !== undefined && changedWeight(file.name, criterion, typed[criterion.field]) ? (
                  <p className={ruleNote()} data-part="ranking/in-place" role="status">
                    {t("screens.settings.inPlaceNow", { value: String(criterion.weight) })}
                  </p>
                ) : null}
                {/* A WEIGHT NOBODY CAN READ IS SAID WHERE IT IS TYPED: « Enregistrer » only stood greyed, with no word. */}
                {typed[criterion.field] === undefined || isWeight(typed[criterion.field]) ? null : (
                  <p className={ruleNote()} data-part="ranking/weight-refused" role="status">
                    {t("screens.ranking.weightRefused")}
                  </p>
                )}
              </li>
            ))}
          </ol>
          {criteria.length > 0 ? (
            <button className={actionButton({ kind: "panelAction", tone: "primary" })} data-part="ranking/save"
              disabled={!saveOpen} onClick={() => void onceAGesture(`save:${ADDRESS}`, save)}>
              {saving ? t("screens.ranking.saving") : t("screens.ranking.save")}
            </button>
          ) : null}
          {previewBlock !== undefined && criteria.length > 0 ? <RankingPreview block={previewBlock} /> : null}
        </div>
      </div>
    </section>
  );
}
