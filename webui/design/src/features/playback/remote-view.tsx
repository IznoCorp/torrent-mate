// ONE TELEVISION'S REMOTE: what plays, what follows, and the dock; or what happened and what to do where nothing can be
// commanded. A screen of its own on a phone, a pane beside the list on a desktop. It names nobody.
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { useRights } from "../../lib/account";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { panel } from "../../lib/shell-doors";
import { Chip } from "../../ui/chip";
import { Icon } from "../../ui/icon";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { Tabs } from "../../ui/tabs";
import { actionButton } from "../../ui/variants";
import { DockFirst, openPanel, RemoteBar, TelevisionChooser, TrackLine, TransportLine } from "./remote-dock";
import { ChapterList, EpisodeList, QueueList } from "./remote-lists";
import { lineOf, type Line } from "./remote-model";
import { Picture, PlayedPicture } from "./remote-picture";
import {
  cancelStart, command, followingItems, jump, play, queueAct, seekTo, useRemoteState, type RemoteState,
} from "./remote-session";
import {
  dockActs, emptyState, head, listScroll, note, pane, paneLists, panePlayer, paneSplit, plate, plateAct, platePlace,
  recentTiles, remoteDock, remoteScreen, remoteUpper,
} from "./remote-variants";
import { useRemote, useTelevisions } from "./use-remote";
import { placeOf, subOf, titleOf } from "./words";

const say = "screens.playback.remote.";

type Device = Schemas["RemoteDevice"];
type Layout = "screen" | "pane";

/** What stands where nothing is commanded, and its acts. */
type Empty = { body: ReactNode; acts: ReactNode };

/** One button of the states. */
function StateAct({ label, primary = false, onClick, part, ...data }: {
  label: string;
  primary?: boolean;
  onClick?: () => void;
  part: string;
} & { [attribute: `data-${string}`]: string | undefined }): ReactElement {
  return (
    <button type="button" className={actionButton(primary ? { size: "screen", kind: "submit" } : { size: "screen", kind: "panelAction" })}
      data-part={part} onClick={onClick} {...data}>
      {label}
    </button>
  );
}

/** What a state without a player shows, for the television chosen. */
function useEmpty(
  device: Device, remote: Remote | undefined, ui: RemoteState, lost: boolean,
): Empty {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const id = device.device.id;
  const name = device.device.name;
  const other = <StateAct label={t(`${say}panel.other`)} part="remote/other" onClick={() => openPanel("devices", id)} />;
  const library = <StateAct label={t(`${say}empty.library`)} primary part="remote/library" data-go="lib" />;
  if (device.state === "outdated" || remote?.state === "outdated") {
    const version = device.version ?? remote?.version;
    const required = device.requiredVersion ?? remote?.requiredVersion;
    return {
      body: (
        <div className={emptyState()} data-part="remote/outdated">
          <Icon paths={icons.power} />
          <h3>{t(`${say}empty.outdatedTitle`, { device: name })}</h3>
          <p>{version ? t(`${say}empty.outdatedHas`, { version }) : t(`${say}panel.outdatedUnknown`)}</p>
          {required ? <p>{t(`${say}empty.outdatedNeeds`, { required })}</p> : null}
          <p>{t(`${say}panel.outdatedMore`)}</p>
        </div>
      ),
      acts: null,
    };
  }
  if (device.state === "seen" || remote?.state === "silent") {
    return {
      body: (
        <div className={emptyState()} data-part="remote/silent">
          <Icon paths={icons.power} />
          <h3>{t(`${say}empty.silentTitle`, { device: name })}</h3>
          <p>{t(`${say}empty.silentBody`)}</p>
          <ol><li>{t(`${say}empty.turnOn`)}</li><li>{t(`${say}empty.openPlex`)}</li></ol>
          <p>{t(`${say}empty.silentAfter`)}</p>
        </div>
      ),
      acts: other,
    };
  }
  const starting = ui.starting?.deviceId === id ? ui.starting : null;
  if (starting) {
    if (starting.stuck) {
      return {
        body: (
          <div className={emptyState()} data-part="remote/stuck">
            <Icon paths={icons.tv} />
            <h3>{t(`${say}empty.stuckTitle`)}</h3>
            <p>{t(`${say}empty.stuckBody`)}</p>
          </div>
        ),
        acts: (
          <>
            <StateAct label={t(`${say}empty.again`)} primary part="remote/again" onClick={() => {
              cancelStart();
              play(id, starting.request, starting, true);
            }} />
            <StateAct label={t(`${say}empty.giveUp`)} part="remote/give-up" onClick={cancelStart} />
          </>
        ),
      };
    }
    return {
      body: (
        <div className={emptyState()} data-part="remote/starting">
          <Picture size={starting.sub ? "big" : "bigFilm"} sources={[starting.poster]} />
          <h3>{starting.title}</h3>
          {starting.sub ? <p>{starting.sub}</p> : null}
          <p>{t(`${say}empty.starting`, { device: name })}</p>
        </div>
      ),
      acts: <StateAct label={t(`${say}empty.giveUp`)} part="remote/give-up" onClick={cancelStart} />,
    };
  }
  const ended = ui.ended[id];
  const recent = ui.recent.length === 0 ? null : (
    <div data-part="remote/recent">
      <p className="m-0 pb-3 text-3 text-muted-foreground">{t(`${say}empty.recent`)}</p>
      <div className={recentTiles()}>
        {ui.recent.map((one) => (
          <button type="button" key={`${one.provider}:${one.id}`} data-title={one.title} data-poster={one.poster ?? undefined}
            data-playback-sheet={`${one.kind}:${one.provider}:${one.id}`}>
            <Picture size="film" sources={[one.poster]} />
            <b>{one.title}</b>
          </button>
        ))}
      </div>
    </div>
  );
  if (ended) {
    const stopped = ended.by === "stop";
    const { played, positionMs } = ended;
    return {
      body: (
        <>
          <div className={emptyState()} data-part="remote/ended">
            <PlayedPicture played={played} size={played.kind === "movie" ? "film" : "head"} />
            <h3>{t(`${say}empty.${stopped ? "stopped" : "finished"}`)}</h3>
            <p>{stopped ? t(`${say}empty.stoppedAt`, { title: titleOf(played), time: placeOf(positionMs) }) : titleOf(played)}</p>
          </div>
          {recent}
        </>
      ),
      acts: (
        <>
          {stopped && played.medium ? (
            <StateAct label={t(`${say}empty.resume`, { time: placeOf(positionMs) })} primary part="remote/resume" onClick={() => play(id, {
              medium: played.medium!, kind: played.kind === "movie" ? "movie" : "show",
              scope: played.kind === "movie" ? "film" : "episode",
              ...(played.kind === "movie" ? {} : { season: played.season ?? null, episode: played.episode ?? null }),
              positionMs: Math.round(positionMs),
            }, { title: titleOf(played), poster: played.poster }, true)} />
          ) : null}
          <StateAct label={t(`${say}empty.another`)} primary={!stopped} part="remote/another" data-go="lib" />
        </>
      ),
    };
  }
  void lost;
  return {
    body: (
      <>
        <div className={emptyState()} data-part="remote/idle">
          <h3>{t(`${say}empty.idleTitle`, { device: name })}</h3>
          <p>{t(`${say}empty.idleBody`)}</p>
        </div>
        {recent}
      </>
    ),
    acts: library,
  };
}

