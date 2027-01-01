// design/src/features/releases/quality-screen.tsx
// The quality-profile screen (NOT the account page at `?page=profil`).
//
// IT OFFERS WHAT THE SERVER HOLDS, AND NOTHING ELSE. A follow's profile is the default one, and what this acquisition
// changes in it for itself alone, in one write (`setAcquisitionProfile`): a resolution floor, one per requester, the
// VOSTFR exception, and what it keeps to or puts first. The default profile, opened at `/quality/global`, is one
// configuration setting: the audio a release must carry (`acquire.accepted_audio`).
//
// « ENREGISTRER » SENDS, AND THE ANSWER IS SAID: the follow as the server answered it, with the floor in force;
// the configuration's own refusal; or that the write is held.
import { useState } from "react";
import type { TFunction } from "i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useParams, useSearch } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useReleases } from "./queries";
import { nothingSought } from "../../lib/follow-outcome";
import { useTakenBelow } from "./taken-below-read";
import { Icon } from "../../ui/icon";
import { type Release, type Resolution } from "../../features/releases/types";
import { useStoreContent } from "../../lib/store-access";
import {
  actionButton,
  factsPanel,
  keyValueRow,
  option,
  optionKind,
  optionLabel,
  optionList,
  optionMark,
  qualityHint,
  ruleNote,
  sectionHeading,
  sheetActions,
} from "../../ui/variants";
import { qualityGroup } from "../../features/releases/variants";
import { toast } from "../../lib/shell-doors";
import { dropOutdated } from "../../lib/act-taken";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { baseTitle } from "../../lib/titles";
import { useRights } from "../../lib/account";
import { isOwn, isRequester } from "../../lib/rights";
import { followKeyOf } from "../../lib/follow-key";
import {
  FOLLOW_KEY_ADDRESS,
  defaultProfileSaid,
  saveAcceptedAudio,
  saveProfile,
  type ProfileParts,
  useAcceptedAudio,
  useFollowAt,
  useHeldProfile,
} from "../../lib/own-quality";
import { pendingEdits } from "../../lib/pending-edits-door";
import { useDraftSaid, useScreenDraft } from "../../lib/screen-draft";
import type { Schemas } from "../../lib/contract-schemas";
import type { MediaKind } from "../../lib/held-identity";
import { overrideWords, restricts, sameOverride, type ProfileOverride } from "../../lib/profile-override";
import { AddProfile } from "./profile-add";
import { ExceptionChoice, FloorChoice, OverrideChoices, ProfileApplied, underFloor, type ProfileDraft } from "./profile-choices";
import { ProfileFrame } from "./profile-frame";
import { onceAGesture } from "../../lib/one-gesture";

/** What says when a follow is searched next: a sentence, or null while the schedule is unread. */
export type NextSearchSaid = (follow: Partial<Schemas["Follow"]> & { status: string }) => string | null;

// The id the GLOBAL profile is opened under (`/quality/global`): the filter that holds for every follow. It is an
// address, not a name — the header says « profil par défaut », in the operator's words.
const GLOBAL_PROFILE = "global";

// The audio tiers the default profile may accept: the values `acquire.accepted_audio` takes. The sentence
// describing each is the interface's (`screens.profile.audioOptions`).
const AUDIO_OPTIONS = ["VF", "VOSTFR", "VO"];

/** Nothing picked: the stored values are drawn. */
const UNTOUCHED: ProfileDraft = {};
/** A follow that changes nothing in the profile. One object, the same at every render. */
const NOTHING: ProfileOverride = {};

/**
 * What a save says: each part written, as the server now holds it, and what the change made it search again.
 *
 * A SEARCH IS SAID ONLY WHERE THE SERVER MADE A REQUEST DUE: those the profile had refused. Every other keeps its hour,
 * and where something is still sought that hour is said: « Enregistré » alone read as a search under way.
 *
 * @param sent What was written.
 * @param before The follow as it stood.
 * @param now The follow the server answered.
 * @param t The catalogue.
 * @param below Whether something of the show is already taken or held below the floor written (`taken-below.ts`).
 * @param nextSaid Says when a follow is searched next.
 * @returns The sentences.
 */
