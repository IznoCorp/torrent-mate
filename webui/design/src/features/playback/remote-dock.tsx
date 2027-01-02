// The remote's controls: the television chooser with the end beside it, the bar, the five buttons and the tracks. Each
// line has a fixed height, and only what the server says the television takes is drawn.
import type { ReactElement, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { Remote } from "../../lib/contract-schemas";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { panel } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { SeekBar } from "../../ui/seek-bar";
import { chapterIndex, chapterTarget, sideOf, transportOf, type Button, type Transport } from "./remote-model";
import { command, jump, seekTo, useRemoteState } from "./remote-session";
import { remoteFirst, sideWords, takenRing, televisionPill, trackButton, trackHint, trackLine, transportButton, transportLine } from "./remote-variants";
import { spokenOf } from "./remote-time";
import { placeOf } from "./words";

const spokenPlace = (milliseconds: number) => spokenOf(milliseconds / 1000);

const say = "screens.playback.remote.";

const BACK_MS = -10_000;
const FORWARD_MS = 30_000;

/** Opens one of the remote's panels. */
export const openPanel = (view: string, deviceId: number | string, argument = ""): void => {
  void panel.produce("remote", `${view}:${deviceId}:${argument}`);
};

/** The television commanded, and the way to another. */
export function TelevisionChooser({ name, deviceId }: { name: string; deviceId: number }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <button type="button" className={televisionPill()} data-part="remote/television"
      aria-label={t(`${say}dock.chooser`, { device: name })} onClick={() => openPanel("devices", deviceId)}>
      <Icon paths={icons.tv} />
      <span className="min-w-0 truncate">{name}</span>
      <Icon paths={icons.down} />
    </button>
  );
}

/** The first line of the dock: the television, then the end and the time left, or the state. */
export function DockFirst({ name, deviceId, remote, at, clock, lost, starting = false, stuck = false }: {
  name: string;
  deviceId: number;
  remote: Remote | undefined;
  at: number;
  clock: number;
  lost: boolean;
  starting?: boolean;
  stuck?: boolean;
}): ReactElement {
  const side = sideOf({ connected: !lost, state: remote?.state ?? "ready", now: remote?.now, at, clock, starting, stuck });
  return (
    <div className={remoteFirst()}>
      <TelevisionChooser name={name} deviceId={deviceId} />
      <span className={sideWords({ tone: side.tone ?? "plain" })} data-part="remote/side">
        <span>{side.first}</span>
        {side.second ? <span>{side.second}</span> : null}
      </span>
    </div>
  );
}

/** One of the five, or its empty place. */
function Transporting({ state, kind, end, icon, label, figure, busy, taken, onPress, part }: {
  state: Button;
  kind: "side" | "jump" | "main";
  end?: "start" | "finish";
  icon: string;
  label: string;
  figure?: string;
  busy?: boolean;
  taken?: boolean;
  onPress: () => void;
  part: string;
}): ReactElement {
  const drawing = transportButton({ kind, end: end ?? "none" });
  if (state === "absent") return <span className={drawing} aria-hidden="true" />;
  return (
    <button type="button" className={drawing} data-part={part} aria-label={label} title={label}
      aria-busy={busy || undefined} disabled={state === "disabled"} onClick={onPress}>
      <Icon paths={icon} />
      {figure ? <b>{figure}</b> : null}
      {taken ? <span className={takenRing()} aria-hidden="true" /> : null}
    </button>
  );
}

