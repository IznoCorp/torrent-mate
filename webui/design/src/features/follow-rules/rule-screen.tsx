// One rule: what it proposes and the answers to it, what it already asked for, and its settings.
//
// NOTHING LEAVES WITHOUT ITS FIGURES: « Tout demander » says how many titles and about what they weigh, and asks before
// it does. What a rule may ask for BY ITSELF is a switch of its own, off until its person turns it on (§ 18).
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { stampOf } from "../../lib/clock";
import { useEngineDrawing } from "../../lib/engine-drawing";
import type { FollowRule } from "../../lib/follow-rules";
import { bridge } from "../../lib/shell-doors";
import { Disclosure } from "../../ui/disclosure";
import { Icon } from "../../ui/icon";
import { SurfaceError, Reading } from "../../ui/state-surfaces";
import { Switch } from "../../ui/switch";
import {
  actionButton, backAction, body, emptyNote, factName, fieldError, foldedCards, formControl, formField, guidance, screen,
  screenBar, scrollport, section, sectionTitle,
} from "../../ui/variants";
import { MatchCard } from "./match-card";
import { ruleMatchesQuery, type Kinds, type RuleMatch, type RuleMatches } from "./queries";
import { isSaving, requestingOf, useRequesting } from "./requesting";
import { changeRule, foundDeleted, settleDeletion, wasSaidDeleted } from "./rule-acts";
import { estimateLine, filmsOnly, FIRST_WEEKLY_BOUND, kindsLabel, partRead, ruleLine, WEEKLY_BOUNDS, yearTyped } from "./rule-words";
import { ruleGroup, ruleSummary, ruleSwitchRow } from "./variants";
import { onceAGesture } from "../../lib/one-gesture";

const KINDS: readonly Kinds[] = ["both", "movie", "show"];

/**
 * One rule's screen.
 *
 * @returns The screen.
 */
export function RuleScreen(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const ruleId = Number(useParams({ from: "/acquisition/rules/$ruleId" }).ruleId);
  const { data, isError, error, refetch } = useQuery(ruleMatchesQuery(ruleId));
  // A DELETION WHOSE ANSWER WAS LOST, FOUND DONE BY THIS READ: the screen closes, and says no failure while it does.
  const [saidBefore] = useState(() => wasSaidDeleted(ruleId));
  const closing = isError && !saidBefore && foundDeleted(ruleId, error);
  useEffect(() => { if (closing) settleDeletion(ruleId, error); }, [closing, ruleId, error]);
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key={`rule:${ruleId}`}
      aria-label={data?.rule.label ?? t("screens.rules.one")}>
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.rules.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          {data !== undefined ? <Rule read={data} />
            : isError && !closing ? <SurfaceError subject={t("screens.rules.subjectOne")} failure={error} onRetry={() => void refetch()} />
              : <Reading count={3} />}
        </div>
      </div>
    </section>
  );
}

/**
 * A rule read: its heading, its proposals, its answered titles, its settings.
 *
 * @param props.read The rule and its titles.
 * @returns The blocks.
 */
