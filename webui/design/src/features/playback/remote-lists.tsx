// What follows, the episodes and the chapters: one row shape, and the only part of the remote that scrolls.
import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactElement, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { Chip } from "../../ui/chip";
import { Icon } from "../../ui/icon";
import { PillSelect } from "../../ui/pill-select";
import { Reading } from "../../ui/state-surfaces";
import { chapterIndex } from "./remote-model";
import { openPanel } from "./remote-dock";
import { Picture, PlayedPicture } from "./remote-picture";
import { followingItems, play, queueAct, seekTo, tell, describe, useRemoteState } from "./remote-session";
import { spokenOf } from "./remote-time";
import { listLine, listRow, listRows, note, pillReach, rowAct, rowOpen, textAct } from "./remote-variants";
import { codeOf, placeOf, titleOf } from "./words";

const say = "screens.playback.remote.list.";
const msg = "screens.playback.remote.msg.";

const two = (value: number) => String(value).padStart(2, "0");

/** An episode as the show's sheet lists it. */
type SheetEpisode = Schemas["Episode"];

/** The show's episodes, by season. */
export function useShowEpisodes(medium: Schemas["MediaRef"] | undefined) {
  const read = useQuery({
    ...mediaSheetQuery(medium?.provider ?? "", medium?.providerId ?? "", "show"),
    enabled: medium !== undefined,
  });
  const bySeason = (read.data?.episodes ?? {}) as Record<string, SheetEpisode[]>;
  const seasons = Object.keys(bySeason).map(Number).filter((number) => number > 0).sort((a, b) => a - b);
  return { read, bySeason, seasons };
}

/** What names a show in this device's choices. */
export const showKey = (medium: Schemas["MediaRef"]): string => `${medium.provider}:${medium.providerId}`;

/** The season listed: the one chosen for that show, else the one that plays, else the last. */
export function useShownSeason(played: Schemas["MediumPlayed"] | undefined, seasons: readonly number[]): number | undefined {
  const { season } = useRemoteState();
  const medium = played?.medium;
  if (medium && season?.of === showKey(medium) && seasons.includes(season.number)) return season.number;
  return played?.season ?? seasons[seasons.length - 1];
}

/** One row: the picture and the words open a panel; what stands at the end acts. */
function ListRow({ picture, title, sub, end, current = false, onOpen, style, held = false, index }: {
  picture: ReactNode;
  title: string;
  sub: string;
  end?: ReactNode;
  current?: boolean;
  onOpen: () => void;
  style?: { transform: string };
  held?: boolean;
  index?: number;
}): ReactElement {
  return (
    <div className={listRow({ current, held })} data-part="remote/row" data-current={current || undefined} data-index={index}
      style={style}>
      <button type="button" className={rowOpen()} onClick={onOpen}>
        {picture}
        <span className="min-w-0">
          <b>{title}</b>
          <small>{sub}</small>
        </span>
      </button>
      {end}
    </div>
  );
}

