// THE CHOICES OF ONE TITLE'S PROFILE, drawn the same way when the title is added and once it is followed: its
// minimum resolution, its VOSTFR exception, and what it alone keeps to or puts first. The general profile's page offers
// the same parts (`general-profile.tsx`).
//
// NO CHOICE IS THE PROFILE'S OWN VALUE WRITTEN DOWN: « comme le profil général » is the absence of a choice, so a later edit of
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
  floorWords,
  generalWords,
  keepOnly,
  overrideWords,
  prefer,
  profileWords,
  PREFERRED_AS,
  PREFERRED_RESOLUTIONS,
  type Floor,
  type KeptCriterion,
  type PreferredCriterion,
  type ProfileOverride,
} from "../../lib/profile-override";
import type { GeneralProfile } from "../../lib/own-quality";
import type { Resolution } from "./types";
import { changesValue, choiceFold, optionGrid } from "./variants";

/** What a title's profile page holds unsaved: each field left out while nothing was picked for it. */
export type ProfileDraft = { floor?: Floor | null; exception?: boolean; override?: ProfileOverride };

/** What each minimum discards. */
const FLOOR_HINTS = {
  any: "screens.profile.hintAny",
  "720p": "screens.profile.hint720",
  "1080p": "screens.profile.hint1080",
  "2160p": "screens.profile.hint2160",
} as const;

/**
 * What a title changes once its floor is chosen: a resolution the floor discards no longer passes first.
 *
 * @param override What the title changes.
 * @param floor The minimum that applies once it is chosen.
 * @returns What it changes now.
 */
export function underFloor(override: ProfileOverride, floor: Floor): ProfileOverride {
  const first = override.prefers?.resolution;
  return first !== undefined && !resolutionsFrom(floor).includes(first) ? prefer(override, "resolution", null) : override;
}

/**
 * The resolutions a floor lets in.
 *
 * @param floor The floor.
 * @returns Them, lowest first.
 */
function resolutionsFrom(floor: Floor): readonly Resolution[] {
  return floor === "any" ? PREFERRED_RESOLUTIONS : PREFERRED_RESOLUTIONS.slice(PREFERRED_RESOLUTIONS.indexOf(floor));
}

/**
 * The minimum resolution: the account's own for one title, or the general profile's.
 *
 * @param props.floor The one chosen; null follows the general profile.
 * @param props.general The general profile's, offered first as « comme le profil général »; left out on its own page.
 * @param props.onChoose What a pick does.
 */
