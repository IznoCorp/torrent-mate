// THE STRIP: while a television plays, every page keeps its title, its pause and the way to its remote above the bar.
// Nothing of it is drawn while the remote is off, or while nothing plays.
import { useEffect, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { PlayedPicture, Picture } from "./remote-picture";
import { command, jump, useRemoteState } from "./remote-session";
import { openRemote } from "./remote-start";
import { strip, stripBar, stripButton, stripOpen } from "./remote-variants";
import { televisionOf, useRemote, useTelevisions } from "./use-remote";
import { titleOf } from "./words";

const say = "screens.playback.remote.";

/** Its height (`strip`, remote-variants.ts): the pages leave it under their last row, and what stands at the foot stands on it. */
export const STRIP_HEIGHT = "calc(23px + 38*var(--text-unit-held))";

/** The strip. */
export function RemoteStrip(): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const ui = useRemoteState();
  const { devices } = useTelevisions();
  const playing = devices.filter((one) => one.state === "ready" && one.playing);
  const starting = devices.find((one) => one.device.id === ui.starting?.deviceId);
  const television = starting ?? (playing.length ? televisionOf(playing, ui.deviceId) : undefined);
  const { remote, at, lost } = useRemote(television?.device.id ?? null);
  const now = starting ? undefined : remote?.now;
  // « LECTURE » AND A TELEVISION'S SCREEN already hold the remote and its cards: the strip would say it twice.
  const there = (globalThis.location?.pathname ?? "").startsWith("/playback");
  const shown = !there && Boolean(television && (starting || now));
  useEffect(() => {
    const root = document.documentElement.style;
    if (shown) root.setProperty("--tm-strip-h", STRIP_HEIGHT);
    return () => { root.removeProperty("--tm-strip-h"); };
  }, [shown]);
  if (!shown || !television) return null;
  const id = television.device.id;
  const device = television.device.name;
  const played = (now ? remote?.played : undefined) ?? television.playing;
  const title = starting ? ui.starting!.title : played ? titleOf(played) : "";
  const others = playing.length - 1;
  const line = lost ? t(`${say}strip.lost`)
    : starting ? t(`${say}strip.starting`, { device })
      : now?.state === "paused" ? t(`${say}strip.paused`, { device })
        : others > 0 ? t(`${say}strip.others`, { device, count: others }) : device;
  const paused = now?.state === "paused";
  const toggle = paused ? "play" : "pause";
  const can = (verb: "play" | "pause" | "seek") => Boolean(remote?.controls.includes(verb)) && !lost;
  return (
    <div className={strip()} data-part="remote/strip" role="region" aria-label={t(`${say}strip.label`, { device })}>
      <button type="button" className={stripOpen()} data-part="remote/strip-open"
        aria-label={t(`${say}strip.open`, { device })} onClick={() => openRemote(id)}>
        {starting ? <Picture size="strip" sources={[ui.starting!.poster]} />
          : <PlayedPicture played={played} size={played?.kind === "movie" ? "stripFilm" : "strip"} />}
        <span className="min-w-0">
          <b>{title}</b>
          <small>{line}</small>
        </span>
      </button>
      {now && remote && can("seek") ? (
        <span className="hidden desk:flex gap-2">
          <button type="button" className={stripButton({ kind: "jump" })} aria-label={t(`${say}act.back`)}
            onClick={() => jump(remote, -10_000, at)}><Icon paths={icons.rewind} />10</button>
          <button type="button" className={stripButton({ kind: "jump" })} aria-label={t(`${say}act.forward`)}
            onClick={() => jump(remote, 30_000, at)}><Icon paths={icons.forward} />30</button>
        </span>
      ) : null}
      {now && remote && remote.controls.includes(toggle) ? (
        <button type="button" className={stripButton({ kind: "main" })} data-part="remote/strip-toggle" disabled={!can(toggle)}
          aria-label={t(`${say}act.${toggle}`)} aria-busy={Boolean(ui.pending.play ?? ui.pending.pause) || undefined}
          onClick={() => command(remote, toggle)}>
          <Icon paths={paused ? icons.play : icons.pause} />
        </button>
      ) : null}
      {now?.durationMs ? <span className={stripBar()} style={{ width: `${(100 * at) / now.durationMs}%` }} aria-hidden="true" /> : null}
    </div>
  );
}
