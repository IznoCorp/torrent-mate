// « Nouvelle règle » — a rule's creation page: what it matches on, what it covers, and what it would propose.
//
// THE PREVIEW IS THE POINT: how many titles, about what they weigh, and which. Creating asks for none of them, and the
// page says so beside its button, with what the rule will ask for by itself when it is allowed to.
//
// WHAT IS CREATED IS WHAT IS SHOWN: typing another name or other words takes the preview away, and its button with it.
//
// THE PROVIDER IS ASKED ON A VALIDATION, never at each letter: the name's search, then the titles.
import { useState, type ReactElement } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { RULES_ADDRESS, followRulesQuery, type FollowRule } from "../../lib/follow-rules";
import type { Schemas } from "../../lib/contract-schemas";
import { HELD, send } from "../../lib/query-client";
import { forgetDraft, useDraftSaid, useScreenDraft } from "../../lib/screen-draft";
import { screens, toast } from "../../lib/shell-doors";
import { CreationForm, CreationScreen, Field } from "../../ui/creation-form";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { Switch } from "../../ui/switch";
import {
  actionButton, emptyNote, foldedCards, formControl, guidance, option, optionLabel, optionList, optionMark, surfaceError,
} from "../../ui/variants";
import { MatchCard } from "./match-card";
import { PREVIEWS_KEY, rulePreviewQuery, ruleSubjectsQuery, type Criterion, type Kinds, type PreviewAsked } from "./queries";
import { creationFailure } from "./rule-acts";
import { WeeklyBound } from "./rule-screen";
import { CRITERIA, FIRST_WEEKLY_BOUND, estimateLine, filmsOnly, kindsLabel, partRead, yearTyped } from "./rule-words";
import { askRow, ruleGroup, ruleSummary, ruleSwitchRow } from "./variants";

/** The screen's address: what its draft is kept under. */
const ADDRESS = "/acquisition/rules/new";

/** The titles drawn at once; the others wait behind a button. */
const PREVIEWED = 12;

/** What the form holds unsent. */
type Draft = {
  criterion: Criterion;
  typed: string;
  /** What was typed, once validated: the name searched, the words or the id asked for. */
  asked: string;
  /** The studio, person or collection chosen. */
  subject: { value: string; name: string } | null;
  kinds: Kinds;
  year: string;
  weekly: number | null;
};
const EMPTY: Draft = { criterion: "studio", typed: "", asked: "", subject: null, kinds: "both", year: "", weekly: null };

const IMDB_ID = /tt\d{5,12}/;
/** The fewest letters a title's words, or a name, are asked with. */
const LEAST = { title: 3, name: 2 } as const;

/** Whether a criterion names something the provider lists: it is found by name, then chosen. */
const isNamed = (criterion: Criterion): boolean => criterion !== "title" && criterion !== "imdb";

/**
 * Reads what was typed for a criterion.
 *
 * @param criterion The criterion.
 * @param typed What was typed.
 * @returns What is asked, or null while it cannot be.
 */
export function askedOf(criterion: Criterion, typed: string): string | null {
  const text = typed.trim().replace(/\s+/g, " ");
  // A WHOLE ADDRESS IS READ TOO: what a phone shares of a title is its page's link.
  if (criterion === "imdb") return IMDB_ID.exec(text)?.[0] ?? null;
  const letters = text.replace(/[^\p{L}\p{N}]/gu, "").length;
  return letters >= (criterion === "title" ? LEAST.title : LEAST.name) ? text : null;
}

/**
 * What typing changes of the form: what was asked for and chosen no longer stands once the text says something else.
 *
 * @param draft The form.
 * @param typed What the field now holds.
 * @returns What changes.
 */
export function retyped(draft: Pick<Draft, "criterion" | "asked">, typed: string): Partial<Draft> {
  return askedOf(draft.criterion, typed) === draft.asked ? { typed } : { typed, asked: "", subject: null };
}

