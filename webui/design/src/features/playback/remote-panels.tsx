// THE REMOTE'S PANELS: the television chooser, the tracks, the volume, the other acts, one item of the list, one
// episode, and « Lire sur… ». Each block reads for itself, so it stays true while it is open.
import { useState, type ReactElement, type ReactNode } from "react";
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { panel, screens } from "../../lib/shell-doors";
import { CHOICES_STAND, registerBlock, registerProducer, type PanelDescriptor } from "../../ui/panel/contract";
import { closeThenApply } from "../../ui/pill-select";
import { Disclosure } from "../../ui/disclosure";
import { Icon } from "../../ui/icon";
import { Switch } from "../../ui/switch";
import { actionButton, option, optionMark } from "../../ui/variants";
import { Picture } from "./remote-picture";
import { continueOn, decodeSource, encodeSource, openContinue, useContinueTargets, type Source } from "./continue-on";
import { showKey, useShowEpisodes, useShownSeason } from "./remote-lists";
import { remoteDevicesQuery, remoteQuery } from "./remote-queries";
import {
  chooseDevice, chooseSeason, command, describe, followingItems, passage, play, queueAct, seekTo, tell, useRemoteState,
} from "./remote-session";
import { addAfter, decodeOffer, encodeOffer, launch, mayAdd, onPage, openRemote, startOn, type Offer } from "./remote-start";
import { remotePanel } from "./remote-variants";
import { useRemote, useTelevisions } from "./use-remote";
import { codeOf, titleOf } from "./words";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    remote: { view: string; deviceId: number; argument: string };
  }
}

const say = "screens.playback.remote.panel.";
const msg = "screens.playback.remote.msg.";

type Device = Schemas["RemoteDevice"];

const VOLUME_STEP = 5;

