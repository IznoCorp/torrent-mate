// design/src/features/releases/quality-screen.tsx
// The quality-profile screen (NOT the account page at `?page=profil`). The frame's tags and classes are the ones
// the stylesheet already targets (`.screen`, `.screen .port`, `.qgroup`, `.opt`, …).
//
// IT OFFERS WHAT THE SERVER HOLDS, AND NOTHING ELSE. A follow's profile is one field per requester, the
// resolution floor (`setAcquisitionQuality`), and one of the acquisition's own, the VOSTFR exception
// (`setAcquisitionAudio`): French audio is every acquisition's rule, and one may be let off it. The default profile, opened at `/quality/global`, is one
// configuration setting: the audio a release must carry (`acquire.accepted_audio`). The screen used to draw a
// floor, three audio tracks and two locks over the browser's own state, and « Enregistrer » only said
// « Profil enregistré »: nothing was sent, and the search read none of it.
//
// « ENREGISTRER » SENDS, AND THE ANSWER IS SAID: the follow as the server answered it, with the floor in force;
// the configuration's own refusal; or that the write is held.
import { useState, type ReactNode } from "react";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useParams } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useReleases } from "./queries";
import { Icon } from "../../ui/icon";
import { type Release, type Resolution } from "../../features/releases/types";
import { useStoreContent } from "../../lib/store-access";
import {
  actionButton,
  backAction,
  body,
  factsPanel,
  keyValueRow,
  option,
  optionKind,
  optionLabel,
  optionList,
  optionMark,
  qualityHint,
  ruleNote,
  screen,
  screenBar,
  scrollport,
  sectionHeading,
  sheetActions,
  screenBarNote,
} from "../../ui/variants";
import { qualityGroup } from "../../features/releases/variants";
import { bridge, toast } from "../../lib/shell-doors";
import { dropOutdated } from "../../lib/act-taken";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { baseTitle } from "../../lib/titles";
import { useRights } from "../../lib/account";
import { isOwn, isRequester } from "../../lib/rights";
import { followKeyOf } from "../../lib/follow-key";
import {
  defaultProfileSaid,
  saveAcceptedAudio,
  saveOwnQuality,
  saveSubtitlesAccepted,
  type QualitySaved,
  useAcceptedAudio,
  useFollowAt,
} from "../../lib/own-quality";
import { pendingEdits } from "../../lib/pending-edits-door";
import { useDraftSaid, useScreenDraft } from "../../lib/screen-draft";
import type { Schemas } from "../../lib/contract-schemas";

// The id the GLOBAL profile is opened under (`/quality/global`): the filter that holds for every follow. It is an
// address, not a name — the header says « profil par défaut », in the operator's words.
const GLOBAL_PROFILE = "global";

// The resolution floors a follow may set, lowest first: the contract's `setAcquisitionQuality` enum.
const RESOLUTIONS: Resolution[] = ["720p", "1080p", "2160p"];

// The audio tiers the default profile may accept: the values `acquire.accepted_audio` takes. The sentence
// describing each is the interface's (`screens.profile.audioOptions`).
const AUDIO_OPTIONS = ["VF", "VOSTFR", "VO"];

// A medium's key, as a follow's operations take it: `<provider>:<providerId>`.
const FOLLOW_KEY = /^[a-z]+:[^:\s]+$/;

/** What a follow's screen holds unsaved: each field left out while nothing was picked for it. */
type FollowDraft = { floor?: Resolution | null; exception?: boolean };

/** Nothing picked: the stored values are drawn. */
const UNTOUCHED: FollowDraft = {};

/**
 * The words of the exception as it was saved.
 *
 * A SEARCH IS PROMISED ONLY WHERE A REQUEST WAITS: a follow up to date has none to search again.
 *
 * @param follow The follow the server answered.
 * @returns The translation key.
 */
export function exceptionSaved(follow: Pick<Schemas["Follow"], "subtitlesAccepted" | "askCounts">): string {
  if (follow.subtitlesAccepted !== true) return "screens.profile.savedNoException";
  return follow.askCounts === undefined ? "screens.profile.savedExceptionIdle" : "screens.profile.savedException";
}