/** The line the model derives, from what is read. */
function lineFrom(remote: Remote, ui: RemoteState, at: number, clock: number, lost: boolean): Line {
  const film = remote.played?.kind === "movie";
  const message = ui.message;
  return lineOf({
    connected: !lost,
    message: message ? { text: message.text, tone: message.tone, act: message.act, actText: message.actText } : null,
    now: remote.now, kind: film ? "movie" : "episode",
    followed: remote.queue ? followingItems(remote).length > 0 : true,
    canStopAfter: Boolean(remote.queue?.editable), stopAfter: Boolean(remote.queue?.stopAfter),
    intro: remote.markers.find((one) => one.kind === "intro") ?? null,
    canSeek: remote.controls.includes("seek"), at, clock,
  });
}

/** What the line's one act does. */
function runLine(line: Line, remote: Remote, ui: RemoteState, at: number, skipped: string): void {
  if (line.kind === "message") ui.message?.run?.();
  else if (line.act === "stopAfter") queueAct(remote, "stopAfter", { on: true });
  else if (line.act === "skip") {
    const intro = remote.markers.find((one) => one.kind === "intro");
    if (intro) seekTo(remote, intro.endMs, at, skipped);
  }
}

/** The message: on a phone a plate over the foot of the list, on a desktop a line under the title. */
function MessageLine({ line, remote, ui, at, layout }: {
  line: Line;
  remote: Remote;
  ui: RemoteState;
  at: number;
  layout: Layout;
}): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  // ON A PHONE the time stands beside the television's name: the plate says only what the side words do not.
  const silent = line.kind === "none" || (layout === "screen" && (line.kind === "time" || line.kind === "buffering"));
  if (silent) return layout === "screen" ? null : <div className="min-h-[46px]" />;
  const icon = line.kind === "net" ? icons.wifiOff : line.tone === "warn" ? icons.warning : null;
  const drawn = (
    <div className={layout === "screen" ? plate({ tone: line.tone ?? "plain" }) : "flex items-center gap-4 min-h-[46px] text-4 text-muted-foreground"}
      data-part="remote/line" data-line={line.kind}>
      {icon ? <Icon paths={icon} /> : null}
      <span className="min-w-0 flex-1">{line.text}</span>
      {line.actText ? (
        <button type="button" className={plateAct()} data-part="remote/line-act"
          onClick={() => runLine(line, remote, ui, at, t(`${say}msg.skipped`))}>{line.actText}</button>
      ) : null}
    </div>
  );
  return layout === "screen" ? <div className={platePlace()}>{drawn}</div> : drawn;
}

