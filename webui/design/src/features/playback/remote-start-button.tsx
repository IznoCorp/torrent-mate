// « LIRE SUR », on a media sheet: the act on top, the television it will use under it, and the way to another beside.
// Drawn only while a television is ready: without one, or without the right, the sheet is as it was.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { panel } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { actionButton } from "../../ui/variants";
import type { Schemas } from "../../lib/contract-schemas";
import { resumeQuery } from "./remote-queries";
import { useRemoteState } from "./remote-session";
import { addAfter, encodeOffer, openRemote, resumeWords, startOn, type Offer } from "./remote-start";
import { rowAct, startButton, startCaret, startSplit } from "./remote-variants";
import { televisionOf, useRemote, useTelevisions } from "./use-remote";
import { codeOf, placeOf } from "./words";

const say = "screens.playback.remote.sheet.";

/** What the sheet is of. */
export type Sheet = {
  provider: string;
  providerId: string;
  kind: "movie" | "show";
  title: string;
  poster?: string | null;
};

/**
 * The sheet's play acts.
 *
 * @param props The medium.
 * @returns Them, or nothing where no television is ready.
 */
export function PlayOnTelevision({ provider, providerId, kind, title, poster }: Sheet): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const stored = useRemoteState().deviceId;
  const ready = useTelevisions().devices.filter((one) => one.state === "ready");
  const television = televisionOf(ready, stored);
  const medium = { provider, providerId } as Schemas["MediaRef"];
  const id = television?.device.id ?? 0;
  const resume = useQuery({ ...resumeQuery(id, medium, kind), enabled: television !== undefined }).data;
  const { remote } = useRemote(television?.playing ? id : null);
  if (!television) return null;
  const film = kind === "movie";
  const known = !film && resume?.season != null && resume.episode != null;
  const code = known ? codeOf(resume.season, resume.episode) : "";
  // WHERE NOTHING IS KNOWN — the television's profile is not the reader's own — the button says « continue » alone.
  const word = known ? t(`${say}continueEpisode`, { code }) : t(`${say}continue`);
  const offer = (request: Partial<Offer["request"]> & Pick<Offer["request"], "scope">): Offer => ({
    request: { medium, kind, ...request }, title, sub: code || undefined, poster,
  });
  // A SHOW CONTINUES FROM ITS FIRST UNFINISHED EPISODE and goes on after it; where nobody knows which, the server says
  // so and the remote asks for an episode.
  const main = offer(film ? { scope: "film" } : { scope: "next" });
  const from = resume?.positionMs ? resumeWords(code, placeOf(resume.positionMs)) : "";
  // On a desktop the poster hangs 40 px under the hero: the acts start below it.
  return (
    <div className="flex flex-col gap-4 py-4 desk:pt-[48px]" data-part="remote/play-on">
      <div className={startSplit()}>
        <button type="button" className={startButton()} data-part="remote/start"
          aria-label={t(`${say}${from ? "nameAt" : "name"}`, { word, device: television.device.name, time: placeOf(resume?.positionMs ?? 0) })}
          onClick={() => startOn(television, main)}>
          <Icon paths={icons.play} />
          <span>
            <span className="block">{word}</span>
            <small>{television.device.name}</small>
          </span>
        </button>
        <button type="button" className={startCaret()} data-part="remote/start-choose"
          aria-label={t(`${say}${ready.length > 1 ? "chooseOther" : "choose"}`)}
          onClick={() => void panel.produce("remote", `playon:${id}:${encodeOffer(main)}`)}>
          <Icon paths={icons.down} />
        </button>
      </div>
      {from ? <p className="m-0 text-center text-3 text-muted-foreground">{from}</p> : null}
      <div className="flex gap-4">
        {film && resume?.positionMs ? (
          <button type="button" className={actionButton({ size: "screen", kind: "panelAction" })} data-part="remote/from-start"
            onClick={() => startOn(television, offer({ scope: "film", positionMs: 0 }))}>
            {t(`${say}fromStart`)}
          </button>
        ) : null}
        {!film ? (
          <button type="button" className={actionButton({ size: "screen", kind: "panelAction" })} data-part="remote/random"
            onClick={() => startOn(television, offer({ scope: "show", order: "random" }))}>
            {t(`${say}random`)}
          </button>
        ) : null}
        {remote?.queue?.editable && remote.now ? (
          <button type="button" className={actionButton({ size: "screen", kind: "panelAction" })} data-part="remote/add-next"
            onClick={() => addAfter(remote, offer(film ? { scope: "film" } : { scope: "next", season: resume?.season, episode: resume?.episode }))}>
            {t(`${say}addNext`)}
          </button>
        ) : null}
      </div>
      <p className="m-0 text-center text-2 text-muted-foreground">{t(`${say}${film ? "filmResume" : "showResume"}`)}</p>
    </div>
  );
}

/**
 * The triangle of one held episode on its sheet: a row proposes, the triangle starts. Drawn for who may command, once a
 * television was ready; where none is now, it leads to the remote, which says what to do.
 *
 * @param props The show, and the episode.
 * @returns It, or nothing.
 */
export function EpisodeOnTelevision({ provider, providerId, title, poster, season, episode }: Omit<Sheet, "kind"> & {
  season: number;
  episode: number;
}): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const stored = useRemoteState().deviceId;
  const { everReady, devices } = useTelevisions();
  const television = televisionOf(devices, stored);
  if (!everReady || !television) return null;
  const code = codeOf(season, episode);
  const medium = { provider, providerId } as Schemas["MediaRef"];
  return (
    <button type="button" className={`${rowAct({ kind: "play" })} self-center -my-4 !h-[44px]`} data-part="remote/episode-play"
      aria-label={t(`${say}episodeName`, { code, device: television.device.name })}
      onClick={() => (television.state === "ready"
        ? startOn(television, { request: { medium, kind: "show", scope: "episode", season, episode }, title, sub: code, poster })
        : openRemote(television.device.id))}>
      <Icon paths={icons.play} />
    </button>
  );
}