/**
 * How many of a medium's listed releases a floor keeps.
 *
 * @param floor The floor, or null for none.
 * @param releases The releases on record for the medium.
 * @returns The count of releases at or above the floor.
 */
function countKept(floor: Resolution | null, releases: Release[]): number {
  const order: Record<string, number> = { "720p": 0, "1080p": 1, "2160p": 2 };
  return releases.filter(
    (release) => floor === null || order[release.resolution] >= order[floor],
  ).length;
}

/**
 * The screen's frame: its bar, its way back, and the body a profile draws.
 *
 * @param props.id The address the screen is opened at.
 * @param props.label What the bar names: a medium's title, or nothing for the default profile.
 * @param props.children The profile's body.
 */
function ProfileFrame({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: ReactNode;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`profile:${id}`}
      aria-label={label}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button
          className={backAction()}
          data-part="screen/back"
          onClick={() => bridge.back()}
        >
          <Icon paths={icons.left} />
          {t("screens.profile.back")}
        </button>
        <span className={screenBarNote()}>
          {label}
        </span>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div
          className={body()}
          data-part="surface/body"
          data-region="screen-profile/body"
        >
          {children}
          <button
            className={actionButton({ kind: "cardFoot" })}
            data-part="card/foot"
            data-ranking-editor=""
          >
            <Icon paths={icons.sort} />
            {t("screens.profile.rankingWeights")}
          </button>
        </div>
      </div>
    </section>
  );
}

/**
 * « Enregistrer », and what the server answered to the last press.
 *
 * @param props.offered Whether there is something to send.
 * @param props.saving Whether a write is under way.
 * @param props.outcome The last answer, in words, or null.
 * @param props.onSave The write.
 */
