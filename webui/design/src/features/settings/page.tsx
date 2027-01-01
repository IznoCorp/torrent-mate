// design/src/features/settings/page.tsx
// The third migrated PAGE, and the largest data surface in the prototype:
// legacy `viewReglages()` / `vueRubrique()` / `vueSecrets()` /
// `chercheReglagesHTML()` / `ligneReglageHTML()` (`refonte.html@60530dbd8`) reborn as a
// final component. Markup is TRANSPLANTED, not translated.
//
// ONE NAVIGATES BY WHAT ONE WANTS TO CHANGE, NEVER BY FILE. The engine keeps
// nineteen JSON5 files; knowing which one holds the minimum free disk space
// before an ingest is knowledge of the code, not of the library. Each setting
// says where it comes from — that is what reading a log needs — but that is not
// the map.
//
// `SETTINGS_STATE` STAYS THE SOURCE, and this component never replaces it. The
// document-level delegation writes it (`data-setting`,
// `data-qsettings`, `data-secret`, `data-save`, `data-restart`) and then
// calls `render()`, whose first act is `store?.toucher()` — so subscribing to
// the store's `version` is what re-reads the mutated object here. Two reasons it
// must stay there and not become React state: the edits are PENDING data the
// legacy save path owns, and R60 reads `SETTINGS_STATE.modifs` directly in five holds.
// Making it React-owned would leave those holds with nothing to read.
//
// The labels come from `settings-labels.ts` — the ONE implementation, shared
// with the panel that edits a setting, so a curated label cannot read one way
// on a row and another way above it. The detector that records a path segment
// nobody named moved there with the naming: it is part of naming a subject,
// not a diagnostic beside it.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Fragment } from "react";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { Icon } from "../../ui/icon";
import { TopicRow } from "../../ui/topic-row";
import { Chip } from "../../ui/chip";
import { type Secret, type Setting, type SettingsTopic } from "../../features/settings/types";
import { SETTINGS_STATE, fileName, savedRefusal } from "./state";
import { store, useStoreContent } from "../../lib/store-access";
import { useSecrets, useSettings } from "./queries";
import { saidWithUnit, settingLabel, settingNote, settingSaid } from "../../features/settings/labels";
import { backAction, emptyNote, factsPanel, qualityHint, searchClear, searchField, searchInput, sectionHeading } from "../../ui/variants";
import { SettingsBanners } from "./banners";
import { changedElsewhere } from "./pending-edits";
import { flattenSettings, settingIdentifier, valueShown } from "./catalog";
import { saveWaitsWith, useWaitingSaves } from "./held-save";
import { missingKeyOf, refusingProvider, refusingSecret } from "./provider-keys";
import { askedAt, sourceName, useRecommendationSources, type RecommendationSource } from "../../lib/recommendation-sources";
import { stoppedByMaster } from "./job-master";
import { cannotRunNote, keyRefusedNote, settingsRow } from "./variants";
import { guidance } from "../../ui/variants/layout";
import { Breakable } from "../../ui/breakable";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { saysSomething, searched } from "../../lib/title-search";
import { KEY_BREAKS, VALUE_BREAKS } from "./breaks";
import { Markup, emptyNoteMarkup } from "../../ui/markup";
import { bridge } from "../../lib/shell-doors";
import { showBeside } from "../../lib/beside";
import { SplitView } from "../../ui/split-view";

/**
 * The value a setting's row says: what the setting holds — a pending edit first — in the interface's words, with its
 * unit. ONE WRITER for the row and the search, so the search finds what the row shows.
 *
 * @param setting The setting.
 * @returns The row's value.
 */
function rowValue(setting: Setting): string {
  const shown = valueShown(setting, SETTINGS_STATE.modifs);
  return saidWithUnit(setting, shown, settingSaid(setting, shown));
}

