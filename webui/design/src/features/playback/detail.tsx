// The detail of a playback and of a viewing: one drawing for the phone (a screen, a panel) and the desktop (beside the
// list). NOTHING IS COMMANDED HERE: the remote's controls are lot 2's, and will stand between the place and the facts,
// with « Arrêter la lecture » under « Voir la fiche ».
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { dayStampOf, timeOfDay } from "../../lib/clock";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Chip } from "../../ui/chip";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { Icon } from "../../ui/icon";
import { actionButton, factList, guidance, sectionHeading, sheetActions } from "../../ui/variants";
import { ContinueButton } from "./continue-on";
import { instantOf } from "./grouping";
import { Artwork, Face, Place } from "./parts";
import { sameMediumQuery } from "./queries";
import { detailHead, detailPoster, detailTitle, who } from "./variants";
import { dateOf, deviceOf, lengthOf, nameOf, rateOf, sendingOf, subOf, titleOf } from "./words";

const say = "screens.playback.";

/** What the medium is, who, and on what. */
function DetailHead({ played, person, on, chip }: {
  played: Schemas["MediumPlayed"];
  person: Schemas["Person"];
  on?: string;
  chip?: ReactElement;
}): ReactElement {
  return (
    <div className={detailHead()} data-part="playback/head">
      <span className={detailPoster()}><Artwork played={played} /></span>
      <div className="min-w-0">
        <h2 className={detailTitle()}>{titleOf(played)}</h2>
        <span className="block mt-2 text-3 text-muted-foreground">{subOf(played)}</span>
        <span className={who()}><Face person={person} /><span>{nameOf(person)}</span></span>
        {on === undefined ? null : <span className="block mt-2 text-2 text-muted-foreground" data-part="playback/on">{on}</span>}
        {chip === undefined ? null : <span className="block mt-3">{chip}</span>}
      </div>
    </div>
  );
}

/** A list of facts, each a name and its value. */
function Facts({ rows }: { rows: FactRow[] }): ReactElement {
  return <ol className={factList()} data-part="playback/facts"><FactRows rows={rows} /></ol>;
}

/** « Voir la fiche », or why there is none. */
function SheetAct({ played }: { played: Schemas["MediumPlayed"] }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  if (!played.medium) return <p className={guidance()} data-part="playback/gone">{t(`${say}gone`)}</p>;
  return (
    <div className={sheetActions({})}>
      <button className={actionButton({ kind: "panelAction" })} data-part="playback/see"
        data-title={titleOf(played)} data-poster={played.poster ?? undefined}
        data-playback-sheet={`${played.kind === "movie" ? "movie" : "show"}:${played.medium.provider}:${played.medium.providerId}`}>
        <Icon paths={icons.eye} />
        {t(`${say}see`)}
      </button>
    </div>
  );
}

/** The facts of what plays. */
export function PlaybackDetail({ playback, now }: { playback: Schemas["Playback"]; now: number }): ReactElement {
  const { t } = useTranslation();
  const { atHome, delivery, reason, kbps, startedAt } = playback;
  const rows: FactRow[] = [
    { fact: "sending", label: t(`${say}sending`), value: sendingOf(delivery, playback.resolutionFrom, playback.resolutionTo) },
    ...(reason ? [{ fact: "why", label: t(`${say}why`), value: t(`${say}reason.${reason}`), valueWraps: true }] : []),
    ...(kbps == null ? [] : [{ fact: "bitrate", label: t(`${say}bitrate`), value: rateOf(kbps) }]),
    ...(atHome == null ? [] : [{ fact: "network", label: t(`${say}network`), value: t(`${say}${atHome ? "home" : "outsideHome"}`) }]),
    ...(startedAt == null ? [] : [{ fact: "started", label: t(`${say}started`), value: timeOfDay(startedAt) }]),
  ];
  return (
    <div className="flex flex-col gap-7" data-part="playback/detail">
      <DetailHead played={playback.played} person={playback.person} on={deviceOf(playback.device)}
        chip={playback.state === "paused" ? <Chip tone="warning" label={t(`${say}paused`)} /> : undefined} />
      <Place playback={playback} now={now} detail />
      <Facts rows={rows} />
      {playback.stoppable && playback.device ? (
        <ContinueButton source={{
          deviceId: playback.device.id, name: deviceOf(playback.device), title: titleOf(playback.played), playId: playback.playId,
        }} />
      ) : null}
      <SheetAct played={playback.played} />
    </div>
  );
}

