// One device's screen, `/playback/{deviceId}`: what plays on it. The remote of lot 2 takes this address and this screen.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { bridge } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { backAction, body, emptyNote, screen, screenBar, screenBarNote, scrollport } from "../../ui/variants";
import { PlaybackDetail } from "./detail";
import { useNow } from "./parts";
import { playbacksQuery } from "./queries";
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
  const read = useQuery(playbacksQuery);
  const now = useNow(read.dataUpdatedAt);
  const playback = read.data?.playbacks.find((one) => String(one.device?.id) === deviceId);
  const name = playback ? deviceOf(playback.device) : "";
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key={`playback:${deviceId}`}
      aria-label={name || t("navigation.pages.play")}>
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.playback.back")}
        </button>{" "}
        <span className={screenBarNote()}>{name}</span>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body({ bounded: true })} data-part="surface/body">
          {read.isError && !read.data ? (
            <SurfaceError subject={t("screens.playback.nowSubject")} failure={read.error} onRetry={() => void read.refetch()} />
          ) : !read.data ? <Reading count={3} /> : playback ? <PlaybackDetail playback={playback} now={now} /> : (
            <div className={emptyNote()} data-part="playback/idle">
              <b>{t("screens.playback.idle")}</b>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