// The pending-edit marker and the row's own identity live on the same element:
// the row IS the control the delegation reads.
function SettingRow({
  setting,
  withFile,
  lacks,
  refused,
  stopped,
}: {
  setting: Setting;
  withFile?: boolean;
  /** The key of a secret the setting's provider needs and does not have, when it does not. */
  lacks?: string | null;
  /** The recommendation source the setting's provider is, when its last refresh refused our key (row 916). */
  refused?: RecommendationSource;
  /** Whether the setting shows a scheduled job as running while the schedules are stopped as a whole. */
  stopped?: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const identity = settingIdentifier(setting);
  const edited = SETTINGS_STATE.modifs.has(identity);
  // B-090. The row said the value the CONTRACT carried — the engine's own
  // French summary, which no control could edit and which had lost the fourth
  // element of a four-element list. It says the value the setting HOLDS now, in
  // the interface's own words. A pending edit still wins: what the operator has
  // typed is what they must see, said the same way.
  const said = rowValue(setting);
  const notSaved = savedRefusal(identity);
  // `withFile` is false when a group header already names the file: repeating it
  // there prints the file twice on one line and wraps the origin onto two.
  return (
    <button
      className={settingsRow({ modified: edited })}
      data-edited={edited || undefined}
      data-part="setting/row"
      data-setting={identity}
    >
      <span className="rl" data-part="setting/label">
        {settingLabel(setting)}{" "}
        <span className="rf" data-part="setting/origin">
          {withFile ? `${fileName(setting.file)} · ` : null}
          <Breakable text={setting.key} at={KEY_BREAKS} />
        </span>
        {/* SAVED, AND STILL ON THIS DEVICE: the value drawn is not the file's yet. */}
        {saveWaitsWith(identity) ? (
          <span className={cannotRunNote()} data-part="setting/waiting">{t("screens.settings.waitingToLeave")}</span>
        ) : null}
        {/* BOTH CHANGED IT: the value drawn is this person's, the one now in place is said beside it. */}
        {changedElsewhere().some((one) => settingIdentifier(one) === identity) ? (
          <span className={keyRefusedNote()} data-part="setting/in-place">
            {t("screens.settings.inPlaceNow", {
              value: saidWithUnit(setting, setting.raw, settingSaid(setting, setting.raw, true)),
            })}
          </span>
        ) : null}
        {/* THE LAST SAVE DID NOT TAKE IT: said here too, the page's own notice standing far above the row. */}
        {notSaved === null ? null : (
          <span className={keyRefusedNote()} data-part="setting/not-saved">{notSaved}</span>
        )}
        {/* DOIT-2: a provider shown enabled that cannot run says so, and why. */}
        {lacks ? (
          <span className={cannotRunNote()} data-part="setting/cannot-run">
            {t("screens.settings.cannotRun", { secret: t(`settings.secrets.${lacks}`, { defaultValue: lacks }) })}
          </span>
        ) : null}
        {/* A PROVIDER THAT REFUSES OUR KEY says so, from the server's fact (row 916). */}
        {refused ? (
          <span className={keyRefusedNote()} data-part="setting/key-refused">
            {t("screens.settings.keyRefused", { provider: sourceName(refused), time: askedAt(refused) })}
          </span>
        ) : null}
        {/* DOIT-2 AGAIN: a job shown « actif » under schedules stopped as a whole says it does not run. */}
        {stopped ? (
          <span className={cannotRunNote()} data-part="setting/stopped-by-master">
            {t("screens.settings.stoppedByMaster")}
          </span>
        ) : null}
      </span>
      <span className="rv" data-part="setting/value"><Breakable text={said} at={VALUE_BREAKS} /></span>
    </button>
  );
}

/**
 * One secret's row: its name, its key, and whether it is set — never its value.
 *
 * Drawn by the secrets rubric and by the search, which reads the secrets beside the settings.
 */
function SecretRow({ secret, sources }: { secret: Secret; sources: RecommendationSource[] }): ReactElement {
  const { t } = useTranslation();
  return (
    <button className={settingsRow()} data-part="setting/row" data-secret={secret.key}>
      <span className="rl" data-part="setting/label">
        {t(`settings.secrets.${secret.key}`, { defaultValue: secret.key })}{" "}
        <span className="rf" data-part="setting/origin">{secret.key}</span>
      </span>
      <span className="rv" data-part="setting/value">
        {/* A KEY THE SOURCE REFUSES is not « définie » alone: the server says the last refresh was refused (row 916). */}
        {secret.defined && refusingSecret(secret.key, sources) ? (
          <Chip tone="danger" label={t("screens.settings.secretRefused")} />
        ) : (
          <Chip
            tone={secret.defined ? "success" : "warning"}
            label={secret.defined ? t("screens.settings.secretSet") : t("screens.settings.secretUnset")}
          />
        )}
      </span>
    </button>
  );
}

function SearchField(): ReactElement {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  return (
    <div className={`${searchField()} mb-6`}>
      <Icon paths={icons.search} />
      <input
        className={searchInput()}
        // UNCONTROLLED, NOT KEYED, with its own native `input` handler — the
        // arrangement `#libq` and `#follq` have. It was keyed by the query and
        // listened to nothing, so typing filtered nothing and only the clear
        // cross ever ran the search (B-608, C1's reader, 2026-09-30).
        id="qsettings"
        type="search"
        // A SEARCH IS NOT A SENTENCE (B-690): no capital, no correction of a title.
        autoCapitalize="off"
        autoCorrect="off"
        placeholder={t("screens.settings.searchPlaceholder")}
        defaultValue={SETTINGS_STATE.q}
        autoComplete="off"
        ref={(element) => {
          if (!element) return;
          // What changes the query from OUTSIDE — the clear cross — reaches the
          // field, and only when the two differ, so nothing touches it mid-word.
          if (element.value !== SETTINGS_STATE.q) element.value = SETTINGS_STATE.q;
          const commit = () => {
            SETTINGS_STATE.q = element.value;
            store.touch();
          };
          element.addEventListener("input", commit);
          return () => element.removeEventListener("input", commit);
        }}
      />
      {SETTINGS_STATE.q ? (
        <button
          className={searchClear()}
          data-qsettings=""
          aria-label={t("screens.settings.clearLabel")}
        >
          <Icon paths={icons.x} />
        </button>
      ) : null}
    </div>
  );
}

/**
 * What answers, for a setting, which secret its provider lacks — from the secrets the layer read.
 *
 * @returns A function from a setting to the absent key its row must name, or null.
 */
function useMissingKeys(): (setting: Setting) => string | null {
  const { data: secrets = [] } = useSecrets();
  return (setting) => missingKeyOf(setting, secrets);
}

/**
 * What answers, for a setting, which recommendation source refusing our key its row names — from the server's fact.
 *
 * @returns A function from a setting to the refusing source, or undefined.
 */
function useRefusedSources(): (setting: Setting) => RecommendationSource | undefined {
  const { data: sources = [] } = useRecommendationSources();
  return (setting) => refusingProvider(setting, sources);
}

/**
 * What answers, for a setting, whether it shows a scheduled job as running under schedules stopped as a whole.
 *
 * @returns A function from a setting to whether its row must say the job does not run.
 */
function useStoppedJobs(): (setting: Setting) => boolean {
  const { data: topics = [] } = useSettings();
  const every = flattenSettings(topics);
  return (setting) => stoppedByMaster(setting, every, SETTINGS_STATE.modifs);
}

function TopicView({ topic, beside }: { topic: SettingsTopic; beside: boolean }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const lacks = useMissingKeys();
  const refused = useRefusedSources();
  const stopped = useStoppedJobs();
  const byFile = new Map<string, Setting[]>();
  // EACH SETTING CARRIES ITS RUBRIC, as the search's rows do: its label reads the rubric's files.
  for (const setting of flattenSettings([topic])) {
    if (!byFile.has(setting.file)) byFile.set(setting.file, []);
    byFile.get(setting.file)!.push(setting);
  }
  return (
    <>
      {/* A RUBRIC IS A SCREEN ONE ENTERS, so it wears the way out every screen
          of this interface wears (B-332). There was none at all: the rubric
          was reachable only by the tab bar, which is not Back. It POPS the
          entry the rubric pushed — `features/settings/topic-verb.ts` — rather
          than navigating, so a reader who entered three rubrics in a row does
          not leave three of them behind. */}
      {beside ? null : <WayBack />}
      <h2 className={sectionHeading()} data-part="heading">{t(`settings.topics.${topic.id}.title`)}</h2>
      <p className={qualityHint()}>{t(`settings.topics.${topic.id}.line`)}</p>
      {[...byFile.entries()].map(([file, settings]) => (
        <Fragment key={file}>
          <h2 className={`${sectionHeading()} mt-7`} data-part="heading">
            <code>{file}.json5</code>
          </h2>
          <div className={factsPanel()} data-part="panel">
            {settings.map((setting) => (
              <SettingRow key={setting.key} setting={setting} lacks={lacks(setting)} refused={refused(setting)} stopped={stopped(setting)} />
            ))}
          </div>
        </Fragment>
      ))}
    </>
  );
}

/** The way out of a rubric, where the rubrics do not stand beside it. */
function WayBack(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
      <Icon paths={icons.left} />
      {t("screens.settings.allTopics")}
    </button>
  );
}

