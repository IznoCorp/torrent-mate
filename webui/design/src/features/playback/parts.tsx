// The pieces every surface of « Lecture » draws: a person's initial, a poster, a playback's place.
import { useEffect, useState, useSyncExternalStore, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { readCondition, subscribeToCondition } from "../../lib/relay-condition";
import { PosterArtwork } from "../../ui/poster";
import { positionNow } from "./position";
import { face, progressBar, progressLine, times } from "./variants";
import { placeOf, titleOf } from "./words";

/** A person's initial, their picture over it when Plex serves one. */
export function Face({ person }: { person: Schemas["Person"] }): ReactElement {
  const [failed, setFailed] = useState(false);
  return (
    <span className={face()} data-part="playback/face" aria-hidden="true">
      {person.name.charAt(0).toUpperCase()}
      {person.avatar && !failed
        ? <img src={person.avatar} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} /> : null}
    </span>
  );
}

/** What a medium's picture is, or the fallback where there is none. */
export function Artwork({ played }: { played: Schemas["MediumPlayed"] }): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <PosterArtwork artwork={{
      source: played.poster ?? undefined,
      icon: played.kind === "movie" ? icons.film : icons.tv,
      label: titleOf(played),
    }} />
  );
}

/**
 * The instant the bars are read at, once a second while the stream is heard.
 *
 * A BAR THAT MOVES WHILE NOTHING IS HEARD says what nobody knows: once the connection is lost it stands where it was.
 *
 * @param readAt When the playbacks were read, milliseconds.
 * @returns Epoch seconds.
 */
export function useNow(readAt: number): number {
  const { condition } = useSyncExternalStore(subscribeToCondition, readCondition, readCondition);
  const lost = condition === "lost";
  // A SCREEN OPENED WITH THE LINK ALREADY LOST has watched nothing go by: it says the place as read.
  const [now, setNow] = useState(() => (lost ? 0 : Date.now()));
  useEffect(() => {
    if (lost) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [lost]);
  // LOST, the clock stops where it was: the bars neither run on nor go back to the read.
  return Math.max(now, readAt) / 1000;
}

/** A playback's place: the bar and « 21:14 / 50:02 », or the two times under it in a detail. */
export function Place({ playback, now, detail = false }: { playback: Schemas["Playback"]; now: number; detail?: boolean }): ReactElement {
  const { t } = useTranslation();
  const place = positionNow(playback, now);
  const length = playback.durationMs ?? undefined;
  const bar = (
    <progress className={progressBar()} data-part="playback/progress" aria-label={t("screens.playback.progress")}
      value={length === undefined ? 0 : place} max={length || 1} />
  );
  if (detail) {
    return (
      <div data-part="playback/place">
        <span className="flex">{bar}</span>
        <span className={times()}>
          <span data-part="playback/at">{placeOf(place)}</span>
          <span>{length === undefined ? "" : placeOf(length)}</span>
        </span>
      </div>
    );
  }
  return (
    <span className={progressLine()} data-part="playback/place">
      {bar}
      <span data-part="playback/at">{length === undefined ? placeOf(place) : `${placeOf(place)} / ${placeOf(length)}`}</span>
    </span>
  );
}
