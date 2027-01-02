// THE GENERAL QUALITY PROFILE (`/quality/global`): one for the whole application, which every acquisition starts from
// (the operator, 2027-01-02). It is written here and in Réglages alone, by who may write the configuration; a title's
// own page changes that title and nothing else.
//
// THE EDITS ARE RÉGLAGES' OWN: each part is one `acquire.*` setting, filed in the same table and written by the same save.
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { onceAGesture } from "../../lib/one-gesture";
import {
  generalProfileSaid,
  saveGeneralProfile,
  useGeneralProfile,
  useGeneralSettings,
  type GeneralPart,
  type GeneralProfile,
  type GeneralSettings,
} from "../../lib/own-quality";
import { pendingEdits, type PendingEditsDoor } from "../../lib/pending-edits-door";
import { generalWords } from "../../lib/profile-override";
import { useStoreContent } from "../../lib/store-access";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import {
  factsPanel, keyValueRow, option, optionKind, optionLabel, optionList, optionMark, qualityHint, ruleNote, sectionHeading,
} from "../../ui/variants";
import { FirstChoice, FloorChoice, KeptTicks } from "./profile-choices";
import { GENERAL_PROFILE } from "./general-address";
import { ProfileFrame } from "./profile-frame";
import { SaveAction } from "./save-action";
import { profileParts, qualityGroup } from "./variants";

/** The audio a release may be asked to carry; the sentence describing each is the interface's. */
const AUDIO_OPTIONS = ["VF", "VOSTFR", "VO"] as const;

/** The two criteria the general profile keeps to some values of, and the part each is put first under. */
const KEPT = [
  { criterion: "sources", named: "source", first: "preferredSource" },
  { criterion: "codecs", named: "codec", first: "preferredCodec" },
] as const;

/** The general profile's page: its choices for who writes the configuration, its words for who reads it. */
export function GeneralProfileScreen() {
  const { t } = useTranslation();
  // THE PENDING EDITS ARE RÉGLAGES' OWN TABLE, mutated in place: the store's version is what redraws their readers.
  useStoreContent((content) => content.version);
  const writable = useRights().holds("configuration.write");
  const door = pendingEdits();
  return (
    <ProfileFrame id={GENERAL_PROFILE} label={t("screens.profile.generalHeading")}>
      <p className={qualityHint()}>{t("screens.profile.generalNote")}</p>
      {writable && door !== undefined ? <Written door={door} /> : <ReadOnly />}
    </ProfileFrame>
  );
}

/** What is accepted, said, with no control: the reader's role does not write the configuration. */
function ReadOnly() {
  const { t } = useTranslation();
  const { data, isError, error } = useGeneralProfile();
  if (data === undefined)
    return isError ? <SurfaceError subject={t("screens.profile.generalSubject")} failure={error ?? undefined} /> : <Reading />;
  return (
    <div className={factsPanel()} data-part="profile/not-settable">
      <div className={keyValueRow()} data-part="key-value">
        <span>{t("screens.profile.generalProfile")}</span>
        <span>{generalWords(data, t)}</span>
      </div>
      <p className={ruleNote()}>{t("screens.profile.readOnlyGeneral")}</p>
    </div>
  );
}

/**
 * The choices, and their save.
 *
 * @param props.door The pending edits, Réglages' own.
 */
function Written({ door }: { door: PendingEditsDoor }) {
  const { t } = useTranslation();
  const settings = useGeneralSettings();
  if (settings === undefined) return <Reading />;
  if (settings === null)
    return <div data-part="profile/not-settable"><SurfaceError subject={t("screens.profile.generalSubject")} /></div>;
  return <Choices door={door} settings={settings} />;
}

/**
 * Every part of the profile, as it will stand once saved.
 *
 * @param props.door The pending edits.
 * @param props.settings The profile as its settings hold it.
 */
