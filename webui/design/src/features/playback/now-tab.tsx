// « En cours »: what plays now, and when nothing does, the latest viewings.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { momentOf } from "../../lib/clock";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { emptyNote, sectionHeading } from "../../ui/variants";
import { grouped } from "./grouping";
import { useNow } from "./parts";
import { latestQuery, playbacksQuery } from "./queries";
import { PlaybackRow, ViewingRow } from "./rows";
import { headingLine } from "./variants";
import { useKeptOrder } from "./kept-order";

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
      {grouped(read.data.viewings).map((row) => <ViewingRow key={row.viewings[0].id} row={row} />)}
    </div>
  );
}

/** The tab. */
export function PlayingTab(): ReactElement {
  const { t } = useTranslation();
  const read = useQuery(playbacksQuery);
  const now = useNow(read.dataUpdatedAt);
  const playbacks = useKeptOrder(read.data?.playbacks ?? [], (one) => one.playId);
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
  if (playbacks.length === 0) {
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
  return (
    <div className="flex flex-col gap-4" data-part="playback/list">
      {playbacks.map((one) => <PlaybackRow key={one.playId} playback={one} now={now} />)}
    </div>
  );
}