/**
 * The rule the form states: what its preview showed, and what it was allowed to ask for by itself.
 *
 * @param draft The form.
 * @param value What it matches.
 * @param kinds The kinds it covers.
 * @param sinceYear Its first year, null for all.
 * @returns The creation's body.
 */
export function statedRule(
  draft: Pick<Draft, "criterion" | "subject" | "weekly">, value: string, kinds: Kinds, sinceYear: number | null,
): Record<string, unknown> {
  return {
    criterion: draft.criterion, value, kinds, sinceYear, autoPerWeek: draft.weekly,
    ...(draft.subject === null ? {} : { label: draft.subject.name }),
  };
}

/**
 * What leaving the form would lose, as the frame asks it: « nothing was created yet ».
 *
 * NOT ASKED WHEN THAT IS FALSE, OR A GUESS: the account has the rule, or its creation's answer was lost. What is typed
 * is then kept, and drawn again when its reader comes back.
 *
 * @param typed What is typed.
 * @param existing The account's rule on it: null for none, undefined while it is not read.
 * @param unsure Whether the answer to its creation was lost.
 * @returns One when something would be lost, else none.
 */
export function unsentIn(typed: string, existing: number | null | undefined, unsure: boolean): number {
  return typed.trim() === "" || unsure || typeof existing === "number" ? 0 : 1;
}

/**
 * « Nouvelle règle »' screen.
 *
 * @returns The screen.
 */
export function RuleCreateScreen(): ReactElement {
  const { t } = useTranslation();
  return (
    <CreationScreen screenKey="rule-create" title={t("screens.rules.create.title")} back={t("screens.rules.back")}
      lead={t("screens.rules.create.lead")}>
      <RuleForm />
    </CreationScreen>
  );
}

/**
 * The rule's form, over what is typed in it.
 *
 * @returns The form.
 */
