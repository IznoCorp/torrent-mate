// « Lecture » — what plays now, and what was watched. Two tabs, dials of the page as Trackers' are.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { useUiState } from "../../lib/store-access";
import { SplitView } from "../../ui/split-view";
import { Tabs } from "../../ui/tabs";
import { body, emptyNote } from "../../ui/variants";
import { HistoryTab } from "./history-tab";
import { PlayingTab } from "./now-tab";
import { playbacksQuery } from "./queries";
import { TelevisionCards } from "./remote-cards";
import { useRemoteState, chooseDevice } from "./remote-session";
import { openRemote } from "./remote-start";
import { RemoteView } from "./remote-view";
import { televisionOf, useTelevisions } from "./use-remote";

/**
 * The « Lecture » page.
 *
 * @returns The page's body.
 */
export function PlaybackPage(): ReactElement {
  // WHOEVER MAY COMMAND AND NOT SEE gets the remote alone: no history, nobody named.
  return useRights().holds("playback.view") ? <Watching /> : <Televisions />;
}

/** The remote alone. */
function Televisions(): ReactElement {
  const { t } = useTranslation();
  const { devices } = useTelevisions();
  const deviceId = useRemoteState().deviceId;
  const chosen = televisionOf(devices, deviceId);
  return (
    <div className={body()} data-part="playback">
      {devices.length === 0 ? (
        <div className={emptyNote()} data-part="playback/empty"><b>{t("screens.playback.noDevice")}</b></div>
      ) : null}
      <SplitView
        chooseDefault={() => undefined}
        list={(beside) => (
          <TelevisionCards devices={devices} chosen={beside ? chosen?.device.id : undefined}
            onOpen={(id) => (beside ? chooseDevice(id) : openRemote(id))} />
        )}
        detail={(beside) => beside && chosen ? <RemoteView key={chosen.device.id} device={chosen} layout="pane" /> : null}
      />
    </div>
  );
}

/** What plays and what was watched. */
function Watching(): ReactElement {
  const { t } = useTranslation();
  const history = useUiState().playTab === "history";
  // THE ONE FIGURE OF WHAT PLAYS, the same read the list draws.
  const playing = useQuery(playbacksQuery).data?.playbacks.length;
  return (
    <>
      <Tabs tabs={[
        { id: "now", label: t("screens.playback.tabNow"), count: playing },
        { id: "history", label: t("screens.playback.tabHistory") },
      ]} selected={history ? "history" : "now"} attribute="data-playback-tab" />
      <div className={body()} data-part="playback">
        {history ? <HistoryTab /> : <PlayingTab />}
      </div>
    </>
  );
}