/** What plays, its name and its state; the whole opens its sheet. */
function RemoteHead({ remote, layout }: { remote: Remote; layout: Layout }): ReactElement {
  const { t } = useTranslation();
  const played = remote.played;
  const title = played ? titleOf(played) : "";
  const sub = played ? subOf(played) : "";
  const film = played?.kind === "movie";
  return (
    <button type="button" className={head()} data-part="remote/head" data-title={title} data-poster={played?.poster ?? undefined}
      aria-label={t(`${say}dock.sheet`, { title, sub })}
      data-playback-sheet={played?.medium ? `${film ? "movie" : "show"}:${played.medium.provider}:${played.medium.providerId}` : undefined}>
      <PlayedPicture played={played} size={film ? "film" : layout === "pane" ? "pane" : "head"} />
      <span className="min-w-0">
        <b className="block text-7 font-semibold leading-[1.2]">{title}</b>
        <small className="block mt-2 text-4 text-muted-foreground">{sub}</small>
        {remote.now!.state === "paused" ? <span className="mt-3 block"><Chip tone="warning" label={t(`${say}act.paused`)} /></span> : null}
      </span>
    </button>
  );
}

/** What follows, the episodes or the chapters, and the tabs that choose. */
function Lists({ remote, at, lost, layout }: { remote: Remote; at: number; lost: boolean; layout: Layout }): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const [chosen, setTab] = useState<string | null>(null);
  const [season, setSeason] = useState<number | null>(null);
  const played = remote.played;
  const film = played?.kind === "movie";
  // THE EPISODES ARE THE LIBRARY'S SHEET, read by whoever may read the library.
  const tabs = film
    ? [...(remote.chapters.length ? ["chapters"] : []), "queue"]
    : ["queue", ...(played?.medium && rights.holds("library.read") ? ["episodes"] : [])];
  const tab = chosen && tabs.includes(chosen) ? chosen : !film && !remote.queue && tabs.includes("episodes") ? "episodes" : tabs[0];
  // THE APPLICATION'S OWN TAB BAR, where it is written: its tap is read here, the choice being this view's alone.
  const strip = (
    <div role="presentation" className="flex-none"
      onClick={(event) => {
        const name = (event.target as Element).closest<HTMLElement>("[data-remote-tab]")?.dataset.remoteTab;
        if (name) setTab(name);
      }}>
      <Tabs tabs={tabs.map((name) => ({ id: name, label: t(`${say}list.${name}`) }))} selected={tab}
        attribute="data-remote-tab" inPlace />
    </div>
  );
  const list = (
    <div className={listScroll()} data-part="remote/list">
      {tab === "queue" ? <QueueList remote={remote} lost={lost} />
        : tab === "episodes" ? <EpisodeList remote={remote} lost={lost} season={season} onSeason={setSeason} />
        : <ChapterList remote={remote} at={at} lost={lost} />}
    </div>
  );
  // ON A PHONE the tabs stand under the list, beside what they change and under the thumb.
  return layout === "screen" ? <>{list}{strip}</> : <>{strip}{list}</>;
}

/** Space, left and right on a desktop; never while a field, a button or a tab has the focus. */
function useKeys(active: boolean, remote: Remote | undefined, at: number): void {
  useEffect(() => {
    if (!active || !remote?.now) return;
    const key = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      // A screen over the page draws the remote twice: one key is one command.
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || panel?.isOpen()) return;
      if (target?.closest("input, textarea, select, button, [role=tab], [role=slider], [contenteditable]")) return;
      if (event.key === " ") command(remote, remote.now!.state === "paused" ? "play" : "pause");
      else if (event.key === "ArrowLeft") jump(remote, -10_000, at);
      else if (event.key === "ArrowRight") jump(remote, 30_000, at);
      else return;
      event.preventDefault();
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [active, remote, at]);
}

/** The button of the other acts, top right. */
export function MoreActs({ deviceId }: { deviceId: number }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <button type="button" className="grid w-[44px] h-[44px] flex-none place-items-center border-0 bg-transparent text-muted-foreground [&_svg]:w-[20px] [&_svg]:h-[20px]"
      data-part="remote/more" aria-label={t(`${say}dock.more`)} onClick={() => openPanel("more", deviceId)}>
      <Icon paths={icons.more} />
    </button>
  );
}