/** The other viewings of one film or episode by one person, under the facts of one; none of a medium not known. */
function SameTitle({ viewing }: { viewing: Schemas["Viewing"] }): ReactElement | null {
  const { t } = useTranslation();
  const { medium, kind, season, episode } = viewing.played;
  const read = useQuery(sameMediumQuery(viewing.person.id, medium, kind));
  // THE SERVER ANSWERS THE MEDIUM BY ITS IDS; of a show, the episode is picked here.
  const others = (read.data?.viewings ?? []).filter((one) => one.id !== viewing.id
    && one.played.season === season && one.played.episode === episode);
  if (others.length === 0) return null;
  return (
    <div className="flex flex-col gap-4" data-part="playback/same-title">
      <h3 className={sectionHeading()}>{t(`${say}sameTitle`)}</h3>
      <Facts rows={others.map((one) => ({
        fact: `viewing-${one.id}`,
        label: dateOf(instantOf(one)),
        value: t(`${say}${one.startedAt == null ? "seenBare" : one.finished ? "seenWhole" : "seenPart"}`),
      }))} />
    </div>
  );
}

/**
 * The facts of one viewing.
 *
 * @param props.bare Without its head, for a panel that draws the title itself.
 */
export function ViewingDetail({ viewing, bare = false }: { viewing: Schemas["Viewing"]; bare?: boolean }): ReactElement {
  const { t } = useTranslation();
  const { startedAt, endedAt, watchedSeconds, durationSeconds, atHome, delivery, meanKbps, marked } = viewing;
  const heard = startedAt != null;
  const rows: FactRow[] = [
    ...(heard ? [{ fact: "started", label: t(`${say}started`), value: dayStampOf(startedAt) }] : []),
    ...(endedAt == null ? [] : [{
      fact: "ended",
      label: t(`${say}${heard ? "ended" : "watched"}`),
      value: heard ? timeOfDay(endedAt) : dayStampOf(endedAt),
    }]),
    ...(watchedSeconds == null ? [] : [{
      fact: "watched",
      label: t(`${say}watched`),
      value: durationSeconds
        ? t(`${say}watchedOf`, { watched: lengthOf(watchedSeconds), total: lengthOf(durationSeconds) })
        : lengthOf(watchedSeconds),
    }]),
    { fact: "device", label: t(`${say}device`), value: deviceOf(viewing.device) },
    ...(atHome == null ? [] : [{ fact: "network", label: t(`${say}network`), value: t(`${say}${atHome ? "home" : "outsideHome"}`) }]),
    ...(delivery ? [{ fact: "sending", label: t(`${say}sending`), value: sendingOf(delivery, viewing.resolutionFrom, viewing.resolutionTo) }] : []),
    ...(meanKbps == null ? [] : [{ fact: "bitrate", label: t(`${say}meanBitrate`), value: rateOf(meanKbps) }]),
  ];
  const chip = marked
    ? <Chip tone="neutral" wraps label={t(`${say}marked`, { count: 1 })} />
    : viewing.finished ? undefined : <Chip tone="warning" label={t(`${say}notFinished`)} />;
  return (
    <div className="flex flex-col gap-7" data-part="playback/detail">
      {bare ? (
        <span className={who()}><Face person={viewing.person} /><span>{nameOf(viewing.person)}</span>{chip}</span>
      ) : <DetailHead played={viewing.played} person={viewing.person} chip={chip} />}
      <Facts rows={rows} />
      <SameTitle viewing={viewing} />
      {heard || marked ? null : <p className={guidance()} data-part="playback/before">{t(`${say}before`)}</p>}
      <SheetAct played={viewing.played} />
    </div>
  );
}