/** One act of a panel. */
function PanelAct({ label, hint, onClick, part, danger = false, disabled = false }: {
  label: string;
  hint?: string;
  onClick: () => void;
  part: string;
  danger?: boolean;
  disabled?: boolean;
}): ReactElement {
  return (
    <div>
      <button type="button" className={actionButton({ size: "screen", kind: "panelAction", ...(danger ? { tone: "danger" as const } : {}) })}
        data-part={part} onClick={onClick} disabled={disabled}>
        {label}
      </button>
      {hint ? <p className="m-0 pt-2 text-center text-3 text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

/** One choice among several. */
function Radio({ checked, label, hint, onClick, disabled = false, part }: {
  checked: boolean;
  label: ReactNode;
  hint?: string;
  onClick: () => void;
  disabled?: boolean;
  part: string;
}): ReactElement {
  return (
    <button type="button" role="radio" aria-checked={checked} className={option()} data-part={part} onClick={onClick}
      disabled={disabled}>
      <span className={optionMark({ kind: "radio" })} />
      <span className="min-w-0">
        <span className="block text-5">{label}</span>
        {hint ? <span className="block text-3 text-muted-foreground">{hint}</span> : null}
      </span>
    </button>
  );
}

const Column = ({ children, label }: { children: ReactNode; label?: string }) => (
  <div className="flex flex-col gap-4" role={label ? "radiogroup" : undefined} aria-label={label}>{children}</div>
);

/** What a television's row says under its name. */
function deviceWords(one: Device): string {
  if (one.state === "seen") return i18next.t(`${say}silent`);
  return one.playing ? i18next.t(`${say}plays`, { title: titleOf(one.playing) }) : i18next.t(`${say}ready`);
}

/** The televisions, one of them chosen. */
function Devices({ chosen }: { chosen: number }): ReactElement {
  const { t } = useTranslation();
  const { devices } = useTelevisions();
  return (
    <>
      <Column label={t(`${say}televisions`)}>
        {devices.map((one) => (
          <Radio key={one.device.id} part="remote/device-choice" checked={one.device.id === chosen} label={one.device.name}
            hint={deviceWords(one)}
            onClick={() => closeThenApply(() => {
              if (location.pathname.startsWith("/playback/")) openRemote(one.device.id, true);
              else chooseDevice(one.device.id);
            })} />
        ))}
      </Column>
      <Disclosure summary={t(`${say}missing`)} data-part="remote/missing">
        <p className="m-0 pt-3 text-4 leading-[1.5] text-muted-foreground">{t(`${say}missingOpen`)}</p>
        <p className="m-0 pt-3 text-4 leading-[1.5] text-muted-foreground">{t(`${say}missingPhones`)}</p>
      </Disclosure>
    </>
  );
}

/** The languages or the subtitles. */
function Tracks({ remote, kind, at }: { remote: Remote; kind: "audio" | "subtitles"; at: number }): ReactElement {
  const { t } = useTranslation();
  const tracks = remote[kind];
  const put = (value: number) => closeThenApply(() => command(remote, kind, { value }));
  const none = !tracks.some((track) => track.selected);
  return (
    <>
      <Column label={t(`${say}${kind === "audio" ? "language" : "subtitles"}`)}>
        {kind === "subtitles" ? (
          <Radio part="remote/track" checked={none} label={t("screens.playback.remote.dock.noSubtitles")} onClick={() => put(0)} />
        ) : null}
        {tracks.map((track) => (
          <Radio key={track.id} part="remote/track" checked={track.selected} label={track.label} onClick={() => put(track.id)} />
        ))}
      </Column>
      {kind === "subtitles" && none && remote.controls.includes("seek") && tracks.length > 0 ? (
        <Column>
          <PanelAct label={t(`${say}replay`)} part="remote/replay" onClick={() => closeThenApply(() => {
            seekTo(remote, Math.max(0, at - 10_000), at, t(`${msg}passage`));
            passage(remote, at);
          })} />
        </Column>
      ) : null}
    </>
  );
}

/** Plex's own sound. */
function Volume({ remote }: { remote: Remote }): ReactElement {
  const { t } = useTranslation();
  const { pending } = useRemoteState();
  const value = pending.volume?.value ?? remote.volume ?? 0;
  const put = (next: number) => command(remote, "volume", { value: Math.max(0, Math.min(100, next)) });
  const step = (words: string, next: number, mark: string) => (
    <button type="button" className={actionButton({ size: "screen", kind: "panelAction" })} aria-label={words}
      data-part="remote/volume-step" onClick={() => put(next)}>
      {mark}
    </button>
  );
  return (
    <>
      <div className="flex items-center gap-5" role="group" aria-label={t(`${say}volume`)}>
        {step(t(`${say}lower`), value - VOLUME_STEP, "−")}
        <b className="flex-none w-[64px] text-center text-7 tabular-nums" role="status">{value}</b>
        {step(t(`${say}raise`), value + VOLUME_STEP, "+")}
      </div>
      <p className="m-0 pt-5 text-3 leading-[1.5] text-muted-foreground">{t(`${say}volumeHint`)}</p>
    </>
  );
}

/** Keeps the screen on while the remote is open, where the browser can. */
function Awake(): ReactElement | null {
  const { t } = useTranslation();
  const [held, setHeld] = useState<WakeLockSentinel | null>(null);
  if (!("wakeLock" in navigator)) return null;
  const turn = async () => {
    if (held) {
      await held.release();
      return setHeld(null);
    }
    try {
      setHeld(await navigator.wakeLock.request("screen"));
    } catch {
      setHeld(null);
    }
  };
  return (
    <SwitchRow label={t(`${say}awake`)} hint={t(`${say}awakeHint`)} checked={held !== null} onClick={() => void turn()} part="remote/awake" />
  );
}

function SwitchRow({ label, hint, checked, onClick, part }: {
  label: string;
  hint: string;
  checked: boolean;
  onClick: () => void;
  part: string;
}): ReactElement {
  return (
    <div className="flex items-center justify-between gap-5 min-h-[52px]">
      <span>
        <span className="block text-5">{label}</span>
        <span className="block text-3 text-muted-foreground">{hint}</span>
      </span>
      <Switch checked={checked} label={label} onClick={onClick} data-part={part} />
    </div>
  );
}

/** The sheet of what is named, over whatever page is up. */
function openSheet(played: Schemas["MediumPlayed"]): void {
  if (!played.medium) return;
  screens.mediaSheet(titleOf(played), {
    title: titleOf(played), poster: played.poster ?? null,
    ids: { [played.medium.provider]: played.medium.providerId }, kind: played.kind === "movie" ? "movie" : "show",
  });
}

/** The other acts on what plays. */
function MoreChoices({ remote }: { remote: Remote }): ReactElement {
  const { t } = useTranslation();
  const now = remote.now;
  const played = remote.played;
  const film = played?.kind === "movie";
  const stopAfter = Boolean(remote.queue?.stopAfter);
  const elsewhere = useContinueTargets(remote.device.id).length > 0;
  return (
    <Column>
      {elsewhere && now && played ? (
        <PanelAct label={t("screens.playback.remote.continue.act")} part="remote/continue" onClick={() =>
          openContinue({ deviceId: remote.device.id, name: remote.device.name, title: titleOf(played), expects: now.item })} />
      ) : null}
      {played?.medium ? <PanelAct label={t(`${say}see`)} part="remote/see" onClick={() => closeThenApply(() => openSheet(played))} /> : null}
      {now && remote.controls.includes("seek") ? (
        <PanelAct label={t(`${say}restart`)} part="remote/restart" onClick={() => closeThenApply(() =>
          seekTo(remote, 0, now.positionMs, t(`${msg}fromStart`)))} />
      ) : null}
      {remote.queue?.editable ? (
        <SwitchRow label={t(`${say}stopAfter`)} hint={t(`${say}${film ? "stopAfterFilm" : "stopAfterEpisode"}`)}
          checked={stopAfter} part="remote/stop-after"
          onClick={() => queueAct(remote, "stopAfter", { on: !stopAfter }, () => tell(t(`${msg}${stopAfter ? "stopAfterOff" : "stopAfterOn"}`)))} />
      ) : null}
      <Awake />
      {remote.controls.includes("stop") ? (
        <div className="mt-4 border-t border-border pt-5">
          <PanelAct label={t(`${say}stop`)} hint={t(`${say}stopHint`)} danger part="remote/stop"
            onClick={() => closeThenApply(() => command(remote, "stop"))} />
        </div>
      ) : null}
    </Column>
  );
}

/** One item of what follows: everything the drag does, and more, by a tap. */
function QueueItem({ remote, item }: { remote: Remote; item: string }): ReactElement | null {
  const { t } = useTranslation();
  const order = followingItems(remote);
  const index = order.indexOf(item);
  const held = remote.queue?.items.find((one) => one.item === item);
  if (!held || index < 0) return null;
  const { played } = held;
  const editable = Boolean(remote.queue?.editable);
  const move = (to: number) => {
    const rest = order.filter((one) => one !== item);
    const after = to === 0 ? remote.now?.item : rest[to - 1];
    closeThenApply(() => queueAct(remote, "move", { item, ...(after ? { after } : {}) }));
  };
  return (
    <Column>
      {played.medium ? (
        <PanelAct label={t(`${say}playNow`)} part="remote/play-now" onClick={() => closeThenApply(() => play(remote.device.id, {
          medium: played.medium!, kind: played.kind === "movie" ? "movie" : "show",
          scope: played.kind === "movie" ? "film" : "episode",
          ...(played.kind === "movie" ? {} : { season: played.season ?? null, episode: played.episode ?? null }),
          ...(remote.now ? { replaces: remote.now.item } : {}),
        }, describe(played)))} />
      ) : null}
      {editable ? (
        <>
          <PanelAct label={t(`${say}earlier`)} part="remote/earlier" disabled={index === 0} onClick={() => move(index - 1)} />
          <PanelAct label={t(`${say}later`)} part="remote/later" disabled={index === order.length - 1} onClick={() => move(index + 1)} />
          <PanelAct label={t(`${say}remove`)} part="remote/remove" onClick={() => closeThenApply(() => {
            const before = followingItems(remote);
            queueAct(remote, "remove", { item }, () => tell(t(`${msg}removed`), {
              act: "order", actText: t(`${msg}cancel`), run: () => queueAct(remote, "order", { items: before }),
            }));
          })} />
        </>
      ) : null}
      {played.medium ? <PanelAct label={t(`${say}see`)} part="remote/see" onClick={() => closeThenApply(() => openSheet(played))} /> : null}
    </Column>
  );
}

/** One episode of the show that plays. */
function EpisodeChoice({ remote, argument }: { remote: Remote; argument: string }): ReactElement | null {
  const { t } = useTranslation();
  const played = remote.played;
  const { bySeason } = useShowEpisodes(played?.medium);
  const [season, number] = argument.split(".").map(Number);
  const episode = (bySeason[String(season)] ?? []).find((one) => one.number === number);
  if (!episode || !played?.medium) return null;
  const medium = played.medium;
  const id = remote.device.id;
  const replaces = remote.now ? { replaces: remote.now.item } : {};
  const request = { medium, kind: "show" as const, scope: "episode" as const, season, episode: number };
  return (
    <Column>
      <Picture size="wide" sources={[episode.still, played.poster]} fallback={codeOf(season, number)} />
      <PanelAct label={t(`${say}playOn`, { device: remote.device.name })} part="remote/play-now" onClick={() => closeThenApply(() =>
        play(id, { ...request, ...replaces }, describe({ ...played, season, episode: number, still: episode.still })))} />
      {remote.queue?.editable ? (
        <PanelAct label={t(`${say}addNext`)} part="remote/add-next" onClick={() => closeThenApply(() =>
          addAfter(remote, { request, title: titleOf(played) }))} />
      ) : null}
      <PanelAct label={t(`${say}randomSeasonN`, { season })} part="remote/random-season" onClick={() => closeThenApply(() =>
        play(id, { medium, kind: "show", scope: "season", season, order: "random", ...replaces }, { title: titleOf(played) },
          false, t(`${msg}seasonShuffled`, { season })))} />
      <PanelAct label={t(`${say}see`)} part="remote/see" onClick={() => closeThenApply(() => openSheet(played))} />
    </Column>
  );
}

/** The seasons of the show that plays, one of them listed. */
function Seasons({ remote }: { remote: Remote }): ReactElement | null {
  const { t } = useTranslation();
  const medium = remote.played?.medium;
  const { seasons } = useShowEpisodes(medium);
  const shown = useShownSeason(remote.played, seasons);
  if (!medium) return null;
  return (
    <Column label={t("screens.playback.remote.list.season")}>
      {seasons.map((number) => (
        <Radio key={number} part="remote/season-choice" checked={number === shown}
          label={t("screens.playback.remote.list.seasonN", { season: number })}
          onClick={() => closeThenApply(() => chooseSeason(showKey(medium), number))} />
      ))}
    </Column>
  );
}

/** One held episode of a show's sheet: on the television of this device, after what it plays, or on another. */
function SheetEpisode({ offer, deviceId }: { offer: Offer; deviceId: number }): ReactElement | null {
  const { t } = useTranslation();
  const { devices } = useTelevisions();
  const television = devices.find((one) => one.device.id === deviceId);
  const { remote } = useRemote(television?.state === "ready" && television.playing ? deviceId : null);
  if (!television) return null;
  const ready = television.state === "ready";
  const others = devices.some((one) => one.state === "ready" && one.device.id !== deviceId);
  return (
    <Column>
      {/* ONE THAT CANNOT START IT NOW leads to its remote, which says what to do. */}
      <PanelAct label={t(`${say}playOn`, { device: television.device.name })} part="remote/play-now"
        hint={ready ? undefined : deviceWords(television)}
        onClick={() => (ready ? startOn(television, offer) : closeThenApply(() => openRemote(deviceId)))} />
      {remote?.queue?.editable ? (
        <PanelAct label={t(`${say}addNext`)} part="remote/add-next" onClick={() => closeThenApply(() => addAfter(remote, offer, onPage))} />
      ) : null}
      {others ? (
        <PanelAct label={t(`${say}other`)} part="remote/other"
          onClick={() => void panel.produce("remote", `playon:${deviceId}:${encodeOffer(offer)}`)} />
      ) : null}
    </Column>
  );
}

/** « Lire sur… » and « Lire ensuite sur… »: one tap plays. */
function PlayOn({ offer, chosen, add }: { offer: Offer; chosen: number; add: boolean }): ReactElement {
  const { t } = useTranslation();
  const { devices } = useTelevisions();
  const ready = devices.filter((one) => one.state === "ready" && (!add || one.playing));
  return (
    <>
      <Column label={t(`${say}televisions`)}>
        {ready.map((one) => (
          <AddOrPlay key={one.device.id} device={one} offer={offer} add={add} chosen={one.device.id === chosen} />
        ))}
      </Column>
      <p className="m-0 pt-5 text-3 leading-[1.5] text-muted-foreground">
        {t(`${say}${offer.request.kind === "movie" ? "playOnFilm" : "playOnShow"}`)}
      </p>
    </>
  );
}

function AddOrPlay({ device, offer, add, chosen }: { device: Device; offer: Offer; add: boolean; chosen: boolean }): ReactElement {
  const { remote } = useRemote(add ? device.device.id : null);
  return (
    <Radio part="remote/device-choice" checked={chosen} label={device.device.name} hint={deviceWords(device)}
      onClick={() => (add ? closeThenApply(() => addAfter(remote, offer, onPage)) : startOn(device, offer))} />
  );
}

/** The television chosen already plays: replace, play after, or another. */
function Busy({ remote, offer }: { remote: Remote; offer: Offer }): ReactElement {
  const { t } = useTranslation();
  const id = remote.device.id;
  return (
    <Column>
      <PanelAct label={t(`${say}replace`, { title: offer.title })} part="remote/replace" onClick={() => closeThenApply(() =>
        launch(id, offer, remote.now?.item))} />
      {remote.queue?.editable && mayAdd(offer) ? (
        <PanelAct label={t(`${say}addWithout`)} part="remote/add-next" onClick={() => closeThenApply(() => addAfter(remote, offer, onPage))} />
      ) : null}
      <PanelAct label={t(`${say}other`)} part="remote/other" onClick={() =>
        void panel.produce("remote", `playon:${id}:${encodeURIComponent(JSON.stringify(offer))}`)} />
    </Column>
  );
}

/** « Continuer sur… »: one tap moves the playback; a player that already plays is asked about first. */
function ContinueOn({ source }: { source: Source }): ReactElement {
  const { t } = useTranslation();
  const targets = useContinueTargets(source.deviceId);
  return (
    <>
      <Column label={t(`${say}televisions`)}>
        {targets.map((one) => (
          <Radio key={one.device.id} part="remote/device-choice" checked={false} label={one.device.name} hint={deviceWords(one)}
            onClick={() => (one.playing
              ? void panel.produce("remote", `continuebusy:${one.device.id}:${encodeSource(source)}`)
              : closeThenApply(() => void continueOn(one.device, source, null)))} />
        ))}
      </Column>
      <p className="m-0 pt-5 text-3 leading-[1.5] text-muted-foreground">
        {t("screens.playback.remote.continue.hint", { from: source.name })}
      </p>
    </>
  );
}

/** The player chosen to go on already plays: replace, or another. */
function ContinueBusy({ remote, source }: { remote: Remote; source: Source }): ReactElement {
  const { t } = useTranslation();
  return (
    <Column>
      <PanelAct label={t(`${say}replace`, { title: source.title })} part="remote/replace" onClick={() =>
        closeThenApply(() => void continueOn(remote.device, source, remote.now?.item))} />
      <PanelAct label={t(`${say}other`)} part="remote/other" onClick={() => openContinue(source)} />
    </Column>
  );
}

/** One panel of the remote, drawn from what is read now. */
function RemoteBlock({ view, deviceId, argument }: { view: string; deviceId: number; argument: string }): ReactElement | null {
  const needsRemote = !["devices", "playon", "add", "sheetepisode", "continueon"].includes(view);
  const { remote, at } = useRemote(needsRemote ? deviceId : null);
  useTranslation();
  useEngineDrawing();
  if (view === "devices") return <Devices chosen={deviceId} />;
  if (view === "playon" || view === "add") return <PlayOn offer={decodeOffer(argument)} chosen={deviceId} add={view === "add"} />;
  if (view === "continueon") return <ContinueOn source={decodeSource(argument)} />;
  if (view === "sheetepisode") return <SheetEpisode offer={decodeOffer(argument)} deviceId={deviceId} />;
  if (!remote) return null;
  if (view === "season") return <Seasons remote={remote} />;
  if (view === "audio" || view === "subtitles") return <Tracks remote={remote} kind={view} at={at} />;
  if (view === "volume") return <Volume remote={remote} />;
  if (view === "queue") return <QueueItem remote={remote} item={argument} />;
  if (view === "episode") return <EpisodeChoice remote={remote} argument={argument} />;
  if (view === "continuebusy") return <ContinueBusy remote={remote} source={decodeSource(argument)} />;
  if (view === "busy") return <Busy remote={remote} offer={decodeOffer(argument)} />;
  return <MoreChoices remote={remote} />;
}

registerBlock("remote", (block) => (
  <div className={remotePanel()}><RemoteBlock view={block.view} deviceId={block.deviceId} argument={block.argument} /></div>
));

registerProducer("remote", {
  followsEvents: false, because: CHOICES_STAND,
  produce: (subject, cache): PanelDescriptor | null => {
    const [view, id, ...rest] = subject.split(":");
    const argument = rest.join(":");
    const deviceId = Number(id);
    const remote = cache.held<Remote>(remoteQuery(deviceId).queryKey);
    const name = cache.held<{ devices: Device[] }>(remoteDevicesQuery.queryKey)?.devices
      .find((one) => one.device.id === deviceId)?.device.name ?? "";
    const titles: Record<string, () => string> = {
      devices: () => i18next.t(`${say}devices`), audio: () => i18next.t(`${say}language`),
      subtitles: () => i18next.t(`${say}subtitles`), volume: () => i18next.t(`${say}volume`),
      playon: () => i18next.t(`${say}playOnTitle`), add: () => i18next.t(`${say}addTitle`),
      busy: () => i18next.t(`${say}busy`, { device: name }),
      continueon: () => i18next.t("screens.playback.remote.continue.act"),
      continuebusy: () => i18next.t(`${say}busy`, { device: name }),
      more: () => (remote?.played ? titleOf(remote.played) : name),
      queue: () => {
        const played = remote?.queue?.items.find((one) => one.item === argument)?.played;
        return played ? played.title || titleOf(played) : name;
      },
      season: () => i18next.t("screens.playback.remote.list.season"),
      sheetepisode: () => {
        const offer = decodeOffer(argument);
        return [offer.title, offer.sub].filter(Boolean).join(" · ");
      },
      episode: () => {
        const [season, episode] = argument.split(".").map(Number);
        return codeOf(season, episode);
      },
    };
    const title = titles[view]?.();
    if (title === undefined) return null;
    return { title, blocs: [{ type: "remote", view, deviceId, argument }] };
  },
});