export function profileSaved(
  sent: ProfileParts, before: Partial<Schemas["Follow"]>, now: Partial<Schemas["Follow"]>, t: TFunction,
  below = false, nextSaid?: NextSearchSaid,
): string {
  const changes = overrideWords(now.profileOverride, t);
  const searched = (before.refusedByProfile ?? 0) > (now.refusedByProfile ?? 0);
  const follow = { ...before, ...now };
  const next = searched || follow.status === undefined || nothingSought(follow.status) ? null
    : nextSaid?.({ ...follow, status: follow.status }) ?? null;
  return [
    t("screens.profile.saved"),
    sent.floor === undefined ? "" : t("screens.profile.savedFloor", { floor: now.quality ?? t("screens.profile.inForceDefault") }),
    sent.floor === undefined || !below ? "" : t("screens.profile.takenStays"),
    sent.subtitlesAccepted === undefined ? ""
      : t(now.subtitlesAccepted === true ? "screens.profile.savedException" : "screens.profile.savedNoException"),
    sent.override === undefined ? ""
      : changes === "" ? t("screens.profile.savedNoOverride") : t("screens.profile.savedOverride", { changes }),
    searched ? t("screens.profile.searchedAgain") : "",
    next ?? "",
  ].filter((one) => one !== "").join(" ");
}

/**
 * Whether a floor chosen may move the one in force, which is the highest among the requesters'.
 *
 * @param chosen The floor chosen, or null.
 * @param follow The follow.
 * @returns False when another requester's higher floor stands whatever this one becomes.
 */