export function SaveAction({
  offered,
  saving,
  outcome,
  onSave,
}: {
  offered: boolean;
  saving: boolean;
  outcome: string | null;
  onSave: () => void;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  return (
    <>
      {outcome === null ? null : (
        <p className={ruleNote()} role="status" data-part="profile/outcome">
          {outcome}
        </p>
      )}
      <div className={sheetActions()} data-part="sheet/actions">
        <button
          className={actionButton({ kind: "panelAction", tone: "primary" })}
          data-part="sheet/action"
          data-tone="primary"
          data-save-profile=""
          disabled={!offered || saving}
          aria-busy={saving || undefined}
          onClick={onSave}
        >
          <Icon paths={icons.check} />
          {/* THE WRITE UNDER WAY IS SAID ON THE BUTTON THAT ASKED IT: disabled alone, it read as a tap not taken. */}
          {saving ? t("screens.profile.saving") : t("screens.profile.save")}
        </button>
      </div>
    </>
  );
}

/**
 * One follow's profile: the caller's own resolution floor, and whether this acquisition takes a VOSTFR release.
 *
 * @param props.subject The address: the follow's key, or a title one follow carries.
 */
function FollowProfile({ subject }: { subject: string }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const rights = useRights();
  const { follow, ambiguous, read: followsRead, failure: followsFailure } = useFollowAt(subject);
  const key = follow === undefined ? null : followKeyOf(follow);
  // A KEY NAMES NO MEDIUM TO A READER: the bar says the follow's title, and nothing until it is read.
  const title = follow?.title ?? (FOLLOW_KEY.test(subject) ? "" : subject);
  // WHAT IS IN FORCE is the server's: the highest floor among the requesters whose role holds the right.
  const settable =
    follow !== undefined &&
    key !== null &&
    rights.holds("acquisition.quality.own") &&
    isOwn(follow, rights);
  // THE FLOOR IS THE ACCOUNT'S OWN, the exception the acquisition's: an Admin who did not ask for it settles the
  // second alone, and the first would be refused.
  const ownFloor = settable && isRequester(follow, rights);
  const stored = (follow?.ownQuality ?? null) as Resolution | null;
  // THE CHOICE IS A DRAFT until « Enregistrer »: a field is left out while nothing was picked, and the stored one is
  // drawn. It outlives the screen (`lib/screen-draft.ts`): « Retour » asks what becomes of it.
  const address = `/quality/${subject}`;
  const [draft, setDraft] = useScreenDraft(address, UNTOUCHED);
  const storedException = follow?.subtitlesAccepted === true;
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);
  const chosen = draft.floor === undefined ? stored : draft.floor;
  const exception = draft.exception ?? storedException;
  const changes = settable ? Number(ownFloor && chosen !== stored) + Number(exception !== storedException) : 0;
  // FROM THE CACHE (invariant 4). THE MEDIUM'S RELEASES, not every release: the count is of what this medium was offered.
  const { data: listed } = useReleases(
    title ? baseTitle(title) : "",
    title ? [] : null,
  );
  const releases = listed ?? [];
  // NO FOLLOW STANDS AT THIS ADDRESS: the screen says so alone — no count of candidates that is never asked, no scope
  // nor rule of a follow that does not exist.
  const unfollowed = followsRead && follow === undefined && !ambiguous;

  // SAID TAKEN BY THE SAVE ITSELF: false keeps the reader here, the refusal said on the page.
  async function write(): Promise<boolean> {
    if (key === null) return false;
    // A NEW TRY CLEARS THE OLD ANSWER, on the screen and in the message: « le serveur a refusé » over a second
    // attempt still out was read as its answer.
    setOutcome(null);
    dropOutdated(toast?.read?.());
    setSaving(true);
    let taken = true;
    let left = draft;
    // ONE PRESS, ONE WRITE PER SETTING CHANGED, each with its own answer: a floor saved beside an exception
    // refused says both.
    const sentences: string[] = [];
    const said = (answered: QualitySaved, saved: (follow: Schemas["Follow"]) => string) =>
      answered.kind === "saved" ? saved(answered.follow) : answered.kind === "held" ? t("screens.profile.held") : answered.words;
    try {
      if (ownFloor && chosen !== stored) {
        const answered = await saveOwnQuality(client, key, chosen);
        taken = taken && answered.kind !== "refused";
        if (answered.kind === "saved") setDraft((left = { exception: left.exception }));
        sentences.push(said(answered, (now) =>
          t("screens.profile.savedFollow", { floor: now.quality ?? t("screens.profile.inForceDefault") })));
      }
      if (exception !== storedException) {
        const answered = await saveSubtitlesAccepted(client, key, exception);
        taken = taken && answered.kind !== "refused";
        if (answered.kind === "saved") setDraft((left = { floor: left.floor }));
        sentences.push(said(answered, (now) =>
          t(exceptionSaved(now))));
      }
    } finally {
      setSaving(false);
    }
    // TWO WRITES THAT WAIT FOR THE NETWORK ARE ONE SENTENCE.
    const words = [...new Set(sentences)].join(" ");
    setOutcome(words);
    toast?.show({ message: words });
    return taken;
  }
  const save = useDraftSaid(address, { nameKey: "screens.profile.name", waiting: changes, save: write });

  return (
    // A KEY NO STANDING FOLLOW CARRIES names no medium and is not the default profile: the bar says so, once the
    // follows were read, and nothing before. A TITLE NOTHING FOLLOWS is headed the same way: the page of one
    // unfollowed medium read « Média non suivi » by key and its name by title.
    <ProfileFrame id={subject} label={unfollowed ? t("screens.profile.unknownMedium") : title ? baseTitle(title) : ""}>
      <p className={qualityHint()}>
        {t("screens.profile.leadBefore")}{" "}
        <b>{t("screens.profile.leadEmphasis")}</b>{"\u00a0"}
        {t("screens.profile.leadAfter")}
      </p>
      {/* A FOLLOW'S NOTE NEEDS A FOLLOW: « Ce suivi règle… » stood above « Ce média n'est pas suivi ». */}
      {unfollowed ? null : <p className={qualityHint()}>{t("screens.profile.followNote")}</p>}

      {follow ? (
        <p className={qualityHint()} data-part="quality/in-force">
          {t("screens.profile.inForce", {
            floor: follow.quality ?? t("screens.profile.inForceDefault"),
          })}
          {storedException ? ` ${t("screens.profile.exceptionInForce")}` : ""}
        </p>
      ) : null}

      {settable ? (
        <div className={qualityGroup()}>
          {ownFloor ? (
            <>
              <h2 className={sectionHeading()} data-part="heading">
                {t("screens.profile.minResolution")}
              </h2>
              <p className={qualityHint()}>
                {t("screens.profile.minResolutionHint")}
              </p>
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
                  aria-checked={chosen === null}
                  data-qres=""
                  onClick={() => setDraft({ ...draft, floor: null })}
                >
                  <span className={optionMark({ kind: "radio" })} />
                  <span className={optionLabel({ wraps: true })}>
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
                    aria-checked={chosen === reso}
                    data-qres={reso}
                    onClick={() => setDraft({ ...draft, floor: reso })}
                  >
                    <span className={optionMark({ kind: "radio" })} />
                    <span className={optionLabel({ wraps: true })}>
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
            </>
          ) : (
            <p className={ruleNote()} data-part="profile/floor-not-own">{t("screens.profile.floorNotOwn")}</p>
          )}
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.profile.exceptionHeading")}
          </h2>
          <p className={qualityHint()}>{t("screens.profile.exceptionHint")}</p>
          <div className={optionList()} data-part="option/list">
            <button
              className={`${option()} check`}
              data-part="option"
              role="checkbox"
              aria-checked={exception}
              data-qexception=""
              onClick={() => setDraft({ ...draft, exception: !exception })}
            >
              <span className={optionMark({ kind: "check" })} />
              <span className={optionLabel({ wraps: true })}>
                {t("screens.profile.acceptSubtitles")}
                <small>{t("screens.profile.acceptSubtitlesHint")}</small>
              </span>
            </button>
          </div>
        </div>
      ) : followsFailure !== undefined ? (
        // THE FOLLOWS COULD NOT BE READ: said, and asked again (every active read is, `data-retry`).
        <SurfaceError subject={t("screens.acquisition.errorFollows")} failure={followsFailure} />
      ) : !followsRead ? <Reading /> : (
        // NO CONTROL WHERE NOTHING CAN BE SENT: the reason is said instead.
        <p className={ruleNote()} data-part="profile/not-settable">
          {t(
            ambiguous
              ? "screens.profile.ambiguous"
              : follow === undefined
                ? "screens.profile.notFollowed"
                : "screens.profile.notOwn",
          )}
        </p>
      )}

      {unfollowed ? null : <div className={factsPanel()} data-part="panel">
        <div className={keyValueRow()} data-part="key-value">
          <span>{t("screens.profile.candidatesKept")}</span>
          {/* NO FRACTION OVER AN EMPTY LIST (row 786 g): « 0 sur 0 » read as « the search found nothing » beside
              a card saying releases exist and none passes the profile — the list holds the candidates kept on
              record, and an empty one counts nothing. A read still out prints no figure at all (§ 13).
          */}
          <span data-part="profile/kept">
            {listed === undefined ? (
              ""
            ) : releases.length === 0 ? (
              t("screens.profile.noCandidates")
            ) : (
              <>
                {countKept(chosen, releases)} {t("screens.profile.outOf")}{" "}
                {releases.length}
              </>
            )}
          </span>
        </div>
        <div className={keyValueRow()} data-part="key-value">
          <span>{t("screens.profile.scope")}</span>
          <span>{t("screens.profile.scopeThisFollow")}</span>
        </div>
      </div>}

      {unfollowed ? null : <p className={ruleNote()}>{t("screens.profile.rulenote")}</p>}

      {settable ? (
        <SaveAction
          offered={changes > 0}
          saving={saving}
          outcome={outcome}
          onSave={() => void save()}
        />
      ) : null}
    </ProfileFrame>
  );
}