export function FloorChoice<Chosen extends Floor | null>({ floor, general, onChoose }: {
  floor: Chosen;
  general?: Floor;
  onChoose: (floor: Chosen) => void;
}) {
  const { t } = useTranslation();
  const offered = [...(general === undefined ? [] : [null]), "any", ...PREFERRED_RESOLUTIONS] as readonly (Floor | null)[];
  return (
    <>
      <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.minResolution")}</h2>
      <p className={qualityHint()}>{t("screens.profile.minResolutionHint")}</p>
      <p className={optionKind()}>{t("screens.profile.singleChoice")}</p>
      <div className={optionList()} data-part="option/list" role="radiogroup" aria-label={t("screens.profile.minResolution")}>
        {offered.map((one) => (
          <button
            key={one ?? ""}
            className={`${option()} radio`}
            data-part="option"
            role="radio"
            aria-checked={floor === one}
            data-qres={one ?? ""}
            onClick={() => onChoose(one as Chosen)}
          >
            <span className={optionMark({ kind: "radio" })} />
            <span className={optionLabel({ wraps: true })}>
              {one === null ? t("screens.profile.asGeneral") : one === "any" ? t("screens.profile.everyResolution") : floorWords(one, t)}
              <small>{one === null ? floorWords(general!, t) : t(FLOOR_HINTS[one])}</small>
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
 * The value of one criterion that passes first.
 *
 * @param props.criterion The criterion, as the ranking names it.
 * @param props.values The values that may be put first.
 * @param props.first The one that is, or null.
 * @param props.none What no choice stands for, in words.
 * @param props.onChoose What a pick does.
 */
export function FirstChoice({ criterion, values, first, none, onChoose }: {
  criterion: PreferredCriterion;
  values: readonly string[];
  first: string | null;
  none: string;
  onChoose: (value: string | null) => void;
}) {
  const { t } = useTranslation();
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
            onClick={() => onChoose(value)}
          >
            <span className={optionMark({ kind: "radio" })} />
            <span className={optionLabel({ wraps: true })}>{value ?? none}</span>
          </button>
        ))}
      </div>
    </>
  );
}

/**
 * The values of one criterion that are kept, as ticks.
 *
 * @param props.criterion The criterion.
 * @param props.kept The values ticked.
 * @param props.label What the ticks do, in words.
 * @param props.holdsOne Whether the last value ticked stays ticked.
 * @param props.onChange What a tick does, with the values now ticked, in the list's own order.
 */
export function KeptTicks({ criterion, kept, label, holdsOne = false, onChange }: {
  criterion: KeptCriterion;
  kept: readonly string[];
  label: string;
  holdsOne?: boolean;
  onChange: (kept: string[]) => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <p className={optionKind()}>{label}</p>
      <div className={optionGrid()} data-part="option/list" role="group"
        aria-label={`${label} ${t(`screens.profile.criteria.${PREFERRED_AS[criterion]}`)}`}>
        {KEPT_VALUES[criterion].map((value) => (
          <button
            key={value}
            className={`${option()} check`}
            data-part="option"
            role="checkbox"
            aria-checked={kept.includes(value)}
            disabled={holdsOne && kept.length === 1 && kept.includes(value)}
            data-qkeep={`${criterion}:${value}`}
            onClick={() => onChange(KEPT_VALUES[criterion].filter((one) => (one === value ? !kept.includes(one) : kept.includes(one))))}
          >
            <span className={optionMark({ kind: "check" })} />
            <span className={optionLabel({ wraps: true })}>
              {value}
              {criterion === "tracks" ? <small>{t(`screens.profile.trackHints.${value}`)}</small> : null}
            </span>
          </button>
        ))}
      </div>
    </>
  );
}

/** What the general profile keeps to and puts first, by the criterion a title may change. */
const GENERAL_PART = {
  sources: { kept: "sources", first: "preferredSource" },
  codecs: { kept: "codecs", first: "preferredCodec" },
} as const;

/**
 * One criterion this title may keep to some values of, and put one of them first.
 *
 * @param props.criterion The criterion.
 * @param props.general The general profile.
 * @param props.override What the title changes.
 * @param props.onChange What a pick does.
 */
function KeptChoice({ criterion, general, override, onChange }: {
  criterion: KeptCriterion;
  general: GeneralProfile;
  override: ProfileOverride;
  onChange: (override: ProfileOverride) => void;
}) {
  const { t } = useTranslation();
  const kept: readonly string[] = override[criterion] ?? [];
  const named = PREFERRED_AS[criterion];
  const own = { ...(kept.length === 0 ? {} : { [criterion]: kept }), prefers: { [named]: override.prefers?.[named] } } as ProfileOverride;
  // THE FRENCH TRACK IS THE RANKING'S ALONE: the general profile keeps to none and puts none first.
  const part = criterion === "tracks" ? null : GENERAL_PART[criterion];
  const accepted: readonly string[] = part === null ? KEPT_VALUES[criterion] : general[part.kept];
  const first = part === null || general[part.first] === "ranking" ? null : general[part.first];
  return (
    <Fold name={named} says={overrideWords(own, t)}>
      <KeptTicks criterion={criterion} kept={kept} label={t("screens.profile.keepOnly")}
        onChange={(next) => onChange(keepOnly(override, criterion, next))} />
      <p className={qualityHint()}>
        {part === null ? t("screens.profile.keepOnlyTracksHint") : t("screens.profile.keepOnlyHint", { accepted: accepted.join(", ") })}
      </p>
      {/* « MULTi » ALONE PROVES NO DUBBING: a title kept to VFF refuses it, and says so where it is chosen. */}
      {criterion === "tracks" && kept.length > 0 && !kept.includes("MULTI") ? (
        <p className={qualityHint()} data-part="profile/bare-multi">{t("screens.profile.bareMulti")}</p>
      ) : null}
      <FirstChoice criterion={named} values={kept.length === 0 ? accepted : kept} first={override.prefers?.[named] ?? null}
        none={first === null || (kept.length > 0 && !kept.includes(first)) ? t("screens.profile.asRanking") : t("screens.profile.asGeneralFirst", { value: first })}
        onChoose={(value) => onChange(prefer(override, named, value))} />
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
 * @param props.floor The minimum resolution that applies: a resolution it discards cannot pass first.
 * @param props.general The general profile.
 * @param props.onChange What a pick does.
 */
export function OverrideChoices({ override, floor, general, onChange }: {
  override: ProfileOverride;
  floor: Floor;
  general: GeneralProfile;
  onChange: (override: ProfileOverride) => void;
}) {
  const { t } = useTranslation();
  return (
    <div data-part="profile/override">
      <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.overrideHeading")}</h2>
      <p className={qualityHint()}>{t("screens.profile.overrideHint")}</p>
      <Fold name="resolution" says={overrideWords({ prefers: { resolution: override.prefers?.resolution } }, t)}>
        <FirstChoice criterion="resolution" values={resolutionsFrom(floor)} first={override.prefers?.resolution ?? null}
          none={t("screens.profile.asRanking")} onChoose={(value) => onChange(prefer(override, "resolution", value))} />
      </Fold>
      {(["sources", "codecs", "tracks"] as const).map((criterion) => (
        <KeptChoice key={criterion} criterion={criterion} general={general} override={override} onChange={onChange} />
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
 * @param props.general The general profile; undefined while it is unread.
 */
export function ProfileApplied({ floor, exception, override, general }: {
  floor: string | null;
  exception: boolean;
  override: ProfileOverride;
  general: GeneralProfile | undefined;
}) {
  const { t } = useTranslation();
  const changes = profileWords({ floor, subtitlesAccepted: exception, override }, t);
  return (
    <div className={factsPanel()} data-part="profile/applied">
      <div className={keyValueRow()} data-part="key-value">
        <span>{t("screens.profile.generalProfile")}</span>
        <span data-part="profile/general">{general === undefined ? "" : generalWords(general, t)}</span>
      </div>
      <div className={keyValueRow()} data-part="key-value">
        <span>{t("screens.profile.titleChanges")}</span>
        <span data-part="profile/changes">{changes === "" ? t("screens.profile.changesNothing") : changes}</span>
      </div>
    </div>
  );
}
