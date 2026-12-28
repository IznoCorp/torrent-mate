// THE PROFILE OF A TITLE NOT FOLLOWED YET, chosen before it is added, so that its first search reads it.
//
// THE ACT IS THE FOLLOWS' OWN VERB (`data-follow`), as the media sheet's button takes it, with the choices beside it: one
// create carries both, so the title is never searched under the profile it was meant to change. What says that the add
// is out, refused or kept for the network is that verb's.
//
// A FORM: what is ticked here is nothing yet, and only its button creates.
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useRights } from "../../lib/account";
import { isAddKept, isAddOut } from "../../lib/adds-out";
import { sameOverride, type ProfileOverride } from "../../lib/profile-override";
import { sayDrawn, useScreenDraft } from "../../lib/screen-draft";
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

/**
 * What the create carries of the choices, as the contract's `ChosenProfile`.
 *
 * @param draft The choices.
 * @returns Them, or undefined when nothing was changed: the title then follows the profile.
 */
export function chosenProfile(draft: ProfileDraft): Record<string, unknown> | undefined {
  const chosen = {
    ...(draft.floor == null ? {} : { floor: draft.floor }),
    ...(draft.exception === true ? { subtitlesAccepted: true } : {}),
    ...(draft.override === undefined || sameOverride(draft.override, NOTHING) ? {} : { override: draft.override }),
  };
  return Object.keys(chosen).length === 0 ? undefined : chosen;
}

/**
 * The profile screen of a title about to be added.
 *
 * @param props.medium The title.
 * @param props.listed Whether the follows already hold it: added, its follow not read back yet.
 */
export function AddProfile({ medium, listed }: { medium: AddedMedium; listed: boolean }) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  const rights = useRights();
  // THE ADD UNDER WAY IS THE STORE'S TO SAY: its version redraws the button at the tap, and at the answer.
  useStoreContent((content) => content.version);
  const address = `/quality/${medium.key}`;
  const [draft, setDraft] = useScreenDraft(address, UNTOUCHED);
  const chosen = chosenProfile(draft);
  const film = medium.kind === "movie";
  const [provider, id] = medium.key.split(":");
  const named = { title: medium.title, kind: medium.kind, ids: { [provider]: id } };
  const out = isAddOut(named);
  const kept = !out && isAddKept(named);
  const asked = out || kept || listed;
  const waiting = asked || chosen === undefined ? 0 : Object.keys(chosen).length;
  useEffect(() => sayDrawn(address, { nameKey: "screens.profile.name", waiting }));

  const floor = draft.floor ?? null;
  const override = draft.override ?? NOTHING;
  const verb = `screens.add.verb.${
    out ? (film ? "adding" : "following") : kept ? (film ? "addKept" : "followKept") : film ? "added" : "followed"}`;
  return (
    <ProfileFrame id={medium.key} label={medium.title}>
      <p className={qualityHint()}>{t(film ? "screens.profile.addFilmNote" : "screens.profile.addShowNote")}</p>
      {!rights.holds("acquisition.quality.own") || !rights.holds("acquisition.request") ? (
        <p className={ruleNote()} data-part="profile/not-settable">{t("screens.profile.addNotOwn")}</p>
      ) : (
        <>
          <ProfileApplied floor={floor} exception={draft.exception === true} override={override} />
          <div className={qualityGroup()} inert={asked}>
            <FloorChoice floor={floor} onChoose={(next) => setDraft({ ...draft, floor: next, override: underFloor(override, next) })} />
            <OverrideChoices override={override} floor={floor} onChange={(next) => setDraft({ ...draft, override: next })} />
            <ExceptionChoice accepted={draft.exception === true} onChoose={(accepted) => setDraft({ ...draft, exception: accepted })} />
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
