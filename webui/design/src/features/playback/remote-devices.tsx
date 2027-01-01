// What the remote may command and what is on each, for who commands without seeing who watches: no name, no history.
// The controls are lot 2's; until then a device is read, never tapped.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Card, CardBody, CardContent, CardPoster, CardSubtitle, CardTitle, CardTop } from "../../ui/card";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { emptyNote } from "../../ui/variants";
import { useKeptOrder } from "./kept-order";
import { Artwork } from "./parts";
import { remoteDevicesQuery } from "./queries";
import { subOf, titleOf } from "./words";

/** The devices. */
export function RemoteDevices(): ReactElement {
  const { t } = useTranslation();
  const read = useQuery(remoteDevicesQuery);
  const devices = useKeptOrder(read.data?.devices ?? [], (one) => String(one.device.id));
  if (read.isError && !read.data) {
    return <SurfaceError subject={t("screens.playback.devicesSubject")} failure={read.error} onRetry={() => void read.refetch()} />;
  }
  if (!read.data) return <Reading count={2} />;
  if (devices.length === 0) {
    return (
      <div className={emptyNote()} data-part="playback/empty">
        <b>{t("screens.playback.noDevice")}</b>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4" data-part="playback/devices">
      {devices.map(({ device, playing }) => (
        <Card key={device.id} data-device={device.id}>
          {playing ? <CardPoster><Artwork played={playing} /></CardPoster> : <span />}
          <CardContent>
            <CardTop>
              <CardBody>
                <CardTitle>{device.name}</CardTitle>
                <CardSubtitle>{playing ? `${titleOf(playing)} · ${subOf(playing)}` : t("screens.playback.deviceIdle")}</CardSubtitle>
              </CardBody>
            </CardTop>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
