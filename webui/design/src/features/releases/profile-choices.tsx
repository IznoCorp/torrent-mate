// THE CHOICES OF ONE TITLE'S PROFILE, drawn the same way when the title is added and once it is followed: its
// resolution floor, its VOSTFR exception, and what it alone keeps to or puts first.
//
// NO CHOICE IS THE PROFILE'S OWN VALUE WRITTEN DOWN: « comme le profil » is the absence of a choice, so a later edit of
// the profile reaches the title. The hard rules are not here: the French audio, the size ceiling, the freeleech-only
// trackers and the ratio floors are the configuration's, for every title.
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import {
  factsPanel,
  keyValueRow,
  option,
  optionKind,
  optionLabel,
  optionList,
  optionMark,
  qualityHint,
  sectionHeading,
} from "../../ui/variants";
import {
  KEPT_VALUES,
  keepOnly,
  overrideWords,
  prefer,
  PREFERRED_AS,
  PREFERRED_RESOLUTIONS,
  type KeptCriterion,
  type PreferredCriterion,
  type ProfileOverride,
} from "../../lib/profile-override";
import type { Resolution } from "./types";
import { changesValue, choiceFold, optionGrid } from "./variants";

/** What a title's profile page holds unsaved: each field left out while nothing was picked for it. */
export type ProfileDraft = { floor?: Resolution | null; exception?: boolean; override?: ProfileOverride };

/** What each floor discards, by its resolution. */
const FLOOR_HINTS = {
  "720p": "screens.profile.hint720",
  "1080p": "screens.profile.hint1080",
  "2160p": "screens.profile.hint2160",
} as const;

/**
 * What a title changes once its floor is chosen: a resolution the floor discards no longer passes first.
 *
 * @param override What the title changes.
 * @param floor The floor chosen, or null.
 * @returns What it changes now.
 */
export function underFloor(override: ProfileOverride, floor: Resolution | null): ProfileOverride {
  const first = override.prefers?.resolution;
  return first !== undefined && !resolutionsFrom(floor).includes(first) ? prefer(override, "resolution", null) : override;
}

/**
 * The resolutions a floor lets in.
 *
 * @param floor The floor, or null.
 * @returns Them, lowest first.
 */
function resolutionsFrom(floor: Resolution | null): readonly Resolution[] {
  return floor === null ? PREFERRED_RESOLUTIONS : PREFERRED_RESOLUTIONS.slice(PREFERRED_RESOLUTIONS.indexOf(floor));
}

/**
 * The account's own resolution floor.
 *
 * @param props.floor The floor chosen, or null.
 * @param props.onChoose What a pick does.
 */
export function FloorChoice({ floor, onChoose }: { floor: Resolution | null; onChoose: (floor: Resolution | null) => void }) {
  const { t } = useTranslation();
  return (
    <>
      <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.minResolution")}</h2>
      <p className={qualityHint()}>{t("screens.profile.minResolutionHint")}</p>
      <p className={optionKind()}>{t("screens.profile.singleChoice")}</p>
      <div className={optionList()} data-part="option/list" role="radiogroup" aria-label={t("screens.profile.minResolution")}>
        {([null, ...PREFERRED_RESOLUTIONS] as const).map((resolution) => (
          <button
            key={resolution ?? ""}
            className={`${option()} radio`}
            data-part="option"
            role="radio"
            aria-checked={floor === resolution}
            data-qres={resolution ?? ""}
            onClick={() => onChoose(resolution)}
          >
            <span className={optionMark({ kind: "radio" })} />
            <span className={optionLabel({ wraps: true })}>
              {resolution === null ? t("screens.profile.noFloor") : `${resolution} ${t("screens.profile.orBetter")}`}
              <small>{t(resolution === null ? "screens.profile.noFloorHint" : FLOOR_HINTS[resolution])}</small>
            </span>
          </button>
        ))}
      </div>
    </>
  );
}

/**
 * Whether this title alone also takes a release subtitled in French.
 *
 * @param props.accepted Whether it does.
 * @param props.onChoose What the tick does.
 */
export function ExceptionChoice({ accepted, onChoose }: { accepted: boolean; onChoose: (accepted: boolean) => void }) {
  const { t } = useTranslation();
  return (
    <>
      <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.exceptionHeading")}</h2>
      <p className={qualityHint()}>{t("screens.profile.exceptionHint")}</p>
      <div className={optionList()} data-part="option/list">
        <button
          className={`${option()} check`}
          data-part="option"
          role="checkbox"
          aria-checked={accepted}
          data-qexception=""
          onClick={() => onChoose(!accepted)}
        >
          <span className={optionMark({ kind: "check" })} />
          <span className={optionLabel({ wraps: true })}>
            {t("screens.profile.acceptSubtitles")}
            <small>{t("screens.profile.acceptSubtitlesHint")}</small>
          </span>
        </button>
      </div>
    </>
  );
}

/**
 * The value of one criterion that passes first for this title.
 *
 * @param props.criterion The criterion, as the ranking names it.
 * @param props.values The values it may put first.
 * @param props.override What the title changes.
 * @param props.onChange What a pick does.
 */
function FirstChoice({ criterion, values, override, onChange }: {
  criterion: PreferredCriterion;
  values: readonly string[];
  override: ProfileOverride;
  onChange: (override: ProfileOverride) => void;
}) {
  const { t } = useTranslation();
  const first = override.prefers?.[criterion] ?? null;
  return (
    <>
      <p className={optionKind()}>{t("screens.profile.passesFirst")}</p>
      <div
        className={optionGrid()}
        data-part="option/list"
        role="radiogroup"
        aria-label={`${t("screens.profile.passesFirst")} ${t(`screens.profile.criteria.${criterion}`)}`}
      >
        {[null, ...values].map((value) => (
          <button
            key={value ?? ""}
            className={`${option()} radio`}
            data-part="option"
            role="radio"
            aria-checked={first === value}
            data-qfirst={`${criterion}:${value ?? ""}`}
            onClick={() => onChange(prefer(override, criterion, value))}
          >
            <span className={optionMark({ kind: "radio" })} />
            <span className={optionLabel({ wraps: true })}>{value ?? t("screens.profile.asRanking")}</span>
          </button>
        ))}
      </div>
    </>
  );
}