/**
 * What stands for the settings while they are not there: their read under way, or why it failed.
 *
 * THE PAGE SHOWED THREE ENTRIES AND NOTHING ELSE for the first seconds (played on dev, 2026-12-26): the topics were
 * missing without a word, and one could believe Réglages held only those three.
 *
 * @param props.failed Whether the read failed.
 * @param props.failure What it was refused with.
 * @param props.onRetry Asks it again.
 */
function SettingsUnread({ failed, failure, onRetry }: { failed: boolean; failure: unknown; onRetry: () => void }): ReactElement {
  const { t } = useTranslation();
  return failed
    ? <SurfaceError subject={t("screens.settings.errorSubject")} failure={failure} onRetry={onRetry} />
    : <Reading count={6} />;
}

export function SettingsPage(): ReactElement | null {
  // `SETTINGS_STATE` is mutated IN PLACE by the delegation, which bumps the store's
  // version through `render()` — subscribing to it is what makes this component
  // re-read the object it never owns.
  useStoreContent((content) => content.version);
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  // FROM THE CACHE (invariant 4). The panel says a value from what the
  // setting HOLDS — B-090 — so the read has to carry it.
  const settingsRead = useSettings();
  const SETTINGS = settingsRead.data ?? [];
  useWaitingSaves(settingsRead.data !== undefined);
  const unread = settingsRead.data === undefined
    ? <SettingsUnread failed={settingsRead.isError} failure={settingsRead.error} onRetry={() => void settingsRead.refetch()} />
    : null;

  // FROM THE CACHE (invariant 4). A secret's VALUE is never read back — the
  // layer answers which keys exist and whether each is defined.
  const secretsRead = useSecrets();
  const SECRETS = secretsRead.data ?? [];
  const { data: SOURCES = [] } = useRecommendationSources();
  const lacks = useMissingKeys();
  const refused = useRefusedSources();
  const stopped = useStoppedJobs();
  const opened = String(useStoreContent((content) => content.state.cfgTopic) ?? "");
  const query = SETTINGS_STATE.q;
  const searching = saysSomething(query);

  /** The rubric opened, null while none is. */
  const rubric = (beside: boolean): ReactElement | null => {
    if (opened === "") return null;
    if (opened === "secrets") {
      return (
        <>
          <SettingsBanners />
          {beside ? null : <WayBack />}
          <h2 className={sectionHeading()} data-part="heading">{t("screens.settings.secretsTitle")}</h2>
          <p className={qualityHint()}>{t("screens.settings.secretsHint")}</p>
          {secretsRead.data === undefined ? (
            <SettingsUnread failed={secretsRead.isError} failure={secretsRead.error} onRetry={() => void secretsRead.refetch()} />
          ) : (
            <div className={factsPanel()} data-part="panel">
              {SECRETS.map((secret) => <SecretRow key={secret.key} secret={secret} sources={SOURCES} />)}
            </div>
          )}
          <div className={guidance()} data-part="guidance">
            <b>{t("screens.settings.secretsNoteLead")}</b>
            {t("screens.settings.secretsNoteRest")}
          </div>
        </>
      );
    }

    // A TOPIC NOT READ YET is not a topic that does not exist.
    if (unread !== null) {
      return (
        <>
          <SettingsBanners />
          {beside ? null : <WayBack />}
          {unread}
        </>
      );
    }

    const topic = SETTINGS.find((entry) => entry.id === opened);
    if (!topic) {
      return (
        <Markup
          className={emptyNote()} data-part="empty-state"
          html={emptyNoteMarkup(t("screens.settings.unknownTopic"), "")}
        />
      );
    }
    return (
      <>
        <SettingsBanners />
        <TopicView topic={topic} beside={beside} />
      </>
    );
  };

  /** What the search found: the settings, and the secrets beside them. */
  const results = (): ReactElement => {
    const all = flattenSettings(SETTINGS);
    // A SETTING IS FOUND BY WHAT ITS ROW SAYS — its label, its key, its value with its unit — and by its note:
    // « 72 » and « heures » found nothing while a row read « 72 heures ».
    const found = searched(
      all, (setting) => [settingLabel(setting), setting.key, rowValue(setting), settingNote(setting.key)], query,
    );
    // THE SECRETS ARE SEARCHED TOO, by their name and their key: « tmdb » found the provider's switch and never the
    // key it needs, under a count that said « réglages » over the settings alone.
    const secrets = searched(
      SECRETS, (secret) => [t(`settings.secrets.${secret.key}`, { defaultValue: secret.key }), secret.key], query,
    );
    const hits = found.length + secrets.length;
    return (
      <>
        <SettingsBanners />
        {unread !== null ? unread : hits === 0 ? (
          <Markup
            className={emptyNote()} data-part="empty-state"
            html={emptyNoteMarkup(
                t("screens.settings.noMatchTitle"),
                t("screens.settings.noMatchBody"),
              )}
          />
        ) : (
          <>
            <p className={qualityHint()}>
              {t(
                hits > 1
                  ? "screens.settings.countMany"
                  : "screens.settings.countOne",
                { found: hits, total: all.length + SECRETS.length },
              )}
            </p>
            <div className={factsPanel()} data-part="panel">
              {found.slice(0, 40).map((setting) => (
                <SettingRow
                  key={`${setting.file}:${setting.key}`}
                  setting={setting}
                  withFile
                  lacks={lacks(setting)}
                  refused={refused(setting)}
                  stopped={stopped(setting)}
                />
              ))}
              {secrets.map((secret) => <SecretRow key={secret.key} secret={secret} sources={SOURCES} />)}
            </div>
          </>
        )}
      </>
    );
  };

  /** The rubrics' rows, the one shown beside them marked — none while a search's results stand there. */
  const rubrics = (beside: boolean) => {
    const marked = (id: string) => ({ pane: beside, current: !searching && opened === id });
    return (
      <>
        {SETTINGS.map((topic) => (
          <TopicRow key={topic.id} {...marked(topic.id)} title={t(`settings.topics.${topic.id}.title`)}
            subtitle={t(`settings.topics.${topic.id}.line`)} value={String(topic.settings.length)}
            target={{ "data-topic": topic.id }} />
        ))}
        <TopicRow {...marked("secrets")} title={t("screens.settings.secretsTitle")}
          subtitle={t("screens.settings.secretsSubtitle")}
          value={secretsRead.data === undefined ? t("screens.settings.arrow") : String(SECRETS.length)}
          target={{ "data-topic": "secrets" }} />
        <TopicRow pane={beside} title={t("screens.settings.defaultProfileTitle")} subtitle={t("screens.settings.defaultProfileSubtitle")}
          value={t("screens.settings.arrow")} target={{ "data-profile": "global" }} />
        <TopicRow pane={beside} title={t("screens.settings.rankingTitle")} subtitle={t("screens.settings.rankingSubtitle")}
          value={t("screens.settings.arrow")} target={{ "data-ranking-editor": "" }} />
      </>
    );
  };

  return (
    <SplitView
      chooseDefault={() => {
        const first = SETTINGS[0];
        if (first === undefined || searching) return;
        store.write({ cfgTopic: first.id });
        showBeside();
      }}
      list={(beside) => {
        if (beside) {
          return (
            <>
              <SearchField />
              {unread}
              {rubrics(true)}
            </>
          );
        }
        return (
          <>
            <SearchField />
            {searching ? results() : (
              <>
                <SettingsBanners />
                {unread}
                {rubrics(false)}
              </>
            )}
          </>
        );
      }}
      // A SEARCH BEGUN BESIDE AN OPEN RUBRIC takes its place; alone, a rubric opened has cleared the search.
      detail={(beside) => beside && searching ? results() : rubric(beside)}
    />
  );
}