function Rule({ read }: { read: RuleMatches }): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const { rule, matches, estimate } = read;
  useRequesting();
  const asking = requestingOf(rule.id);
  const of = (state: RuleMatch["state"]) => matches.filter((one) => one.state === state);
  const proposed = of("proposed");
  const cut = partRead(rule.criterion, rule.read, rule.total);
  return (
    <>
      <div className={ruleGroup()}>
        <h1 className={factName()}>{rule.label}</h1>
        <p className={guidance()} data-part="rule/line">{ruleLine(rule)}</p>
        <p className={guidance()} data-part="rule/read">
          {rule.matchedAt === null ? t("screens.rules.neverRead") : t("screens.rules.readAt", { when: stampOf(rule.matchedAt) })}
          {/* NEVER A SILENT CUT (§ 8): the catalogue counts more than what was read. */}
          {cut === null ? null : ` ${cut}`}
        </p>
      </div>
      {rule.failure === null ? null : (
        <SurfaceError tone="warning" part="rule/failure">{t(`screens.rules.failure.${rule.failure}`)}</SurfaceError>
      )}
      {rule.possessionUnknown ? (
        <SurfaceError tone="warning" part="rule/possession">{t("screens.rules.possessionUnknown")}</SurfaceError>
      ) : null}
      {rule.unread === 0 ? null : (
        <SurfaceError tone="warning" part="rule/unread">{t("screens.rules.unread", { count: rule.unread })}</SurfaceError>
      )}
      {proposed.length === 0 ? rule.unread > 0 ? null : (
        <div className={emptyNote()} data-part="empty-state">
          <b>{t("screens.rules.nothingProposed")}</b>
          {t(rule.paused ? "screens.rules.nothingProposedPaused" : "screens.rules.nothingProposedBody")}
        </div>
      ) : (
        <>
          <div className={ruleSummary()} data-part="rule/summary">
            <b>{t("screens.rules.proposals", { count: proposed.length })}</b>
            <span>{estimateLine(estimate)}</span>
            <button className={actionButton({ kind: "cardFoot", tone: "solid" })} data-part="rule/request-all"
              data-rule-request-all={rule.id} disabled={asking !== undefined} aria-busy={asking !== undefined}>
              {asking === undefined ? t("screens.rules.requestAll", { count: proposed.length })
                : t("screens.rules.requesting", { done: asking.done, total: asking.total })}
            </button>
          </div>
          <div className={section()} data-part="section" data-rule-section="proposed">
            {proposed.map((one) => <MatchCard key={one.id} match={one} ruleId={rule.id} asking={asking !== undefined} />)}
          </div>
        </>
      )}
      <Answered label={t("screens.rules.requested")} name="requested" matches={of("requested")} ruleId={rule.id} />
      <Answered label={t("screens.rules.held")} name="held" matches={of("held")} ruleId={rule.id} />
      <Answered label={t("screens.rules.refused")} name="refused" matches={of("refused")} ruleId={rule.id} />
      {rights.holds("acquisition.follow") ? <Settings key={`${rule.sinceYear}`} rule={rule} /> : null}
    </>
  );
}

/**
 * The titles already answered one way, folded.
 *
 * @param props.label What they are.
 * @param props.name The fold's name.
 * @param props.matches The titles.
 * @param props.ruleId The rule.
 * @returns The fold, or nothing when there is none.
 */
function Answered({ label, name, matches, ruleId }: {
  label: string;
  name: string;
  matches: RuleMatch[];
  ruleId: number;
}): ReactNode {
  if (matches.length === 0) return null;
  return (
    <section className={section()} data-part={`rule/${name}`}>
      <Disclosure summary={<span className={sectionTitle()}>{label} · {matches.length}</span>}>
        <div className={foldedCards()}>
          {matches.map((one) => <MatchCard key={one.id} match={one} ruleId={ruleId} />)}
        </div>
      </Disclosure>
    </section>
  );
}

/**
 * What may be changed of a rule. Each control writes at its own gesture; what it matches on is the rule itself.
 *
 * @param props.rule The rule.
 * @returns The settings.
 */
