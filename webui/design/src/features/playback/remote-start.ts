// STARTING SOMETHING ON A TELEVISION FROM A PAGE OF THE LIBRARY: a television that already plays is asked about first,
// and a title once started leads to its remote.
import i18next from "i18next";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { go } from "../../lib/navigate";
import { panel } from "../../lib/shell-doors";
import { closeThenApply } from "../../ui/pill-select";
import { chooseDevice, play, queueAct } from "./remote-session";

/** What a sheet offers to play, carried to the panels that ask about it. */
export type Offer = {
  request: Schemas["RemotePlayRequest"];
  title: string;
  sub?: string;
  poster?: string | null;
};

/** An offer as a panel's subject holds it, and back. */
export const encodeOffer = (offer: Offer): string => encodeURIComponent(JSON.stringify(offer));
export const decodeOffer = (text: string): Offer => JSON.parse(decodeURIComponent(text)) as Offer;

/** The address of one television's remote. */
export const openRemote = (deviceId: number, replace = false): void => {
  chooseDevice(deviceId);
  go({ to: "/playback/$deviceId", params: { deviceId: String(deviceId) }, replace });
};

/** Starts the offer on a television, and shows its remote. */
export function launch(deviceId: number, offer: Offer, replaces?: string | null): void {
  play(deviceId, { ...offer.request, ...(replaces ? { replaces } : {}) }, offer);
  openRemote(deviceId);
}

/**
 * Starts the offer, asking first where the television already plays.
 *
 * @param device The television chosen.
 * @param offer What to play.
 */
export function startOn(device: Schemas["RemoteDevice"], offer: Offer): void {
  const id = device.device.id;
  if (!device.playing) return closeThenApply(() => launch(id, offer));
  chooseDevice(id);
  void panel.produce("remote", `busy:${id}:${encodeOffer(offer)}`);
}

/** Puts the offer just behind what plays, without interrupting it. */
export function addAfter(remote: Remote | undefined, offer: Offer): void {
  if (!remote?.queue) return;
  queueAct(remote, "add", {
    medium: offer.request.medium, season: offer.request.season, episode: offer.request.episode,
    ...(remote.now ? { after: remote.now.item } : {}),
  }, () => undefined);
}

/** The words of an offer's place: « S02E05, reprise à 21:14 ». */
export const resumeWords = (code: string, time: string): string =>
  i18next.t(`screens.playback.remote.panel.${code ? "resumeEpisode" : "resume"}`, { code, time });