/** The five buttons, one line. */
export function TransportLine({ remote, at, lost }: { remote: Remote; at: number; lost: boolean }): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const { pending } = useRemoteState();
  const now = remote.now;
  if (!now) return null;
  const film = remote.played?.kind === "movie";
  const chapters = film ? remote.chapters : [];
  const drawn = transportOf(remote.controls, now, film ? "movie" : "episode", chapters);
  // NOTHING LEAVES WHILE THE SERVER IS LOST: the buttons say so.
  const live = (state: Button): Button => (lost && state !== "absent" ? "disabled" : state);
  const neighbour = (way: "previous" | "next") => {
    if (film) {
      const to = chapterTarget(chapters, at, way);
      if (to !== null) seekTo(remote, to, at, chapters[chapterIndex(chapters, to)]?.title ?? t(`${say}msg.at`, { time: placeOf(to) }));
      return;
    }
    command(remote, way, {}, { at });
  };
  const main: Transport["main"] = drawn.main;
  return (
    <div className={transportLine()} data-part="remote/transport">
      <Transporting state={live(drawn.previous)} kind="side" end="start" icon={icons.previous} part="remote/previous"
        label={t(`${say}act.${film ? "previousChapter" : "previousEpisode"}`)} busy={Boolean(pending.previous)}
        onPress={() => neighbour("previous")} />
      <Transporting state={live(drawn.back)} kind="jump" icon={icons.rewind} figure="10" part="remote/back"
        label={t(`${say}act.back`)} onPress={() => jump(remote, BACK_MS, at)} />
      <Transporting state={live(main === "absent" ? "absent" : "ready")} kind="main"
        icon={main === "play" ? icons.play : icons.pause} part="remote/toggle"
        label={t(`${say}act.${main === "play" ? "play" : "pause"}`)}
        busy={Boolean(pending.play ?? pending.pause)} taken={Boolean(pending.play ?? pending.pause) || now.state === "buffering"}
        onPress={() => { if (main !== "absent") command(remote, main); }} />
      <Transporting state={live(drawn.forward)} kind="jump" icon={icons.forward} figure="30" part="remote/forward"
        label={t(`${say}act.forward`)} onPress={() => jump(remote, FORWARD_MS, at)} />
      <Transporting state={live(drawn.next)} kind="side" end="finish" icon={icons.next} part="remote/next"
        label={t(`${say}act.${film ? "nextChapter" : "nextEpisode"}`)} busy={Boolean(pending.next)}
        onPress={() => neighbour("next")} />
    </div>
  );
}

/** Language, subtitles and volume, each in its own place whatever the television takes. */
export function TrackLine({ remote, lost }: { remote: Remote; lost: boolean }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const id = remote.device.id;
  const chosen = (tracks: Remote["audio"]) => tracks.find((track) => track.selected)?.label;
  const track = (place: "audio" | "subtitles" | "volume", icon: string, words: string, value: ReactNode, view: string) => (
    <button type="button" className={trackButton({ place })} data-part={`remote/${place}`} disabled={lost}
      onClick={() => openPanel(view, id)}>
      <Icon paths={icon} />
      <span className="min-w-0 max-w-full">
        <b>{words}</b>
        <small>{value}</small>
      </span>
    </button>
  );
  const audio = remote.controls.includes("audio") && remote.audio.length > 0;
  const subtitles = remote.controls.includes("subtitles") && remote.subtitles.length > 0;
  return (
    <div className={trackLine()} data-part="remote/tracks">
      {audio ? track("audio", icons.sound, t(`${say}dock.language`), chosen(remote.audio), "audio") : null}
      {subtitles ? track("subtitles", icons.subtitles, t(`${say}dock.subtitles`),
        chosen(remote.subtitles) ?? t(`${say}dock.noSubtitles`), "subtitles") : null}
      {!audio && !subtitles ? <p className={trackHint()}>{t(`${say}dock.noTracks`)}</p> : null}
      {remote.controls.includes("volume") ? track("volume", icons.volume, t(`${say}dock.volume`), remote.volume, "volume") : null}
    </div>
  );
}

/** The bar, its chapters marked, its words for assistive technology. */
export function RemoteBar({ remote, at, lost }: { remote: Remote; at: number; lost: boolean }): ReactElement | null {
  const { t } = useTranslation();
  const { target } = useRemoteState();
  const now = remote.now;
  if (!now?.durationMs) return <div className="h-[50px]" />;
  return (
    <SeekBar
      position={target ?? at} length={now.durationMs} label={t(`${say}seek.label`)}
      valueText={(place, length) => t(`${say}seek.value`, { at: spokenPlace(place), length: spokenPlace(length) })}
      clock={placeOf} ticks={remote.chapters.slice(1).map((one) => one.startMs)}
      note={(place) => remote.chapters[chapterIndex(remote.chapters, place)]?.title ?? ""}
      cancelWords={[t(`${say}seek.cancel`), t(`${say}seek.cancelHint`)]}
      disabled={lost || !remote.controls.includes("seek")}
      onSeek={(place) => seekTo(remote, place, at, t(`${say}msg.at`, { time: placeOf(place) }))}
    />
  );
}