export function floorMoves(chosen: Resolution | null, follow: Pick<Schemas["Follow"], "ownQuality" | "quality">): boolean {
  const order = [null, "720p", "1080p", "2160p"];
  const inForce = order.indexOf(follow.quality ?? null);
  return order.indexOf(follow.ownQuality ?? null) === inForce || order.indexOf(chosen) > inForce;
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
 * One follow's profile, or that of a season asked once: the caller's own resolution floor, what the acquisition keeps
 * to, and whether it takes a VOSTFR release.
 *
 * @param props.subject The address: the follow's key, or a title one follow carries.
 */
function FollowProfile({ subject, useNextSearchSaid }: { subject: string; useNextSearchSaid: () => NextSearchSaid }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const rights = useRights();
  const { follow, ambiguous, request, read: followsRead, failure: followsFailure } = useFollowAt(subject);
  const key = follow === undefined ? null : followKeyOf(follow);
  // A KEY NAMES NO MEDIUM TO A READER: the bar says the follow's title, and nothing until it is read.
  const title = follow?.title ?? (FOLLOW_KEY_ADDRESS.test(subject) ? "" : subject);
  // WHAT IS IN FORCE is the server's: the highest floor among the requesters whose role holds the right.
  const settable =
    follow !== undefined &&
    key !== null &&
    rights.holds("acquisition.quality.own") &&
    isOwn(follow, rights);
  // THE FLOOR IS THE ACCOUNT'S OWN, the exception the acquisition's: an Admin who did not ask for it settles the
  // second alone, and the first would be refused.
  const ownFloor = settable && isRequester(follow, rights);
  // A SAVE THE NETWORK HAS NOT TAKEN YET IS WHAT STANDS HERE: drawn, and what the next change is made over.
  const [waiting, rereadWaiting] = useHeldProfile(key);
  const own = (follow?.ownQuality ?? null) as Resolution | null;
  const stored = waiting?.floor === undefined ? own : waiting.floor as Resolution | null;
  // THE CHOICE IS A DRAFT until « Enregistrer »: a field is left out while nothing was picked, and the stored one is
  // drawn. It outlives the screen (`lib/screen-draft.ts`): « Retour » asks what becomes of it.
  const address = `/quality/${subject}`;
  const [draft, setDraft] = useScreenDraft(address, UNTOUCHED);
  const storedException = waiting?.subtitlesAccepted ?? follow?.subtitlesAccepted === true;
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);
  const chosen = draft.floor === undefined ? stored : draft.floor;
  const exception = draft.exception ?? storedException;
  const storedOverride = waiting?.override ?? follow?.profileOverride ?? NOTHING;
  const override = draft.override ?? storedOverride;
  const overrideMoved = !sameOverride(override, storedOverride);
  const changesProfile = (ownFloor && chosen !== null) || exception || !sameOverride(override, NOTHING);
  const changes = settable
    ? Number(ownFloor && chosen !== stored) + Number(exception !== storedException) + Number(overrideMoved) : 0;
  // WHAT THE SAVE STARTS IS SAID BEFORE IT: the requests the profile refused are searched at once, and downloaded.
  const searches = changes > 0 && (exception !== storedException || overrideMoved || floorMoves(chosen, follow!))
    ? follow?.refusedByProfile ?? 0 : 0;
  // THE FLOOR IN FORCE is the highest among the requesters': one's own lower one is not what applies.
  const inForce = follow === undefined || chosen === own || !floorMoves(chosen, follow) ? follow?.quality ?? null : chosen;
  // FROM THE CACHE (invariant 4). THE MEDIUM'S RELEASES, not every release: the count is of what this medium was offered.
  const { data: listed } = useReleases(
    title ? baseTitle(title) : "",
    title ? [] : null,
  );
  const releases = listed ?? [];
  const nextSaid = useNextSearchSaid();
  // WHAT IS ALREADY TAKEN OR HELD STAYS: a floor raised over it is said not to ask for it again.
  const keptBelow = useTakenBelow(follow);
  // NO FOLLOW STANDS AT THIS ADDRESS: the screen says so alone — no count of candidates that is never asked, no scope
  // nor rule of a follow that does not exist.
  const unfollowed = followsRead && follow === undefined && !ambiguous;

  // A NEW CHOICE CLEARS THE LAST ANSWER: « Enregistré » under a change that is not read as its own.
  const choose = (next: ProfileDraft) => {
    setOutcome(null);
    setDraft(next);
  };

  // SAID TAKEN BY THE SAVE ITSELF: false keeps the reader here, the refusal said on the page.
  async function write(): Promise<boolean> {
    if (key === null) return false;
    // A NEW TRY CLEARS THE OLD ANSWER, on the screen and in the message: « le serveur a refusé » over a second
    // attempt still out was read as its answer.
    setOutcome(null);
    dropOutdated(toast?.read?.());
    setSaving(true);
    // ONE PRESS, ONE WRITE of everything changed, read by one search.
    const parts: ProfileParts = {
      ...(ownFloor && chosen !== stored ? { floor: chosen } : {}),
      ...(exception !== storedException ? { subtitlesAccepted: exception } : {}),
      ...(overrideMoved ? { override } : {}),
    };
    let words: string;
    let taken: boolean;
    try {
      const answered = await saveProfile(client, key, parts);
      taken = answered.kind !== "refused";
      if (answered.kind === "held") await rereadWaiting();
      if (taken) setDraft(UNTOUCHED);
      words = answered.kind === "saved" ? profileSaved(parts, follow ?? {}, answered.follow, t, keptBelow(answered.follow.quality), nextSaid)
        : answered.kind === "held" ? t("screens.profile.held") : answered.words;
    } finally {
      setSaving(false);
    }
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
      {/* A FOLLOW'S NOTE NEEDS A FOLLOW: « Ce suivi règle… » stood above « Ce média n'est pas suivi ». */}
      {unfollowed ? null : <p className={qualityHint()}>{t(request ? "screens.profile.requestNote" : "screens.profile.followNote")}</p>}

      {follow ? (
        <p className={qualityHint()} data-part="quality/in-force">
          {t("screens.profile.inForce", {
            floor: follow.quality ?? t("screens.profile.inForceDefault"),
          })}
        </p>
      ) : null}
      {/* WHICH PROFILE APPLIES, AND WHAT THIS TITLE CHANGES IN IT: what is ticked now, for who may settle it. */}
      {follow ? (
        <ProfileApplied floor={inForce} exception={exception} override={override} />
      ) : null}

      {settable ? (
        <div className={qualityGroup()}>
          {ownFloor ? (
            <FloorChoice floor={chosen} onChoose={(next) => choose({ ...draft, floor: next, ...(underFloor(override, next) === override ? {} : { override: underFloor(override, next) }) })} />
          ) : (
            <p className={ruleNote()} data-part="profile/floor-not-own">{t(request ? "screens.profile.requestFloorNotOwn" : "screens.profile.floorNotOwn")}</p>
          )}
          <p className={qualityHint()} data-part="profile/shared">{t("screens.profile.shared")}</p>
          <OverrideChoices override={override} floor={ownFloor ? chosen : null} onChange={(next) => choose({ ...draft, override: next })} />
          <ExceptionChoice accepted={exception} onChoose={(accepted) => choose({ ...draft, exception: accepted })} />
          {changesProfile ? (
            <button
              className={actionButton({ kind: "cardFoot" })}
              data-part="card/foot"
              data-profile-reset=""
              onClick={() => choose({ ...(ownFloor ? { floor: null } : {}), exception: false, override: NOTHING })}
            >
              {t("screens.profile.backToProfile")}
            </button>
          ) : null}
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
                : request ? "screens.profile.requestNotOwn" : "screens.profile.notOwn",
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
            ) : restricts(override) ? (
              // A LISTED RELEASE DOES NOT SAY ITS CODEC, NOR EVERY TRACK: the search counts what the title's choices
              // keep, saved or not, never this page.
              t("screens.profile.countedAtSearch")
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
          <span>{t(request ? "screens.profile.scopeThisRequest" : "screens.profile.scopeThisFollow")}</span>
        </div>
      </div>}

      {unfollowed ? null : <p className={ruleNote()}>{t(request ? "screens.profile.requestRulenote" : "screens.profile.rulenote")}</p>}

      {/* A REPLACEMENT TAKES A BETTER VERSION, or any where the one in place was never read: the title's profile only narrows that. */}
      {follow?.replacing === true ? (
        <p className={ruleNote()} data-part="profile/replacing">{t("screens.profile.replacing")}</p>
      ) : null}
      {settable && searches > 0 ? (
        <p className={ruleNote()} data-part="profile/searches">{t("screens.profile.startsSearch", { count: searches })}</p>
      ) : null}
      {settable ? (
        <SaveAction
          offered={changes > 0}
          saving={saving}
          outcome={outcome ?? (waiting === undefined ? null : t("screens.profile.held"))}
          onSave={() => void onceAGesture(`save:${address}`, save)}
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
          onSave={() => void onceAGesture("save:accepted-audio", save)}
        />
      ) : null}
    </ProfileFrame>
  );
}

/**
 * A medium's profile: its follow's, or the one it is about to be added with.
 *
 * A SEASON ASKED ONCE FOLLOWS NOTHING: at the add address the form that follows stays, for whoever reaches it, over
 * the request's choices when they are its asker. The request's own page is the one its card opens.
 *
 * THE ADDRESS NAMES THE MEDIUM TO ADD (`?title=&kind=`) where the act came from what is not followed yet. Once its
 * follow is read back, the same address is the follow's own page.
 *
 * @param props.subject The address: the medium's key, or a title one follow carries.
 * @param props.title The title to add, when the address says one.
 * @param props.kind Its kind.
 * @param props.useNextSearchSaid Reads what says when a follow is searched next.
 */
function MediumProfile({ subject, title, kind, useNextSearchSaid }: {
  subject: string; title?: string; kind?: MediaKind; useNextSearchSaid: () => NextSearchSaid;
}) {
  const { follow, request, read } = useFollowAt(subject, kind);
  const rights = useRights();
  // THE REQUEST'S CHOICES ARE SHOWN AS THEIRS to who made it alone: another member's follow starts from the profile.
  const held = request === true && follow !== undefined && isRequester(follow, rights)
    ? {
      floor: (follow.ownQuality ?? null) as Resolution | null,
      exception: follow.subtitlesAccepted === true,
      override: follow.profileOverride ?? NOTHING,
    }
    : undefined;
  // A FOLLOW THE CACHE HOLDS FROM THE TAP carries no date: the server has not answered it yet.
  const served = request !== true && follow?.addedAt !== undefined;
  return title !== undefined && kind !== undefined && read && !served && FOLLOW_KEY_ADDRESS.test(subject)
    ? <AddProfile medium={{ key: subject, title, kind }} listed={request !== true && follow !== undefined} held={held} />
    : <FollowProfile subject={subject} useNextSearchSaid={useNextSearchSaid} />;
}

/**
 * The quality profile's screen: the default profile's, or a medium's.
 *
 * @param useNextSearchSaid Reads what says when a follow is searched next: Acquisition's words, which the route hands
 *     over (invariant 7). A hook, so that the default profile, which has no follow, reads no schedule.
 * @returns The screen.
 */
export function QualityScreen({ useNextSearchSaid }: { useNextSearchSaid: () => NextSearchSaid }) {
  const { name: raw } = useParams({ from: "/quality/$name" });
  const { title, kind } = useSearch({ from: "/quality/$name" });
  // Defensive: the door normalises on write, but an entry reached by a typed or bookmarked URL did not go through it.
  const id = raw.normalize("NFC");
  // THE GLOBAL PROFILE IS NO MEDIUM: it has no releases of its own, no follow, and its scope is every follow.
  return id === GLOBAL_PROFILE ? (
    <DefaultProfile />
  ) : (
    <MediumProfile subject={id} title={title} kind={kind} useNextSearchSaid={useNextSearchSaid} />
  );
}
