// « Lecture » — what plays now, and what was watched. Two tabs, dials of the page as Trackers' are.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useUiState } from "../../lib/store-access";
import { Tabs } from "../../ui/tabs";
import { body } from "../../ui/variants";
import { HistoryTab } from "./history-tab";
import { PlayingTab } from "./now-tab";
import { playbacksQuery } from "./queries";

/**
 * The « Lecture » page.
 *
 * @returns The page's body.
 */
export function PlaybackPage(): ReactElement {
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
      <div className={body({ bounded: true })} data-part="playback">
        {history ? <HistoryTab /> : <PlayingTab />}
      </div>
    </>
  );
}
