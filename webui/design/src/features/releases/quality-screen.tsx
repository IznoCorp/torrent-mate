// design/src/features/releases/quality-screen.tsx
// The pilot screen: legacy `openProfil(titre)` (the per-title quality-profile
// screen — resolution floor, required audio, two locks; NOT the account page
// at `?page=profil`, which stays legacy) reborn as a real route and a final
// component. Markup is TRANSPLANTED, not translated: every tag and class
// below is the one `refonte.html@60530dbd8`'s BLOCK 2 CSS already targets
// (`.screen`, `.screen.open`, `.screen .port`, `.qgroup`, `.opt`, …), so the
// same stylesheet applies unchanged and the rule harness measures the same
// geometry.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useParams } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { useReleases } from "./queries";
import { Icon } from "../../ui/icon";
import { type Release, type Resolution } from "../../features/releases/types";
import { useUiState, writeUiState } from "../../lib/store-access";
import { actionButton, backAction, body, factsPanel, keyValueRow, option, optionKind, optionLabel, optionList, optionMark, qualityHint, ruleNote, screen, screenBar, scrollport, sectionHeading, settingRow, sheetActions, screenBarNote } from "../../ui/variants";
import { Switch } from "../../ui/switch";
import { qualityGroup } from "../../features/releases/variants";
import { bridge } from "../../lib/shell-doors";
import { baseTitle } from "../../lib/titles";
import { sharedQueryClient } from "../../lib/query-client";
import { useRights } from "../../lib/account";
import { isOwn } from "../../lib/rights";
import { setOwnQuality, useFollowOf } from "../../lib/own-quality";

// The id the GLOBAL profile is opened under (`/quality/global`): the filter that holds for every follow. It is an
// address, not a name — the header says « profil par défaut », in the operator's words.
const GLOBAL_PROFILE = "global";

// The resolution floors a follow may set, lowest first.
const RESOLUTIONS: Resolution[] = ["720p", "1080p", "2160p"];

// The audio tracks a follow may require. Each KEY is a contract value the
// ranking profile carries; the sentence describing it is the interface's
// (`screens.profile.audioOptions`).
const AUDIO_OPTIONS = ["VF", "VOSTFR", "VO"];

// The field names are the legacy state's own — `state.profil` is written and
// read by the engine under these exact keys.
type QualityProfile = {
  min_resolution: Resolution | null;
  required_audio: string[];
  exclude_3d: boolean;
  require_known_resolution: boolean;
};

// `retenus`: transplanted verbatim from `openProfil` — the SAME filter over
// the SAME mock release list, so the count on screen matches what the
// legacy screen showed for the same profile.
function countKept(profile: QualityProfile, releases: Release[]): number {
  const order: Record<string, number> = { "720p": 0, "1080p": 1, "2160p": 2 };
  return releases.filter((release) => {
    if (
      profile.min_resolution &&
      order[release.resolution] < order[profile.min_resolution]
    )
      return false;
    if (profile.required_audio.length) {
      const tier =
        release.language === "VOSTFR"
          ? "VOSTFR"
          : release.language === "VO"
            ? "VO"
            : "VF";
      if (!profile.required_audio.includes(tier)) return false;
    }
    return true;
  }).length;
}