/**
 * One criterion this title may keep to some values of, and put one of them first.
 *
 * @param props.criterion The criterion.
 * @param props.override What the title changes.
 * @param props.onChange What a pick does.
 */
function KeptChoice({ criterion, override, onChange }: {
  criterion: KeptCriterion;
  override: ProfileOverride;
  onChange: (override: ProfileOverride) => void;
}) {
  const { t } = useTranslation();
  const kept: readonly string[] = override[criterion] ?? [];
  const named = PREFERRED_AS[criterion];
  const own = { ...(kept.length === 0 ? {} : { [criterion]: kept }), prefers: { [named]: override.prefers?.[named] } } as ProfileOverride;
  return (
    <Fold name={named} says={overrideWords(own, t)}>
      <p className={optionKind()}>{t("screens.profile.keepOnly")}</p>
      <div className={optionGrid()} data-part="option/list" role="group"
        aria-label={`${t("screens.profile.keepOnly")} ${t(`screens.profile.criteria.${named}`)}`}>
        {KEPT_VALUES[criterion].map((value) => (
          <button
            key={value}
            className={`${option()} check`}
            data-part="option"
            role="checkbox"
            aria-checked={kept.includes(value)}
            data-qkeep={`${criterion}:${value}`}
            onClick={() => onChange(keepOnly(override, criterion, kept.includes(value) ? kept.filter((one) => one !== value) : [...kept, value]))}
          >
            <span className={optionMark({ kind: "check" })} />
            <span className={optionLabel({ wraps: true })}>
              {value}
              {criterion === "tracks" ? <small>{t(`screens.profile.trackHints.${value}`)}</small> : null}
            </span>
          </button>
        ))}
      </div>
      <p className={qualityHint()}>{t("screens.profile.keepOnlyHint")}</p>
      {/* « MULTi » ALONE PROVES NO DUBBING: a title kept to VFF refuses it, and says so where it is chosen. */}
      {criterion === "tracks" && kept.length > 0 && !kept.includes("MULTI") ? (
        <p className={qualityHint()} data-part="profile/bare-multi">{t("screens.profile.bareMulti")}</p>
      ) : null}
      <FirstChoice criterion={named} values={kept.length === 0 ? KEPT_VALUES[criterion] : kept} override={override} onChange={onChange} />
    </Fold>
  );
}

/**
 * One criterion, folded under what this title changes of it.
 *
 * @param props.name The criterion, as the ranking names it.
 * @param props.says What the title changes of it, or nothing.
 * @param props.children Its choices.
 */
function Fold({ name, says, children }: { name: PreferredCriterion; says: string; children: React.ReactNode }) {
  const { t } = useTranslation();
  return (
    <Disclosure
      data-part="profile/criterion"
      summary={<><span>{t(`screens.profile.criteria.${name}`)}</span>{" "}
        <small className={changesValue()}>{says === "" ? t("screens.profile.asProfile") : says}</small></>}
    >
      <div className={choiceFold()}>{children}</div>
    </Disclosure>
  );
}

/**
 * What this title alone keeps to, and what passes first for it, criterion by criterion.
 *
 * @param props.override What it changes.
 * @param props.floor The floor chosen beside it, or null: a resolution it discards cannot pass first.
 * @param props.onChange What a pick does.
 */
export function OverrideChoices({ override, floor, onChange }: {
  override: ProfileOverride;
  floor: Resolution | null;
  onChange: (override: ProfileOverride) => void;
}) {
  const { t } = useTranslation();
  return (
    <div data-part="profile/override">
      <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.overrideHeading")}</h2>
      <p className={qualityHint()}>{t("screens.profile.overrideHint")}</p>
      <Fold name="resolution" says={overrideWords({ prefers: { resolution: override.prefers?.resolution } }, t)}>
        <FirstChoice criterion="resolution" values={resolutionsFrom(floor)} override={override} onChange={onChange} />
      </Fold>
      {(["sources", "codecs", "tracks"] as const).map((criterion) => (
        <KeptChoice key={criterion} criterion={criterion} override={override} onChange={onChange} />
      ))}
    </div>
  );
}

/**
 * Which profile applies to the title, and everything the title changes in it.
 *
 * @param props.floor The resolution floor, or null.
 * @param props.exception Whether it also takes a VOSTFR release.
 * @param props.override What it changes besides.
 */
export function ProfileApplied({ floor, exception, override }: {
  floor: string | null;
  exception: boolean;
  override: ProfileOverride;
}) {
  const { t } = useTranslation();
  const changes = [
    floor === null ? "" : `${floor} ${t("screens.profile.orBetter")}`,
    exception ? t("surfaces.card.subtitlesAccepted") : "",
    overrideWords(override, t),
  ].filter((one) => one !== "").join(" · ");
  return (
    <div className={factsPanel()} data-part="profile/applied">
      <div className={keyValueRow()} data-part="key-value">
        <span>{t("screens.profile.applied")}</span>
        <span>{t("screens.profile.defaultProfile")}</span>
      </div>
      <div className={keyValueRow()} data-part="key-value">
        <span>{t("screens.profile.titleChanges")}</span>
        <span data-part="profile/changes">{changes === "" ? t("screens.profile.changesNothing") : changes}</span>
      </div>
    </div>
  );
}
