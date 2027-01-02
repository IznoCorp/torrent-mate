// Each tracker for RWK: its switch, its daily batch, what it took today, what it holds, sent and still owes.
//
// UNKNOWN IS SAID, never 0; a tracker off is said off, never left as « nothing ».
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import i18next from "i18next";
import { sizeOf } from "../../lib/byte-size";
import { savedFile } from "../../lib/setting-files";
import { trackerName } from "../../lib/tracker-name";
import { Switch } from "../../ui/switch";
import { factDetail, factList, factName, factRow, factRowBody, factValue } from "../../ui/variants";
import type { Download, Setting } from "./queries";
import type { TorrentYield } from "./ratio-measures";
import type { RatioKeeper } from "./ratio-reads";
import { owesNothing } from "./ratio-unfinished";

/**
 * What some torrents amount to: how many and how large, what they sent, what still owes.
 *
 * @param own The torrents, at least one.
 * @param yields What each torrent gave back, or undefined while unread.
 * @returns The three sentences.
 */
export function holdingOf(own: readonly Download[], yields: readonly TorrentYield[] | undefined) {
  // SINCE EACH WAS TAKEN, never « these last days »: a torrent of an hour has none, and its figure is on its own card.
  const measured = own.flatMap((entry) => yields?.find((one) => one.infoHash === entry.infoHash) ?? []);
  const over = own.filter(owesNothing).length;
  return {
    held: i18next.t("screens.rwk.held", {
      count: own.length, size: sizeOf(own.reduce((sum, entry) => sum + entry.sizeBytes, 0)),
    }),
    sent: measured.length === 0 ? i18next.t("screens.rwk.sentUnknown") : i18next.t("screens.rwk.sent", {
      count: measured.length, size: sizeOf(measured.reduce((sum, one) => sum + one.uploadedBytes, 0)),
    }),
    owed: over === own.length ? i18next.t("screens.rwk.nothingOwed")
      : i18next.t("screens.rwk.owed", { count: own.length - over }),
  };
}

/** What the tracker list needs. */
type Props = {
  keeper: RatioKeeper;
  /** RWK's torrents, or null when the client does not answer: what is held is then unknown. */
  entries: readonly Download[] | null;
  yields: readonly TorrentYield[] | undefined;
  settings: readonly Setting[] | undefined;
  pilot: boolean;
  writer: boolean;
};

/** One row per tracker RWK knows, then one per other tracker its torrents sit on. */
export function RatioTrackers({ keeper, entries, yields, settings, pilot, writer }: Props): ReactElement {
  const { t } = useTranslation();
  const known: string[] = keeper.trackers.map((one) => one.name);
  const others = [...new Set((entries ?? []).map((entry) => entry.tracker))]
    .filter((name) => name === null || !known.includes(name))
    .sort((one, other) => (one === null ? 1 : other === null ? -1 : one.localeCompare(other)));
  const holding = (name: string | null) => {
    if (entries === null) return [t("screens.rwk.keptUnknown")];
    const own = entries.filter((entry) => entry.tracker === name);
    if (own.length === 0) return [t("screens.rwk.noneKept")];
    const words = holdingOf(own, yields);
    return [words.held, words.sent, words.owed];
  };
  return (
    <ol className={factList()} data-part="rwk/trackers">
      {keeper.trackers.map((tracker) => {
        const name = trackerName(tracker.name);
        const enabled = settings?.find((one) => one.key === `rwk.trackers.${tracker.name}.enabled`);
        const batch = settings?.find((one) => one.key === `rwk.trackers.${tracker.name}.batch`);
        const switchable = pilot && writer && enabled !== undefined && savedFile(enabled.file);
        const editable = writer && batch !== undefined && savedFile(batch.file);
        const Body = editable ? "button" : "span";
        const taken = tracker.takenToday === null ? t("screens.rwk.takenUnknown")
          : t("screens.rwk.takenToday", { count: tracker.takenToday });
        return (
          <li key={tracker.name} className={factRow({ withControl: true })} data-part="rwk/tracker"
            data-tracker={tracker.name} data-enabled={String(tracker.enabled)}>
            <Body className={factRowBody({ withTarget: editable })}
              {...(editable ? { "data-bound": `${batch.file}:${batch.key}` } : {})}>
              <span className={factName()}>{name}</span>
              <span className={factValue()}>
                {t(tracker.enabled ? "screens.rwk.trackerState.on" : "screens.rwk.trackerState.off")}
              </span>
              {tracker.enabled ? null : <span className={factDetail()}>{t("screens.rwk.trackerOffLine")}</span>}
              <span className={factDetail()}>
                {[t("screens.rwk.batch", { count: tracker.batch }), taken].join(" · ")}
              </span>
              <span className={factDetail()}>{holding(tracker.name).join(" · ")}</span>
            </Body>
            {!switchable ? null : (
              <Switch checked={tracker.enabled} label={t("screens.rwk.switchTracker", { tracker: name })}
                data-part="rwk/switch" data-rwk-tracker={tracker.name} />
            )}
          </li>
        );
      })}
      {others.map((name) => (
        <li key={name ?? ""} className={factRow()} data-part="rwk/tracker" data-tracker={name ?? ""}>
          <span className={factRowBody()}>
            <span className={factName()}>{name === null ? t("screens.rwk.noTracker") : trackerName(name)}</span>
            <span className={factDetail()}>{holding(name).join(" · ")}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}