export function QualityScreen() {
  const { name: raw } = useParams({ from: "/quality/$name" });
  // Defensive: `__screens.profil` already normalises on write, but an entry
  // reached by a typed/bookmarked URL did not necessarily go through it.
  const id = raw.normalize("NFC");
  // THE GLOBAL PROFILE IS NO TITLE: it has no releases of its own, no follow, and its scope is every follow.
  const title = id === GLOBAL_PROFILE ? "" : id;
  const state = useUiState();
  const profile = state.profile as QualityProfile;
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  // FROM THE CACHE (invariant 4). THE TITLE'S RELEASES, not every release: the
  // profile is opened for one medium, and « kept out of » a list holding every
  // other title's releases counted what this medium was never offered.
  const { data: listed } = useReleases(title ? baseTitle(title) : "");
  const RELEASES = listed ?? [];
  const kept = countKept(profile, RELEASES);
  // WHAT IS IN FORCE is the server's: the highest floor among the requesters
  // whose role holds the right — never this screen's own guess.
  const rights = useRights();
  const follow = useFollowOf(title);
  const settable = follow !== undefined && rights.holds("acquisition.quality.own") && isOwn(follow, rights);

  function writeProfile(patch: Partial<QualityProfile>): void {
    writeUiState({ profile: { ...profile, ...patch } });
  }

  function pickResolution(reso: Resolution | null): void {
    writeProfile({ min_resolution: reso });
    // THE FLOOR IS THE ACCOUNT'S OWN ON THIS ACQUISITION (round 10 Q6): written
    // to the server under `acquisition.quality.own`, on a follow it asked for.
    if (settable && sharedQueryClient !== undefined) void setOwnQuality(sharedQueryClient, title, reso);
  }

  function toggleAudio(key: string): void {
    const required = profile.required_audio.includes(key)
      ? profile.required_audio.filter((value) => value !== key)
      : [...profile.required_audio, key];
    writeProfile({ required_audio: required });
  }

  function toggleLock(key: "exclude_3d" | "require_known_resolution"): void {
    writeProfile({ [key]: !profile[key] });
  }

  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`profile:${id}`}
      aria-label={title || t("screens.profile.defaultProfile")}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.profile.back")}
        </button>
        <span className={screenBarNote()}>
          {title ? baseTitle(title) : t("screens.profile.defaultProfile")}
        </span>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body" data-region="screen-profile/body">
          <div className="note" data-part="note">
            <b>{t("screens.profile.noteTitle")}</b>{" "}
            {t("screens.profile.noteBefore")}{" "}
            <em>{t("screens.profile.noteEmphasis")}</em>{" "}
            {t("screens.profile.noteAfterEmphasis")} <code>QualityProfile</code>{" "}
            {t("screens.profile.noteAfterCode")}{" "}
            <code>/config ?tab=classement</code>.
          </div>

          <p className={qualityHint()}>
            {t("screens.profile.leadBefore")}{" "}
            <b>{t("screens.profile.leadEmphasis")}</b>{" "}
            {t("screens.profile.leadAfter")}
          </p>

          {follow ? (
            <p className={qualityHint()} data-part="quality/in-force">
              {t("screens.profile.inForce", { floor: follow.quality ?? t("screens.profile.inForceDefault") })}
            </p>
          ) : null}

          <div className={qualityGroup()}>
            <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.minResolution")}</h2>
            <p className={qualityHint()}>{t("screens.profile.minResolutionHint")}</p>
            <p className={optionKind()}>{t("screens.profile.singleChoice")}</p>
            <div
              className={optionList()}
              data-part="option/list"
              role="radiogroup"
              aria-label={t("screens.profile.minResolution")}
            >
              <button
                className={`${option()} radio`}
                data-part="option"
                role="radio"
                aria-checked={profile.min_resolution === null}
                data-qres=""
                onClick={() => pickResolution(null)}
              >
                <span className={optionMark({ kind: "radio" })} />
                <span className={optionLabel()}>
                  {t("screens.profile.noFloor")}
                  <small>{t("screens.profile.noFloorHint")}</small>
                </span>
              </button>
              {RESOLUTIONS.map((reso) => (
                <button
                  key={reso}
                  className={`${option()} radio`}
                  data-part="option"
                  role="radio"
                  aria-checked={profile.min_resolution === reso}
                  data-qres={reso}
                  onClick={() => pickResolution(reso)}
                >
                  <span className={optionMark({ kind: "radio" })} />
                  <span className={optionLabel()}>
                    {reso} {t("screens.profile.orBetter")}
                    <small>
                      {reso === "720p"
                        ? t("screens.profile.hint720")
                        : reso === "1080p"
                          ? t("screens.profile.hint1080")
                          : t("screens.profile.hint2160")}
                    </small>
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div className={qualityGroup()}>
            <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.audioTracks")}</h2>
            <p className={qualityHint()}>
              {t("screens.profile.audioHintBefore")}{" "}
              <b>{t("screens.profile.audioHintEmphasis")}</b>{" "}
              {t("screens.profile.audioHintAfter")}
            </p>
            <p className={optionKind()}>
              {t("screens.profile.multiChoice")}
              {profile.required_audio.length === 0
                ? ` — ${t("screens.profile.noneChecked")}`
                : ""}
            </p>
            <div className={optionList()} data-part="option/list">
              {AUDIO_OPTIONS.map((key) => (
                <button
                  key={key}
                  className={`${option()} check`}
                  data-part="option"
                  role="checkbox"
                  aria-checked={profile.required_audio.includes(key)}
                  data-qaud={key}
                  onClick={() => toggleAudio(key)}
                >
                  <span className={optionMark({ kind: "check" })} />
                  <span className={optionLabel()}>
                    {key}
                    <small>{t(`screens.profile.audioOptions.${key}`)}</small>
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div className={qualityGroup()}>
            <h2 className={sectionHeading()} data-part="heading">{t("screens.profile.twoLocks")}</h2>
            <div className={factsPanel()} data-part="panel">
              <div className={`${keyValueRow()} ${settingRow()}`} data-part="key-value">
                <span>
                  {t("screens.profile.exclude3d")}
                  <br />
                  <span className={qualityHint()}>
                    {t("screens.profile.exclude3dHint")}
                  </span>
                </span>
                <Switch
                  checked={profile.exclude_3d}
                  label={t("screens.profile.exclude3d")}
                  data-part="switch"
                  data-qflag="exclude_3d"
                  onClick={() => toggleLock("exclude_3d")}
                />
              </div>
              <div className={`${keyValueRow()} ${settingRow()}`} data-part="key-value">
                <span>
                  {t("screens.profile.requireKnownResolution")}
                  <br />
                  <span className={qualityHint()}>
                    {t("screens.profile.requireKnownResolutionHint")}
                  </span>
                </span>
                <Switch
                  checked={profile.require_known_resolution}
                  label={t("screens.profile.requireKnownResolution")}
                  data-part="switch"
                  data-qflag="require_known_resolution"
                  onClick={() => toggleLock("require_known_resolution")}
                />
              </div>
            </div>
          </div>

          <div className={factsPanel()} data-part="panel">
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.profile.candidatesKept")}</span>
              {/* NO FRACTION OVER AN EMPTY LIST (row 786 g): « 0 sur 0 » read as « the search found nothing » beside
                  a card saying releases exist and none passes the profile — the list holds the candidates kept on
                  record, and an empty one counts nothing. A read still out prints no figure at all (§ 13).
              */}
              <span data-part="profile/kept">
                {listed === undefined ? "" : RELEASES.length === 0 ? t("screens.profile.noCandidates") : (
                  <>
                    {kept} {t("screens.profile.outOf")} {RELEASES.length}
                  </>
                )}
              </span>
            </div>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.profile.scope")}</span>
              <span>
                {title
                  ? t("screens.profile.scopeThisFollow")
                  : t("screens.profile.scopeAllFollows")}
              </span>
            </div>
          </div>

          <button
            className={actionButton({ kind: "cardFoot" })}
            data-part="card/foot"
            data-ranking-editor=""
          >
            <Icon paths={icons.sort} />
            {t("screens.profile.rankingWeights")}
          </button>

          <p className={ruleNote()}>{t("screens.profile.rulenote")}</p>

          <div className={sheetActions()} data-part="sheet/actions">
            <button
              className={actionButton({ kind: "panelAction", tone: "primary" })}
              data-part="sheet/action"
              data-tone="primary"
              data-toast={t("screens.profile.saveToast")}
            >
              <Icon paths={icons.check} />
              {t("screens.profile.save")}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
