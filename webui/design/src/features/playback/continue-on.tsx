// « CONTINUER SUR… »: a playback under way goes on, at the same place, on another player that is ready. The server does
// both ends in one act, the new one first, so that a phone that sleeps leaves nothing half done. It is drawn for whoever
// may both command a player and stop a playback, and only while another player is ready.
import type { ReactElement } from "react";
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { useRights } from "../../lib/account";
import { isRequestFailure, send, sharedQueryClient } from "../../lib/query-client";
import { PLAYBACK_NOW_KEY, REMOTE_KEY } from "../../lib/query-keys";
import { readCondition } from "../../lib/relay-condition";
import { panel, toast } from "../../lib/shell-doors";
import { writeUiState } from "../../lib/store-access";
import { actionButton } from "../../ui/variants";
import { chooseDevice, tell } from "./remote-session";
import { onPage, openRemote } from "./remote-start";
import { useTelevisions } from "./use-remote";

const say = (key: string, values: Record<string, string> = {}): string =>
  i18next.t(`screens.playback.remote.continue.${key}`, values);

/** The playback that is moved, as a panel's subject holds it. */
export type Source = {
  deviceId: number;
  /** The player's name. */
  name: string;
  title: string;
  /** The playback, when it was read among what plays. */
  playId?: string;
  /** The item on the player, when its remote was read. */
  expects?: string;
};

export const encodeSource = (source: Source): string => encodeURIComponent(JSON.stringify(source));
export const decodeSource = (text: string): Source => JSON.parse(decodeURIComponent(text)) as Source;

/** How long the plate says that it is being done: longer than the server waits. */
const MOVING_MS = 60_000;
/** How long an outcome that is not the expected one stays. */
const SAID_MS = 20_000;

let moving = false;

/** Puts the module back, for a test. */
export function forgetContinue(): void {
  moving = false;
}

/**
 * The players a playback may go to, for whoever may move one.
 *
 * @param deviceId The one that plays it.
 * @returns The ready ones but that one; none without both rights or while the remote is off.
 */
export function useContinueTargets(deviceId: number): Schemas["RemoteDevice"][] {
  const rights = useRights();
  const { on, devices } = useTelevisions();
  if (!on || !rights.holds("playback.command") || !rights.holds("playback.stop")) return [];
  return devices.filter((one) => one.state === "ready" && one.device.id !== deviceId);
}

/** Opens the list of the players the playback may go to. */
export function openContinue(source: Source): void {
  void panel.produce("remote", `continueon:${source.deviceId}:${encodeSource(source)}`);
}

/** The button under a playback's facts; nothing where no other player is ready. */
export function ContinueButton({ source }: { source: Source }): ReactElement | null {
  const { t } = useTranslation();
  if (useContinueTargets(source.deviceId).length === 0) return null;
  return (
    <button type="button" className={actionButton({ size: "screen", kind: "panelAction" })} data-part="remote/continue"
      onClick={() => openContinue(source)}>
      {t("screens.playback.remote.continue.act")}
    </button>
  );
}

/** What a refusal comes to, in words: the old player plays on, and why. */
function reason(code: string, device: string, from: string): string | undefined {
  const words: Record<string, string> = {
    "remote.not_started": "notStarted", "remote.not_accepted": "refused", "remote.no_answer": "noAnswer",
    "remote.device_gone": "gone", "remote.moved": "changed",
  };
  if (words[code]) return say(words[code], { device, from });
  return code === "playback.ended" ? i18next.t("refusals.playback.ended") : undefined;
}

/**
 * Moves the playback to another player, then hands the remote to it.
 *
 * @param target The player it goes to.
 * @param source The playback.
 * @param replaces The item the target plays that this takes the place of.
 */
export async function continueOn(
  target: Schemas["PlaybackDevice"], source: Source, replaces: string | null | undefined,
): Promise<void> {
  // Read among what plays, the act was made away from the remote: its plate is not drawn there.
  const voice = source.playId ? onPage : tell;
  if (readCondition().condition === "lost" || globalThis.navigator?.onLine === false) {
    return voice(i18next.t("screens.playback.remote.msg.notSent"), { tone: "danger" });
  }
  if (moving) return;
  moving = true;
  const names = { device: target.name, from: source.name };
  // A PAGE'S MESSAGE HAS NO LIFE OF ITS OWN CHOOSING: it stands until the outcome takes its place.
  if (source.playId) toast?.show({ message: say("moving", names), standing: true });
  else tell(say("moving", names), {}, MOVING_MS);
  try {
    const answer = await send<{ outcome: "moved" | "both" }>("POST", `${REMOTE_KEY[0]}/${target.id}/continue`, {
      fromDevice: source.deviceId,
      ...(source.expects ? { expects: source.expects } : {}),
      ...(source.playId ? { playId: source.playId } : {}),
      ...(replaces ? { replaces } : {}),
      message: say("screenMessage", names),
    });
    // THE REMOTE NOW SERVES THE NEW ONE. Somebody gone elsewhere meanwhile is not dragged back.
    const path = globalThis.location?.pathname ?? "";
    if (path.startsWith("/playback/")) openRemote(target.id, true);
    else {
      chooseDevice(target.id);
      if (path === "/playback") writeUiState({ playChosen: undefined });
    }
    if (source.playId) toast?.hide();
    const both = typeof answer === "object" && answer.outcome === "both";
    tell(say(both ? "both" : "moved", names), both ? { tone: "warn" } : {}, both ? SAID_MS : undefined);
  } catch (failure) {
    const said = isRequestFailure(failure) ? reason(String(failure.code ?? ""), target.name, source.name) : say("lost");
    // Anything else (a right taken away, the remote off): the reads say what is left to draw.
    voice(said ?? say("nothing"), { tone: "warn" }, SAID_MS);
  } finally {
    moving = false;
    void sharedQueryClient?.invalidateQueries({ queryKey: REMOTE_KEY });
    void sharedQueryClient?.invalidateQueries({ queryKey: PLAYBACK_NOW_KEY });
  }
}