/** What follows on the television, changeable where the server says it is. */
export function QueueList({ remote, lost }: { remote: Remote; lost: boolean }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const now = remote.now;
  const queue = remote.queue;
  const [drag, setDrag] = useState<{ from: number; to: number; dy: number; height: number } | null>(null);
  const start = useRef(0);
  const film = remote.played?.kind === "movie";
  if (!queue) {
    return <p className={note()} data-part="remote/queue-note">{t(`${say}${film ? "notEditableFilm" : "notEditable"}`)}</p>;
  }
  const order = followingItems(remote);
  const items = queue.items.filter((one) => order.includes(one.item));
  const editable = queue.editable && !lost;
  if (queue.stopAfter) {
    return (
      <div className={note()} data-part="remote/queue-note">
        <b>{t(`${say}stopTitle`)}</b>
        {t(`${say}${film ? "stopFilm" : "stopEpisode"}`)}{" "}
        <button type="button" className={textAct()} onClick={() => queueAct(remote, "stopAfter", { on: false })}>
          {t(`${say}goOn`)}
        </button>
      </div>
    );
  }
  if (items.length === 0) {
    return (
      <div className={note()} data-part="remote/queue-note">
        <b>{t(`${say}nothing`)}</b>
        {t(`${say}nothingBody`)}
      </div>
    );
  }
  const move = (from: number, to: number) => {
    const target = Math.max(0, Math.min(items.length - 1, to));
    if (from === target) return;
    const rest = items.filter((_, index) => index !== from);
    // BEHIND the item that will stand before it; behind what plays for the first place.
    const after = target === 0 ? now?.item : rest[target - 1]?.item;
    queueAct(remote, "move", { item: items[from].item, ...(after ? { after } : {}) });
  };
  const press = (event: PointerEvent<HTMLButtonElement>, from: number) => {
    const row = event.currentTarget.closest<HTMLElement>('[data-part="remote/row"]');
    start.current = event.clientY;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    event.preventDefault();
    setDrag({ from, to: from, dy: 0, height: row?.getBoundingClientRect().height || 66 });
  };
  const slide = (event: PointerEvent<HTMLButtonElement>) => {
    if (!drag) return;
    const dy = event.clientY - start.current;
    setDrag({ ...drag, dy, to: Math.max(0, Math.min(items.length - 1, drag.from + Math.round(dy / drag.height))) });
  };
  const release = (cancelled: boolean) => {
    if (drag && !cancelled) move(drag.from, drag.to);
    setDrag(null);
  };
  const key = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    move(index, index + (event.key === "ArrowUp" ? -1 : 1));
  };
  const shift = (index: number): { transform: string } | undefined => {
    if (!drag) return undefined;
    if (index === drag.from) return { transform: `translateY(${drag.dy}px)` };
    if (index > drag.from && index <= drag.to) return { transform: `translateY(${-drag.height}px)` };
    if (index < drag.from && index >= drag.to) return { transform: `translateY(${drag.height}px)` };
    return undefined;
  };
  return (
    <>
      <div className={listLine()} data-part="remote/list-line">
        <span>{t(`${say}count`, { count: items.length })}</span>
        {editable && queue.mayShuffle && items.length > 1 ? (
          <button type="button" className={textAct()} data-part="remote/shuffle"
            onClick={() => {
              const before = followingItems(remote);
              queueAct(remote, "shuffle", {}, () => tell(t(`${msg}shuffled`), {
                act: "order", actText: t(`${msg}restoreOrder`),
                run: () => queueAct(remote, "order", { items: before }),
              }));
            }}>
            <Icon paths={icons.shuffle} />
            {t(`${say}shuffle`)}
          </button>
        ) : null}
      </div>
      <div className={listRows()} data-part="remote/queue">
        {items.slice(0, 40).map((one, index) => {
          const { played } = one;
          const other = played.medium?.providerId !== remote.played?.medium?.providerId;
          const name = played.kind === "movie" ? titleOf(played)
            : t(`${say}episode`, { number: two(played.episode ?? 0), title: played.title ?? "" });
          const sub = [
            index === 0 ? t(`${say}nextUp`) : "",
            other && played.kind === "episode" ? titleOf(played) : "",
            played.kind === "episode" && (other || played.season !== remote.played?.season)
              ? t(`${say}seasonNumber`, { season: played.season ?? 0 }) : "",
            one.durationMs ? spokenOf(Math.round(one.durationMs / 60_000) * 60) : "",
          ].filter(Boolean).join(" · ");
          return (
            <ListRow key={one.item} index={index} held={drag?.from === index} style={shift(index)}
              picture={<PlayedPicture played={played} size={played.kind === "movie" ? "poster" : "row"}
                fallback={codeOf(played.season, played.episode)} />}
              title={name} sub={sub} onOpen={() => openPanel("queue", remote.device.id, one.item)}
              end={editable ? (
                <button type="button" className={rowAct({ kind: "grip" })} data-part="remote/grip"
                  aria-label={t(`${say}grip`, { title: played.title || titleOf(played) })}
                  onPointerDown={(event) => press(event, index)} onPointerMove={slide}
                  onPointerUp={() => release(false)} onPointerCancel={() => release(true)}
                  onKeyDown={(event) => key(event, index)}>
                  <Icon paths={icons.grip} />
                </button>
              ) : null} />
          );
        })}
      </div>
    </>
  );
}