function Settings({ rule }: { rule: FollowRule }): ReactElement {
  const { t } = useTranslation();
  const [year, setYear] = useState(rule.sinceYear === null ? "" : String(rule.sinceYear));
  useRequesting();
  // FROM OUTSIDE THESE CONTROLS: a year drawn at its gesture makes them anew, and they stay held until the answer.
  const saving = isSaving(rule.id);
  const typed = yearTyped(year);
  /** Writes one change, its controls held until the server answered. */
  const change = (patch: Parameters<typeof changeRule>[1]) =>
    void onceAGesture(`rule:${rule.id}|${JSON.stringify(patch)}`, () => changeRule(rule, patch));
  const automatic = rule.autoPerWeek !== null;
  return (
    <section className={ruleGroup()} data-part="rule/settings" aria-busy={saving}>
      <h2 className={sectionTitle()}>{t("screens.rules.settings")}</h2>
      <div className={ruleSwitchRow()}>
        <span>{t("screens.rules.pause")}</span>
        <Switch checked={rule.paused} label={t("screens.rules.pause")} data-part="rule/pause" disabled={saving}
          onClick={() => change({ paused: !rule.paused })} />
      </div>
      <div className={ruleSwitchRow()}>
        <span>{t("screens.rules.automatic")}</span>
        <Switch checked={automatic} label={t("screens.rules.automatic")} data-part="rule/automatic" disabled={saving}
          onClick={() => change({ autoPerWeek: automatic ? null : FIRST_WEEKLY_BOUND })} />
      </div>
      <p className={guidance()}>{t("screens.rules.automaticHint")}</p>
      {automatic ? (
        <>
          <WeeklyBound value={rule.autoPerWeek ?? 1} disabled={saving} onChange={(autoPerWeek) => change({ autoPerWeek })} />
          <p className={guidance()} data-part="rule/this-week">
            {t("screens.rules.thisWeek", { count: rule.automaticThisWeek, bound: rule.autoPerWeek })}
          </p>
        </>
      ) : null}
      {filmsOnly(rule.criterion) ? null : (
        <div className={formField()}>
          <label htmlFor="rule-kinds">{t("screens.rules.kindsLabel")}</label>
          <select id="rule-kinds" className={formControl()} data-part="rule/kinds" value={rule.kinds} disabled={saving}
            onChange={(event) => change({ kinds: event.currentTarget.value as Kinds })}>
            {KINDS.map((kinds) => <option key={kinds} value={kinds}>{kindsLabel(kinds)}</option>)}
          </select>
        </div>
      )}
      <form className={formField()} data-unsent={typed === rule.sinceYear ? undefined : ""} noValidate onSubmit={(event) => {
        event.preventDefault();
        if (typed !== undefined && typed !== rule.sinceYear && !saving) change({ sinceYear: typed });
      }}>
        <label htmlFor="rule-year">{t("screens.rules.yearLabel")}</label>
        <input id="rule-year" className={formControl({ invalid: typed === undefined })} data-part="rule/year" inputMode="numeric"
          maxLength={4} value={year} disabled={saving} aria-invalid={typed === undefined}
          onChange={(event) => setYear(event.currentTarget.value)} />
        {typed === undefined ? <p className={fieldError()} role="alert">{t("screens.rules.yearInvalid")}</p> : null}
        {typed !== undefined && typed !== rule.sinceYear ? (
          <button type="submit" className={actionButton({ kind: "cardFoot" })} data-part="rule/year-save" disabled={saving}>
            {t(saving ? "screens.rules.saving" : "screens.rules.yearSave")}
          </button>
        ) : null}
      </form>
      <button className={actionButton({ kind: "panelAction", tone: "danger" })} data-part="rule/delete" data-rule-delete={rule.id}>
        {t("screens.rules.delete")}
      </button>
    </section>
  );
}

/**
 * How many places a week a rule may take by itself, and what takes one.
 *
 * @param props.value The bound.
 * @param props.disabled Whether it is being written.
 * @param props.onChange What a choice does.
 * @returns The field.
 */
export function WeeklyBound({ value, disabled, onChange }: {
  value: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}): ReactElement {
  const { t } = useTranslation();
  const bounds = [...new Set<number>([...WEEKLY_BOUNDS, value])].sort((one, other) => one - other);
  return (
    <div className={formField()}>
      <label htmlFor="rule-weekly">{t("screens.rules.weekly")}</label>
      <select id="rule-weekly" className={formControl()} data-part="rule/weekly" value={value} disabled={disabled}
        onChange={(event) => onChange(Number(event.currentTarget.value))}>
        {bounds.map((bound) => <option key={bound} value={bound}>{t("screens.rules.perWeek", { count: bound })}</option>)}
      </select>
      <p className={guidance()} data-part="rule/unit">{t("screens.rules.unit")}</p>
    </div>
  );
}
