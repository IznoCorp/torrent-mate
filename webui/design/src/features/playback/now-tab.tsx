// « En cours »: what plays now, and when nothing does, the latest viewings.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { momentOf } from "../../lib/clock";
import { useUiState, writeUiState } from "../../lib/store-access";
import { SplitView } from "../../ui/split-view";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { emptyNote, sectionHeading } from "../../ui/variants";
import { PlaybackDetail } from "./detail";
import { grouped } from "./grouping";
import { useNow } from "./parts";
import { LATEST, latestQuery, playbacksQuery } from "./queries";
import { PlaybackRow, ViewingRow } from "./rows";
import { headingLine, rows } from "./variants";
import { useKeptOrder } from "./kept-order";
import { TelevisionCards } from "./remote-cards";
import { chooseDevice, useRemoteState } from "./remote-session";
import { openRemote } from "./remote-start";
import { RemoteView } from "./remote-view";
import { televisionOf, useTelevisions } from "./use-remote";

/** The latest viewings, under an « En cours » with nothing in it. */
function Latest(): ReactElement | null {
  const { t } = useTranslation();
  const read = useQuery(latestQuery);
  if (read.isError) {
    return <SurfaceError subject={t("screens.playback.historySubject")} failure={read.error} onRetry={() => void read.refetch()} />;
  }
  if (!read.data?.viewings.length) return null;
  return (
    <div className="flex flex-col gap-4" data-part="playback/latest">
      <div className={headingLine()}>
        <h2 className={sectionHeading()}>{t("screens.playback.latest")}</h2>
        <button data-playback-tab="history">{t("screens.playback.tabHistory")}</button>
      </div>
      {grouped(read.data.viewings).slice(0, LATEST).map((row) => <ViewingRow key={row.viewings[0].id} row={row} />)}
    </div>
  );
}

/** The tab. */
export function PlayingTab(): ReactElement {
  const { t } = useTranslation();
  const read = useQuery(playbacksQuery);
  const now = useNow(read.dataUpdatedAt);
  const playbacks = useKeptOrder(read.data?.playbacks ?? [], (one) => one.playId);
  const chosen = useUiState().playChosen;
  const televisions = useTelevisions();
  const commanded = useRemoteState().deviceId;
  const cards = (beside: boolean, shownId?: number) => televisions.on && televisions.devices.length > 0 ? (
    <TelevisionCards devices={televisions.devices} chosen={shownId} onOpen={(id) => {
      if (!beside) return openRemote(id);
      chooseDevice(id);
      writeUiState({ playChosen: undefined });
    }} />
  ) : null;
  if (read.isError && !read.data) {
    return <SurfaceError subject={t("screens.playback.nowSubject")} failure={read.error} onRetry={() => void read.refetch()} />;
  }
  if (!read.data) return <Reading count={3} />;
  const { plex, heardAt } = read.data;
  if (plex === "away") {
    return (
      <>
        <SurfaceError tone="warning" part="playback/away">
          {heardAt == null ? t("screens.playback.awayNever") : t("screens.playback.away", { when: momentOf(heardAt) })}
        </SurfaceError>
        <Latest />
      </>
    );
  }
  if (playbacks.length === 0 && !cards(false)) {
    return (
      <>
        <div className={emptyNote()} data-part="playback/empty">
          <b>{t("screens.playback.empty")}</b>
          {t("screens.playback.emptyBody")}
        </div>
        <Latest />
      </>
    );
  }
  // BESIDE THE LIST, ONE IS ALWAYS SHOWN: the one chosen, or the first once the chosen one has stopped. Where the
  // remote is offered, a television's playback, or nothing chosen, is shown as its remote.
  const picked = playbacks.find((one) => one.playId === chosen);
  const commandable = (id: number | undefined) => televisions.devices.find((one) => one.device.id === id);
  const television = televisions.on
    ? picked ? commandable(picked.device?.id) : televisionOf(televisions.devices, commanded)
    : undefined;
  const shown = picked ?? (television ? undefined : playbacks[0]);
  return (
    <SplitView
      chooseDefault={() => { if (!televisions.on && playbacks[0]) writeUiState({ playChosen: playbacks[0].playId }); }}
      list={(beside) => (
        <div className="flex flex-col gap-7">
          {cards(beside, beside ? television?.device.id : undefined)}
          {playbacks.length === 0 ? (
            <>
              <div className={emptyNote()} data-part="playback/empty">
                <b>{t("screens.playback.empty")}</b>
                {t("screens.playback.emptyBody")}
              </div>
              <Latest />
            </>
          ) : (
            <div className={rows()} data-part="playback/list">
              {playbacks.map((one) => (
                <PlaybackRow key={one.playId} playback={one} now={now} selected={beside && one === shown} />
              ))}
            </div>
          )}
        </div>
      )}
      detail={(beside) => !beside ? null : television
        ? <RemoteView key={television.device.id} device={television} layout="pane" />
        : shown ? <PlaybackDetail key={shown.playId} playback={shown} now={now} /> : null}
    />
  );
}
