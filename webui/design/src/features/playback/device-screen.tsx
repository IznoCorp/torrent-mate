// One device's screen, `/playback/{deviceId}`: what plays on it. The remote of lot 2 takes this address and this screen.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { useDesktop } from "../../lib/desktop";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { bridge } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { backAction, body, emptyNote, screen, screenBar, screenBarNote, scrollport } from "../../ui/variants";
import { PlaybackDetail } from "./detail";
import { useNow } from "./parts";
import { playbacksQuery } from "./queries";
import { RemoteView, ScreenMore, useTelevision } from "./remote-view";
import { useTelevisions } from "./use-remote";
import { deviceOf } from "./words";

/**
 * The screen.
 *
 * @returns The device's playback, or that nothing plays there any more.
 */
export function DeviceScreen(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const { deviceId } = useParams({ from: "/playback/$deviceId" });
  // What plays is read by whoever may see it; a television's remote reads for itself.
  const maySee = useRights().holds("playback.view");
  const read = useQuery({ ...playbacksQuery, enabled: maySee });
  const now = useNow(read.dataUpdatedAt);
  const playback = read.data?.playbacks.find((one) => String(one.device?.id) === deviceId);
  // A TELEVISION OF THE REMOTE takes this screen; any other device keeps its playback's detail.
  const television = useTelevision(Number(deviceId));
  const { reading: televisionsReading } = useTelevisions();
  // ON A DESKTOP the remote is the pane's drawing, its lists beside its player.
  const beside = useDesktop();
  const name = television?.device.name ?? (playback ? deviceOf(playback.device) : "");
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key={`playback:${deviceId}`}
      aria-label={name || t("navigation.pages.play")}>
      {/* Over a television's pane the bar keeps the pane's own edge: « Retour » above what it leaves. */}
      <div className={screenBar(television && beside ? { over: "page" } : {})} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.playback.back")}
        </button>{" "}
        {television && !beside ? <span className="ml-auto"><ScreenMore device={television} /></span>
          : television ? null : <span className={screenBarNote()}>{name}</span>}
      </div>
      {television ? (
        <RemoteView key={television.device.id} device={television} layout={beside ? "pane" : "screen"} />
      ) : (
      <div className={scrollport()} data-part="viewport">
        <div className={body({ bounded: true })} data-part="surface/body">
          {!maySee ? (
            // WHAT PLAYS IS NOT READ here: nothing is said of it, only that no player of the remote stands at this address.
            televisionsReading ? <Reading count={3} /> : (
              <div className={emptyNote()} data-part="playback/no-device">
                <b>{t("screens.playback.noDevice")}</b>
              </div>
            )
          ) : read.isError && !read.data ? (
            <SurfaceError subject={t("screens.playback.nowSubject")} failure={read.error} onRetry={() => void read.refetch()} />
          ) : !read.data ? <Reading count={3} /> : playback ? <PlaybackDetail playback={playback} now={now} /> : (
            <div className={emptyNote()} data-part="playback/idle">
              <b>{t("screens.playback.idle")}</b>
            </div>
          )}
        </div>
      </div>
      )}
    </section>
  );
}
