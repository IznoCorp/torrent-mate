// THE PROFILE OF A TITLE NOT FOLLOWED YET, chosen before it is added, so that its first search reads it.
//
// THE ACT IS THE FOLLOWS' OWN VERB (`data-follow`), as the media sheet's button takes it, with the choices beside it: one
// create carries both, so the title is never searched under the profile it was meant to change. What says that the add
// is out, refused or kept for the network is that verb's.
//
// A FORM: what is ticked here is nothing yet, and only its button creates.
//
// IT OFFERS NOTHING THE SERVER DROPS: who joins a follow or a request that stands already sets their own floor alone,
// so the sources, codecs, tracks and VOSTFR in force are said, never offered.
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useRights } from "../../lib/account";
import { isAddKept, isAddOut } from "../../lib/adds-out";
import { sameOverride, type ProfileOverride } from "../../lib/profile-override";
import { useGeneralProfile, useJoinedProfile } from "../../lib/own-quality";
import { sayDrawn, useScreenDraft } from "../../lib/screen-draft";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { useStoreContent } from "../../lib/store-access";
import { Icon } from "../../ui/icon";
import { actionButton, qualityHint, ruleNote, sheetActions } from "../../ui/variants";
import { ExceptionChoice, FloorChoice, OverrideChoices, ProfileApplied, underFloor, type ProfileDraft } from "./profile-choices";
import { ProfileFrame } from "./profile-frame";
import { qualityGroup } from "./variants";

/** The medium an add's profile is chosen for: its key, its title, and whether it is a film. */
export type AddedMedium = { key: string; title: string; kind: "movie" | "show" };

/** Nothing picked: the profile applies as it is. */
const UNTOUCHED: ProfileDraft = {};
const NOTHING: ProfileOverride = {};

/** What already stands for the adder on the medium: the choices of their own season asked once. */
export type HeldChoices = Required<ProfileDraft>;

/** Nothing stands: the profile applies as it is. */
const UNHELD: HeldChoices = { floor: null, exception: false, override: NOTHING };

/**
 * What the create carries of the choices, as the contract's `ChosenProfile`.
 *
 * A PART LEFT OUT IS LEFT AS IT IS by the server: one taken back from what stands is sent cleared.
 *
 * @param draft The choices.
 * @param held What already stands.
 * @returns Them, or undefined when nothing was changed: the title then follows what stands.
 */
export function chosenProfile(draft: ProfileDraft, held: HeldChoices = UNHELD): Record<string, unknown> | undefined {
  const chosen = {
    ...(draft.floor === undefined || draft.floor === held.floor ? {} : { floor: draft.floor }),
    ...(draft.exception === undefined || draft.exception === held.exception ? {} : { subtitlesAccepted: draft.exception }),
    ...(draft.override === undefined || sameOverride(draft.override, held.override) ? {} : { override: draft.override }),
  };
  return Object.keys(chosen).length === 0 ? undefined : chosen;
}

/**
 * The profile screen of a title about to be added.
 *
 * @param props.medium The title.
 * @param props.listed Whether the follows already hold it: added, its follow not read back yet.
 * @param props.held What already stands for the reader, drawn until they change it.
 */
export function AddProfile({ medium, listed, held = UNHELD }: { medium: AddedMedium; listed: boolean; held?: HeldChoices }) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  const rights = useRights();
  // THE ADD UNDER WAY IS THE STORE'S TO SAY: its version redraws the button at the tap, and at the answer.
  useStoreContent((content) => content.version);
  const address = `/quality/${medium.key}`;
  const [draft, setDraft] = useScreenDraft(address, UNTOUCHED);
  const { data: joined, isError, error } = useJoinedProfile(medium.key, medium.kind);
  const { data: general, isError: generalFailed, error: generalFailure } = useGeneralProfile();
  const joins = joined?.joins === true;
  // WHO JOINS sends their floor alone, whatever a draft made before holds.
  const chosen = chosenProfile(joins ? { floor: draft.floor } : draft, held);
  const film = medium.kind === "movie";
  const [provider, id] = medium.key.split(":");
  const named = { title: medium.title, kind: medium.kind, ids: { [provider]: id } };
  const out = isAddOut(named);
  const kept = !out && isAddKept(named);
  const asked = out || kept || listed;
  const waiting = asked || chosen === undefined ? 0 : Object.keys(chosen).length;
  useEffect(() => sayDrawn(address, { nameKey: "screens.profile.name", waiting }));

  const floor = draft.floor === undefined ? held.floor : draft.floor;
  const override = joins ? joined.override : draft.override ?? held.override;
  const exception = joins ? joined.subtitlesAccepted : draft.exception ?? held.exception;
  const verb = `screens.add.verb.${
    out ? (film ? "adding" : "following") : kept ? (film ? "addKept" : "followKept") : film ? "added" : "followed"}`;
  return (
    <ProfileFrame id={medium.key} label={medium.title}>
      <p className={qualityHint()}>{t(film ? "screens.profile.addFilmNote" : "screens.profile.addShowNote")}</p>
      {!rights.holds("acquisition.quality.own") || !rights.holds("acquisition.request") ? (
        <p className={ruleNote()} data-part="profile/not-settable">{t("screens.profile.addNotOwn")}</p>
      ) : isError && joined === undefined ? (
        <SurfaceError subject={t("screens.acquisition.errorFollows")} failure={error ?? undefined} />
      ) : generalFailed && general === undefined ? (
        <SurfaceError subject={t("screens.profile.generalSubject")} failure={generalFailure ?? undefined} />
      ) : joined === undefined || general === undefined ? <Reading /> : (
        <>
          <ProfileApplied floor={floor} exception={exception} override={override} general={general} />
          <div className={qualityGroup()} inert={asked}>
            <FloorChoice floor={floor} general={general.minResolution} onChoose={(next) => setDraft(joins ? { floor: next }
              : { ...draft, floor: next, override: underFloor(override, next ?? general.minResolution) })} />
            {joins ? <p className={ruleNote()} data-part="profile/joined">{t("screens.profile.joinedChoices")}</p> : (
              <>
                <OverrideChoices override={override} floor={floor ?? general.minResolution} general={general} onChange={(next) => setDraft({ ...draft, override: next })} />
                <ExceptionChoice accepted={exception} onChoose={(accepted) => setDraft({ ...draft, exception: accepted })} />
              </>
            )}
          </div>
          {asked ? null : <p className={ruleNote()} data-part="profile/searches">{t("screens.profile.addStartsSearch")}</p>}
          <div className={sheetActions()} data-part="sheet/actions">
            <button
              className={actionButton({ kind: "panelAction", tone: "primary" })}
              data-part="sheet/action"
              data-tone="primary"
              data-follow={medium.title}
              data-fkind={medium.kind}
              data-follow-ids={JSON.stringify(named.ids)}
              data-follow-profile={chosen === undefined ? undefined : JSON.stringify(chosen)}
              disabled={asked}
              aria-busy={out || undefined}
            >
              {asked ? null : <Icon paths={icons.plus} />}
              {asked ? t(verb) : t(film ? "screens.profile.addFilm" : "screens.profile.followShow")}
            </button>
          </div>
        </>
      )}
    </ProfileFrame>
  );
}