function RuleForm(): ReactElement {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [draft, setDraft] = useScreenDraft(ADDRESS, EMPTY);
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<{ words: string; known: boolean } | null>(null);
  const [whole, setWhole] = useState(false);

  const named = isNamed(draft.criterion);
  const year = yearTyped(draft.year);
  const value = named ? draft.subject?.value ?? null : draft.asked === "" ? null : draft.asked;
  const kinds: Kinds = filmsOnly(draft.criterion) ? "movie" : draft.kinds;
  const subjects = useQuery({
    ...ruleSubjectsQuery(draft.criterion, draft.asked), enabled: named && draft.asked !== "" && draft.subject === null,
  });
  const stated: PreviewAsked = { criterion: draft.criterion, value: value ?? "", kinds, sinceYear: year ?? null };
  const preview = useQuery({ ...rulePreviewQuery(stated), enabled: value !== null && year !== undefined });
  const read = value === null || year === undefined ? undefined : preview.data;
  const valid = read !== undefined && read.existingRuleId === null;
  useDraftSaid(ADDRESS, {
    nameKey: "screens.rules.create.title", waiting: unsentIn(draft.typed, read?.existingRuleId, refusal?.known === false),
  });
  const ready = askedOf(draft.criterion, draft.typed);

  /** Keeps what changed of the form, and forgets what the server refused of the one before. */
  function keep(change: Partial<Draft>): void {
    setDraft({ ...draft, ...change });
    setRefusal(null);
    setWhole(false);
  }

  /** Asks for what is typed: the name's search, or the titles. */
  function askTyped(): void {
    if (ready !== null) keep({ asked: ready, subject: null });
  }

  /** Creates the rule, then opens it. */
  async function create(): Promise<void> {
    if (value === null || year === undefined) return;
    setSending(true);
    setRefusal(null);
    try {
      const made = await send<FollowRule>("POST", RULES_ADDRESS, statedRule(draft, value, kinds, year));
      if (made === undefined || made === HELD) return;
      await client.refetchQueries({ queryKey: followRulesQuery.queryKey, exact: true });
      forgetDraft(ADDRESS);
      // ONLY WHILE IT IS THE PAGE DRAWN: a reader who left meanwhile is not taken anywhere. THE RULE TAKES THE FORM'S
      // PLACE: « Retour » leads to the list, never to a form already sent.
      if (location.pathname === ADDRESS) screens?.rule(made.id, true);
      client.setQueriesData<Schemas["RulePreview"]>({ queryKey: [PREVIEWS_KEY, draft.criterion, value] },
        (held) => (held === undefined ? held : { ...held, existingRuleId: made.id }));
      toast?.show({ message: t("verbs.rules.created", { label: made.label }) });
    } catch (failure) {
      setRefusal(await creationFailure(failure));
    } finally {
      setSending(false);
    }
  }

  const required = t("screens.accounts.required");
  const matches = read?.matches ?? [];
  const proposed = matches.filter((one) => one.state === "proposed").length;
  const cut = read === undefined ? null : partRead(draft.criterion, read.read, read.total);
  const outcome = read !== undefined && read.existingRuleId !== null ? t("screens.rules.create.exists")
    : draft.weekly === null ? t("screens.rules.create.asksNothing")
      : t("screens.rules.create.asksLater", { count: draft.weekly });
  return (
    <CreationForm onSubmit={() => void create()} valid={valid} sending={sending}
      act={t("screens.rules.create.go")} sendingAct={t("screens.rules.create.going")}>
      <Field name="criterion" label={t("screens.rules.create.criterion")} required requiredWords={required} error={null}
        hint={t(`screens.rules.create.hints.${draft.criterion}`)}>
        <select className={formControl()} id="creation-criterion" name="criterion" data-part="rule-create/criterion"
          value={draft.criterion}
          onChange={(event) => keep({ criterion: event.currentTarget.value as Criterion, typed: "", asked: "", subject: null })}>
          {CRITERIA.map((one) => <option key={one} value={one}>{t(`screens.rules.criteria.${one}`)}</option>)}
        </select>
      </Field>
      <Field name="typed" label={t(`screens.rules.create.typed.${draft.criterion}`)} required requiredWords={required} error={null}>
        <div className={askRow()}>
          <input className={formControl()} id="creation-typed" name="typed" data-part="rule-create/typed" autoComplete="off"
            autoCorrect="off" value={draft.typed} enterKeyHint="search"
            onChange={(event) => keep(retyped(draft, event.currentTarget.value))}
            onKeyDown={(event) => {
              // THE FIELD'S OWN ACT, never the form's: a creation is its button's alone.
              if (event.key !== "Enter") return;
              event.preventDefault();
              askTyped();
            }} />
          <button type="button" className={actionButton({ kind: "submit" })} data-part="rule-create/ask" disabled={ready === null}
            onClick={askTyped}>
            {t(named ? "screens.rules.create.find" : "screens.rules.create.see")}
          </button>
        </div>
      </Field>
      {named && draft.asked !== "" ? (
        draft.subject !== null ? (
          <div className={optionList()}>
            <button type="button" className={option()} role="radio" aria-checked data-part="rule-create/chosen"
              onClick={() => keep({ subject: null })}>
              <span className={optionMark()} />
              <span className={optionLabel({ wraps: true })}>{draft.subject.name}<small>{t("screens.rules.create.change")}</small></span>
            </button>
          </div>
        ) : subjects.isError ? (
          <SurfaceError subject={t("screens.add.searchSubject")} failure={subjects.error} onRetry={() => void subjects.refetch()} />
        ) : subjects.data === undefined ? <Reading count={2} />
          : subjects.data.length === 0 ? (
            <div className={emptyNote()} data-part="empty-state">
              <b>{t("screens.add.noResultTitle", { query: draft.asked })}</b>
              {t("screens.rules.create.noSubject")}
            </div>
          ) : (
            <div className={optionList()} role="radiogroup" aria-label={t("screens.rules.create.choose")}>
              {subjects.data.map((one) => (
                <button key={one.value} type="button" className={option()} role="radio" aria-checked={false}
                  data-part="rule-create/subject" onClick={() => keep({ subject: { value: one.value, name: one.name } })}>
                  <span className={optionMark()} />
                  <span className={optionLabel({ wraps: true })}>{one.name}{one.detail === "" ? null : <small>{one.detail}</small>}</span>
                </button>
              ))}
            </div>
          )
      ) : null}
      {filmsOnly(draft.criterion) ? null : (
        <Field name="kinds" label={t("screens.rules.kindsLabel")} required={false} requiredWords={required} error={null}>
          <select className={formControl()} id="creation-kinds" name="kinds" data-part="rule-create/kinds" value={draft.kinds}
            onChange={(event) => keep({ kinds: event.currentTarget.value as Kinds })}>
            {(["both", "movie", "show"] as const).map((one) => <option key={one} value={one}>{kindsLabel(one)}</option>)}
          </select>
        </Field>
      )}
      <Field name="year" label={t("screens.rules.yearLabel")} required={false} requiredWords={required}
        error={year === undefined ? t("screens.rules.yearInvalid") : null} hint={t("screens.rules.create.yearHint")}>
        <input className={formControl({ invalid: year === undefined })} id="creation-year" name="year" inputMode="numeric"
          maxLength={4} autoComplete="off" data-part="rule-create/year" value={draft.year} aria-invalid={year === undefined}
          onChange={(event) => keep({ year: event.currentTarget.value })} />
      </Field>
      <div className={ruleGroup()}>
        <div className={ruleSwitchRow()}>
          <span>{t("screens.rules.automatic")}</span>
          <Switch checked={draft.weekly !== null} label={t("screens.rules.automatic")} data-part="rule-create/automatic"
            onClick={() => keep({ weekly: draft.weekly === null ? FIRST_WEEKLY_BOUND : null })} />
        </div>
        <p className={guidance()}>{t("screens.rules.automaticHint")}</p>
        {draft.weekly === null ? null : <WeeklyBound value={draft.weekly} onChange={(weekly) => keep({ weekly })} />}
      </div>
      {value === null || year === undefined ? null : preview.isError ? (
        <SurfaceError subject={t("screens.rules.create.previewSubject")} failure={preview.error} onRetry={() => void preview.refetch()} />
      ) : read === undefined ? <Reading count={3} /> : (
        <div className={ruleGroup()} data-part="rule-create/preview">
          <div className={ruleSummary()} role="status">
            {/* NOTHING FOUND AND NOTHING READ ARE TWO THINGS (§ 8). */}
            {proposed === 0 && read.unread > 0 ? null
              : <b>{proposed === 0 ? t("screens.rules.create.noneNow") : t("screens.rules.proposals", { count: proposed })}</b>}
            {proposed === 0 ? null : <span>{estimateLine(read.estimate)}</span>}
            {matches.length > proposed ? <span>{t("screens.rules.create.answered", { count: matches.length - proposed })}</span> : null}
            {read.unread === 0 ? null : (
              <span data-part="rule-create/unread">{t("screens.rules.create.unread", { count: read.unread })}</span>
            )}
            {cut === null ? null : <span>{cut}</span>}
            {read.possessionUnknown ? <span>{t("screens.rules.possessionUnknown")}</span> : null}
            <span data-part="rule-create/outcome">{outcome}</span>
          </div>
          <div className={foldedCards()}>
            {(whole ? matches : matches.slice(0, PREVIEWED)).map((one) => <MatchCard key={one.id} match={one} />)}
          </div>
          {whole || matches.length <= PREVIEWED ? null : (
            <button type="button" className={actionButton({ kind: "cardFoot" })} data-part="rule-create/whole" onClick={() => setWhole(true)}>
              {t("screens.rules.create.whole", { count: matches.length })}
            </button>
          )}
        </div>
      )}
      {refusal === null ? null : (
        <p className={surfaceError({ tone: "danger" })} role="alert" data-part="rule-create/refusal">{refusal.words}</p>
      )}
    </CreationForm>
  );
}