/** The default profile: the audio a release must carry, for every follow. */
function DefaultProfile() {
  const { t } = useTranslation();
  // THE PENDING EDITS ARE RÉGLAGES' OWN TABLE, mutated in place: the store's version is what redraws their readers.
  useStoreContent((content) => content.version);
  const setting = useAcceptedAudio();
  const writable = useRights().holds("configuration.write");
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);
  const door = pendingEdits();
  const pending = setting ? door?.pending(setting.identifier) : undefined;
  const accepted = Array.isArray(pending?.value)
    ? (pending.value as unknown[]).map(String)
    : (setting?.value ?? []);

  function toggle(tier: string): void {
    if (!setting || door === undefined) return;
    const next = AUDIO_OPTIONS.filter((one) =>
      one === tier ? !accepted.includes(one) : accepted.includes(one),
    );
    // THE SETTING HOLDS AT LEAST ONE TIER: the last one checked is not unchecked.
    if (next.length === 0) return;
    setOutcome(null);
    door.file(setting.identifier, next);
  }

  async function save(): Promise<void> {
    if (!setting || door === undefined) return;
    setOutcome(null);
    setSaving(true);
    try {
      // THE SAME WRITE RÉGLAGES MAKES: the file's edits over the digest it was read at. Each outcome has its
      // own sentence: a conflict is not a write that waits, and pressing again would never resolve it.
      setOutcome(defaultProfileSaid(await saveAcceptedAudio(setting.identifier)));
    } finally {
      setSaving(false);
    }
  }

  // THE SAVE IS RÉGLAGES' OWN, so it writes every edit waiting there, in every file: the screen says so before
  // the press rather than let its sentence speak of the profile alone.
  const others = (door?.waiting() ?? 0) - (pending === undefined ? 0 : 1);

  return (
    <ProfileFrame id={GLOBAL_PROFILE} label={t("screens.profile.defaultProfileHeading")}>
      <p className={qualityHint()}>
        {t("screens.profile.leadBefore")}{" "}
        <b>{t("screens.profile.leadEmphasis")}</b>{"\u00a0"}
        {t("screens.profile.leadAfter")}
      </p>
      <p className={qualityHint()}>{t("screens.profile.defaultNote")}</p>

      {setting === undefined ? <Reading /> : setting === null ? (
        <div data-part="profile/not-settable">
          <SurfaceError subject={t("screens.profile.audioSubject")} />
        </div>
      ) : !writable || door === undefined ? (
        // READ-ONLY: what is accepted is said, and no control is drawn.
        <p className={ruleNote()} data-part="profile/not-settable">
          {t("screens.profile.acceptedNow", { audio: accepted.join(", ") })}{" "}
          {t("screens.profile.readOnlyDefault")}
        </p>
      ) : (
        <div className={qualityGroup()}>
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.profile.audioTracks")}
          </h2>
          <p className={qualityHint()}>{t("screens.profile.audioHint")}</p>
          <p className={optionKind()}>{t("screens.profile.multiChoice")}</p>
          <div className={optionList()} data-part="option/list">
            {AUDIO_OPTIONS.map((tier) => {
              const checked = accepted.includes(tier);
              return (
                <button
                  key={tier}
                  className={`${option()} check`}
                  data-part="option"
                  role="checkbox"
                  aria-checked={checked}
                  // The only tier checked stays checked: the setting holds at least one.
                  disabled={checked && accepted.length === 1}
                  data-qaud={tier}
                  onClick={() => toggle(tier)}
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
      )}

      <div className={factsPanel()} data-part="panel">
        <div className={keyValueRow()} data-part="key-value">
          <span>{t("screens.profile.scope")}</span>
          <span>{t("screens.profile.scopeAllFollows")}</span>
        </div>
      </div>

      {setting && writable && door !== undefined && pending !== undefined && others > 0 ? (
        <p className={ruleNote()} data-part="profile/others">
          {t("screens.profile.othersToo", { count: others })}
        </p>
      ) : null}

      {setting && writable && door !== undefined ? (
        <SaveAction
          offered={pending !== undefined}
          saving={saving}
          outcome={outcome}
          onSave={() => void save()}
        />
      ) : null}
    </ProfileFrame>
  );
}

export function QualityScreen() {
  const { name: raw } = useParams({ from: "/quality/$name" });
  // Defensive: the door normalises on write, but an entry reached by a typed or bookmarked URL did not go through it.
  const id = raw.normalize("NFC");
  // THE GLOBAL PROFILE IS NO MEDIUM: it has no releases of its own, no follow, and its scope is every follow.
  return id === GLOBAL_PROFILE ? (
    <DefaultProfile />
  ) : (
    <FollowProfile subject={id} />
  );
}