function Choices({ door, settings }: { door: PendingEditsDoor; settings: GeneralSettings }) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);
  const parts = Object.keys(settings.identifiers) as GeneralPart[];
  const edited = parts.filter((part) => door.pending(settings.identifiers[part]) !== undefined);
  const now = {
    ...settings.value,
    ...Object.fromEntries(edited.map((part) => [part, door.pending(settings.identifiers[part])!.value])),
  } as GeneralProfile;

  /** Files one part's edit; the last answer leaves with it. */
  function choose<Part extends GeneralPart>(part: Part, value: GeneralProfile[Part]): void {
    setOutcome(null);
    door.file(settings.identifiers[part], value);
  }

  async function save(): Promise<void> {
    setOutcome(null);
    setSaving(true);
    try {
      // THE SAME WRITE RÉGLAGES MAKES: the file's edits over the digest it was read at. Each outcome has its own
      // sentence: a conflict is not a write that waits, and pressing again would never resolve it.
      setOutcome(generalProfileSaid(await saveGeneralProfile(edited.map((part) => settings.identifiers[part])), edited.includes("audio")));
    } finally {
      setSaving(false);
    }
  }

  // THE SAVE IS RÉGLAGES' OWN, so it writes every edit waiting there, in every file: said before the press.
  const others = door.waiting() - edited.length;
  return (
    <>
      <div className={profileParts()}>
        <div className={qualityGroup()}>
          <FloorChoice floor={now.minResolution} onChoose={(floor) => choose("minResolution", floor)} />
        </div>
        <div className={qualityGroup()}>
          <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.audioTracks")}</h2>
          <p className={qualityHint()}>{t("screens.profile.audioHint")}</p>
          <p className={optionKind()}>{t("screens.profile.multiChoice")}</p>
          <div className={optionList()} data-part="option/list">
            {AUDIO_OPTIONS.map((tier) => {
              const checked = now.audio.includes(tier);
              return (
                <button
                  key={tier}
                  className={`${option()} check`}
                  data-part="option"
                  role="checkbox"
                  aria-checked={checked}
                  // THE SETTING HOLDS AT LEAST ONE: the last one ticked stays ticked.
                  disabled={checked && now.audio.length === 1}
                  data-qaud={tier}
                  onClick={() => choose("audio", AUDIO_OPTIONS.filter((one) => (one === tier ? !checked : now.audio.includes(one))))}
                >
                  <span className={optionMark({ kind: "check" })} />
                  <span className={optionLabel({ wraps: true })}>
                    {tier}
                    <small>{t(`screens.profile.audioOptions.${tier}`)}</small>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        {KEPT.map(({ criterion, named, first }) => (
          <div key={criterion} className={qualityGroup()} data-part="profile/criterion">
            <h2 className={sectionHeading()} data-part="heading">{t(`screens.profile.criteria.${named}`)}</h2>
            <KeptTicks criterion={criterion} kept={now[criterion]} label={t("screens.profile.accepted")} holdsOne
              onChange={(kept) => {
                choose(criterion, kept as never);
                // A VALUE NO LONGER ACCEPTED CANNOT COME FIRST: the order goes back to the ranking's.
                if (now[first] !== "ranking" && !kept.includes(now[first])) choose(first, "ranking");
              }} />
            <FirstChoice criterion={named} values={now[criterion]} first={now[first] === "ranking" ? null : now[first]}
              none={t("screens.profile.asRanking")} onChoose={(value) => choose(first, (value ?? "ranking") as never)} />
          </div>
        ))}
        <p className={qualityHint()}>{t("screens.profile.unsaidKept")}</p>
      </div>
      <div className={factsPanel()} data-part="panel">
        <div className={keyValueRow()} data-part="key-value">
          <span>{t("screens.profile.scope")}</span>
          <span>{t("screens.profile.scopeAllFollows")}</span>
        </div>
      </div>
      {edited.length > 0 && others > 0 ? (
        <p className={ruleNote()} data-part="profile/others">{t("screens.profile.othersToo", { count: others })}</p>
      ) : null}
      <SaveAction offered={edited.length > 0} saving={saving} outcome={outcome}
        onSave={() => void onceAGesture("save:general-profile", save)} />
    </>
  );
}