/** The screen's own button of the other acts, there only with a player. */
export function ScreenMore({ device }: { device: Device }): ReactElement | null {
  const ui = useRemoteState();
  const { remote } = useRemote(device.state === "outdated" ? null : device.device.id);
  return hasPlayer(remote, ui, device) ? <MoreActs deviceId={device.device.id} /> : null;
}

/** Whether a television's remote has a player to command. */
export function hasPlayer(remote: Remote | undefined, ui: RemoteState, device: Device | undefined): boolean {
  return Boolean(device && device.state === "ready" && remote?.state === "ready" && remote.now
    && ui.starting?.deviceId !== device.device.id);
}

/** What the remote says aloud: the message, else the state; never the time passing. */
function Aloud({ remote, ui }: { remote: Remote | undefined; ui: RemoteState }): ReactElement {
  const { t } = useTranslation();
  const state = remote?.now?.state;
  return (
    <p className="sr-only" role="status" aria-live="polite">
      {ui.message?.text ?? (state === "paused" ? t(`${say}act.paused`) : state === "playing" ? t(`${say}act.playing`) : "")}
    </p>
  );
}

/**
 * The remote of one television.
 *
 * @param props.device The television, as the list names it.
 * @param props.layout A screen of its own, or a pane beside the list.
 * @returns It.
 */
export function RemoteView({ device, layout }: { device: Device; layout: Layout }): ReactElement {
  const { t } = useTranslation();
  const id = device.device.id;
  const ui = useRemoteState();
  const { remote, read, at, clock, lost } = useRemote(device.state === "outdated" ? null : id);
  const empty = useEmpty(device, remote, ui, lost);
  const player = hasPlayer(remote, ui, device);
  useKeys(layout === "pane" && player, remote, at);
  const starting = ui.starting?.deviceId === id ? ui.starting : null;
  if (read.isError && !remote) {
    return <SurfaceError subject={t(`${say}dock.region`)} failure={read.error} onRetry={() => void read.refetch()} />;
  }
  if (!remote && device.state === "ready") return <Reading count={3} />;
  const line = player ? lineFrom(remote!, ui, at, clock, lost) : null;

  if (layout === "pane") {
    return (
      <section className={pane()} aria-label={t(`${say}dock.region`)} data-part="remote/pane">
        <div className="flex items-center justify-between mb-4">
          <TelevisionChooser name={device.device.name} deviceId={id} />
          {player ? <MoreActs deviceId={id} /> : null}
        </div>
        {player ? (
          <div className={paneSplit()}>
            <div className={panePlayer()}>
              <RemoteHead remote={remote!} layout="pane" />
              <MessageLine line={line!} remote={remote!} ui={ui} at={at} layout="pane" />
              <RemoteBar remote={remote!} at={at} lost={lost} />
              <TransportLine remote={remote!} at={at} lost={lost} />
              <TrackLine remote={remote!} lost={lost} />
              <p className="m-0 pt-3 text-center text-2 text-muted-foreground">{t(`${say}dock.keys`)}</p>
            </div>
            <div className={paneLists()}><Lists remote={remote!} at={at} lost={lost} layout="pane" /></div>
          </div>
        ) : (
          <div className="flex-1 min-h-0 overflow-y-auto">
            {empty.body}
            <div className="mx-auto max-w-[420px]"><div className={dockActs()}>{empty.acts}</div></div>
          </div>
        )}
        <Aloud remote={remote} ui={ui} />
      </section>
    );
  }
  return (
    <div className={remoteScreen()} data-part="remote">
      <div className={remoteUpper()}>
        {player ? (
          <>
            <RemoteHead remote={remote!} layout="screen" />
            <Lists remote={remote!} at={at} lost={lost} layout="screen" />
          </>
        ) : (
          <div className="flex-1 min-h-0 overflow-y-auto">
            {ui.message ? <p className={note()} role="status">{ui.message.text}</p> : null}
            {empty.body}
          </div>
        )}
        {player ? <MessageLine line={line!} remote={remote!} ui={ui} at={at} layout="screen" /> : null}
      </div>
      <div className={remoteDock()} role="group" aria-label={t(`${say}dock.group`, { device: device.device.name })}
        data-part="remote/dock">
        <DockFirst name={device.device.name} deviceId={id} remote={remote} at={at} clock={clock} lost={lost}
          starting={starting !== null} stuck={starting?.stuck === true} />
        {player ? (
          <>
            <RemoteBar remote={remote!} at={at} lost={lost} />
            <TransportLine remote={remote!} at={at} lost={lost} />
            <TrackLine remote={remote!} lost={lost} />
          </>
        ) : <div className={dockActs()}>{empty.acts}</div>}
      </div>
      <Aloud remote={remote} ui={ui} />
    </div>
  );
}

/** The televisions' chosen one for a screen: the one asked by its address, else none. */
export function useTelevision(deviceId: number): Device | undefined {
  return useTelevisions().devices.find((one) => one.device.id === deviceId);
}
