// The rows of « Lecture »: what plays, and what was watched. The application's own card; the drawing differs only in
// what stands inside it.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { timeOfDay } from "../../lib/clock";
import { Card, CardBody, CardCaption, CardContent, CardMeta, CardPoster, CardSubtitle, CardTitle, CardTop } from "../../ui/card";
import { Chip } from "../../ui/chip";
import { instantOf, type Row } from "./grouping";
import { Artwork, Face, Place } from "./parts";
import { rowEnd, who } from "./variants";
import { codeOf, deviceOf, isConverted, lengthOf, nameOf, rateOf, subOf, titleOf } from "./words";

/** One playback. Its lines are the same in every state, so a pause moves nothing. */
export function PlaybackRow({ playback, now, selected }: { playback: Schemas["Playback"]; now: number; selected?: boolean }): ReactElement {
  const { t } = useTranslation();
  const converted = isConverted(playback.delivery);
  return (
    <Card data-play={playback.playId} aria-current={selected || undefined}>
      <CardPoster><Artwork played={playback.played} /></CardPoster>
      <CardContent>
        <CardTop>
          <CardBody data-playback-open={playback.playId}>
            <CardTitle>{titleOf(playback.played)}</CardTitle>
            <CardSubtitle>{subOf(playback.played)}</CardSubtitle>
            <span className={who()}>
              <Face person={playback.person} />
              <span data-part="playback/who">{`${nameOf(playback.person)} · ${deviceOf(playback.device, playback.atHome)}`}</span>
            </span>
            <Place playback={playback} now={now} />
            <CardMeta>
              {playback.state === "paused" ? <Chip tone="warning" label={t("screens.playback.paused")} /> : null}
              {playback.state === "buffering" ? <Chip tone="neutral" label={t("screens.playback.buffering")} /> : null}
              <Chip tone={converted ? "info" : "success"} label={t(converted ? "screens.playback.converted" : "screens.playback.direct")} />
              {playback.kbps == null ? null : <CardCaption>{rateOf(playback.kbps)}</CardCaption>}
            </CardMeta>
          </CardBody>
        </CardTop>
      </CardContent>
    </Card>
  );
}

/** What a history row says under its title. */
function rowSub(row: Row, t: ReturnType<typeof useTranslation>["t"]): string {
  const first = row.viewings[0];
  if (row.viewings.length === 1) return subOf(first.played);
  const codes = [...new Set(row.viewings.map((one) => codeOf(one.played.season, one.played.episode)).filter(Boolean))].sort();
  // EPISODES ARE COUNTED, not viewings: one started twice is one. Where a number is not known, each viewing counts.
  const numbered = row.viewings.every((one) => codeOf(one.played.season, one.played.episode));
  const count = numbered ? codes.length : row.viewings.length;
  if (count === 1) return subOf(first.played);
  const seasons = new Set(row.viewings.map((one) => one.played.season));
  if (row.marked) {
    return seasons.size === 1 && first.played.season != null
      ? t("screens.playback.markedRun", { count, season: first.played.season })
      : t("screens.playback.episodes", { count });
  }
  if (codes.length < 2) return t("screens.playback.episodes", { count });
  const last = codes[codes.length - 1];
  return t("screens.playback.run", { count, from: codes[0], to: seasons.size === 1 ? last.slice(last.indexOf("E")) : last });
}

/** One row of the history: one viewing, or a run of them. */
export function ViewingRow({ row, selected }: { row: Row; selected?: boolean }): ReactElement {
  const { t } = useTranslation();
  const first = row.viewings[0];
  const oldest = row.viewings[row.viewings.length - 1];
  const watched = row.viewings.reduce((sum, one) => sum + (one.watchedSeconds ?? 0), 0);
  const unfinished = row.viewings.length === 1 && !first.finished && !row.marked;
  return (
    <Card data-viewing={first.id} aria-current={selected || undefined}>
      <CardPoster><Artwork played={first.played} /></CardPoster>
      <CardContent>
        <CardTop>
          <CardBody data-playback-viewing={first.id}>
            <CardTitle>{titleOf(first.played)}</CardTitle>
            <CardSubtitle>{rowSub(row, t)}</CardSubtitle>
            <span className={who()}>
              <Face person={first.person} />
              <span data-part="playback/who">
                {row.marked && !first.device ? nameOf(first.person) : `${nameOf(first.person)} · ${deviceOf(first.device, first.atHome)}`}
              </span>
            </span>
            {row.marked || unfinished ? (
              <CardMeta>
                <Chip tone={unfinished ? "warning" : "neutral"} wraps
                  label={unfinished ? t("screens.playback.notFinished") : t("screens.playback.marked", { count: row.viewings.length })} />
              </CardMeta>
            ) : null}
          </CardBody>
          <span className={rowEnd()} data-part="playback/when">
            <b>{timeOfDay(instantOf(oldest))}</b>
            {watched && !row.marked ? (
              <CardCaption>
                {unfinished && first.durationSeconds
                  ? t("screens.playback.watchedOf", { watched: lengthOf(watched), total: lengthOf(first.durationSeconds) })
                  : lengthOf(watched)}
              </CardCaption>
            ) : null}
          </span>
        </CardTop>
      </CardContent>
    </Card>
  );
}