/** The episodes of the show that plays: any of them starts, without leaving the remote. */
export function EpisodeList({ remote, lost }: { remote: Remote; lost: boolean }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const current = remote.played;
  const medium = current?.medium;
  const { read, bySeason, seasons } = useShowEpisodes(medium);
  const shown = useShownSeason(current, seasons);
  if (read.isLoading) return <Reading count={3} />;
  const episodes = bySeason[String(shown)] ?? [];
  const deviceId = remote.device.id;
  return (
    <>
      <div className={listLine()} data-part="remote/list-line">
        {/* THE ONE PILL OF EVERY LIST: its tap is read here, the choice being the remote's alone. */}
        <span role="presentation" className={pillReach()} onClick={() => openPanel("season", deviceId)}>
          <PillSelect label={t(`${say}seasonN`, { season: shown })} pressed={shown !== current?.season} attributes={{}} />
        </span>
        <button type="button" className={textAct()} disabled={lost} data-part="remote/random-season"
          onClick={() => medium && play(deviceId, {
            medium, kind: "show", scope: "season", season: shown, order: "random",
            ...(remote.now ? { replaces: remote.now.item } : {}),
          }, { title: titleOf(current!) }, false, t(`${msg}seasonShuffled`, { season: shown }))}>
          <Icon paths={icons.shuffle} />
          {t(`${say}randomSeason`)}
        </button>
      </div>
      <div className={listRows()} data-part="remote/episodes">
        {episodes.map((episode) => {
          const playing = current?.season === shown && current?.episode === episode.number;
          const title = t(`${say}episode`, { number: two(episode.number), title: episode.title ?? "" });
          return (
            <ListRow key={episode.number} current={playing}
              picture={<Picture size="row" sources={[episode.still]} fallback={codeOf(shown, episode.number)} />}
              title={title} sub={episode.duration ? spokenOf(episode.duration * 60) : ""}
              onOpen={() => openPanel("episode", deviceId, `${shown}.${episode.number}`)}
              end={playing ? <Chip tone="warning" label={t(`${say}current`)} /> : (
                <button type="button" className={rowAct({ kind: "play" })} disabled={lost} data-part="remote/play-episode"
                  aria-label={t(`${say}playNow`, { title: episode.title ?? title })}
                  onClick={() => medium && play(deviceId, {
                    medium, kind: "show", scope: "episode", season: shown, episode: episode.number,
                    ...(remote.now ? { replaces: remote.now.item } : {}),
                  }, describe({ ...current!, season: shown, episode: episode.number, title: episode.title, still: episode.still }))}>
                  <Icon paths={icons.play} />
                </button>
              )} />
          );
        })}
      </div>
    </>
  );
}

/** The chapters of a film. */
export function ChapterList({ remote, at, lost }: { remote: Remote; at: number; lost: boolean }): ReactElement {
  const { t } = useTranslation();
  const here = chapterIndex(remote.chapters, at);
  return (
    <div className={listRows()} data-part="remote/chapters">
      {remote.chapters.map((chapter, index) => {
        const name = chapter.title || placeOf(chapter.startMs);
        return (
          <ListRow key={chapter.startMs} current={index === here}
            picture={<Picture size="row" sources={[]} fallback={String(index + 1)} />}
            title={name} sub={placeOf(chapter.startMs)}
            onOpen={() => { if (!lost && remote.controls.includes("seek")) seekTo(remote, chapter.startMs, at, name); }}
            end={index === here ? <Chip tone="warning" label={t(`${say}current`)} /> : undefined} />
        );
      })}
    </div>
  );
}
