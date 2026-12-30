// The media sheet's cross-seed block (§ 19: « un bloc par tracker, réservé au
// profil administrateur »; L18 DESIGN § 3.6, F25): for each origin torrent of
// the medium still in the client, its state on every other tracker, in the
// operator's six words.
//
// THE TRACKERS FEATURE'S, composed into the sheet by its route: it reads the
// same pairs the « Torrents » tab marks (R-L17-b), and two features never import
// each other (invariant 7). GATED BY `trackers.view`, the right that opens the
// page it summarises (L18 § 1.2): absent — never greyed, never asked — for an
// account without it.
import type { ReactElement } from "react";
import { trackerName } from "../../lib/tracker-name";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { mediaReadPath, type MediaKind } from "../../lib/held-identity";
import { read } from "../../lib/query-client";
import { refusalCode } from "../../lib/refusal";
import type { Schemas } from "../../lib/contract-schemas";
import { unreadOf } from "../../lib/unread";
import { Chip } from "../../ui/chip";
import { SurfaceUnread } from "../../ui/state-surfaces";
import { factDetail, factList, factName, factRow, factRowBody, optionKind, sectionHeading, sheetFacts } from "../../ui/variants";
import { CROSS_SEED_TONE, refusalSaid, stateWord, type CrossSeedPair } from "./cross-seed-state";
import { orderedPairs } from "./panel-cross-seed";
import { type Tracker } from "./queries";
import { MEDIA_CROSS_SEED_KEY, TRACKERS_KEY } from "../../lib/query-keys";

/**
 * One medium's cross-seed, read once per visit of its sheet (R-L17-k): no
 * interval, and only for an account that may see it.
 *
 * @param provider The provider the sheet is addressed by.
 * @param identifier The medium's identifier there.
 * @param enabled Whether the account holds the right to read it.
 * @param kind What the sheet's address says the medium is, when it says: a film and a show can share one number.
 * @returns The query.
 */
function useMediaCrossSeed(provider: string, identifier: string, enabled: boolean, kind?: MediaKind) {
  return useQuery({
    queryKey: [...MEDIA_CROSS_SEED_KEY, provider, identifier, ...(kind ? [kind] : [])],
    queryFn: async () => read<Schemas["MediaCrossSeed"]>(
      mediaReadPath({ provider, id: identifier, ...(kind ? { kind } : {}) }, "cross-seed")),
    enabled,
  });
}

/**
 * Whether the cross-seed engine is switched off, as the trackers' read says it.
 *
 * ONE FACT EVERY TRACKER'S SUMMARY CARRIES, the one the torrent's panel reads (`panel-cross-seed.tsx`).
 *
 * @param enabled Whether the account holds the right to read the trackers.
 * @returns True when the read has landed and says the engine is off; false while unknown.
 */
function useEngineOff(enabled: boolean): boolean {
  const { data } = useQuery({
    queryKey: TRACKERS_KEY,
    queryFn: async () => read<Tracker[]>(TRACKERS_KEY[0]),
    enabled,
  });
  return Array.isArray(data) && data.some((one) => one.crossSeed?.engineEnabled === false);
}

/**
 * One pair's row: the tracker, its state, and why when the state is a refusal or a wait.
 *
 * @param props.pair The pair.
 * @param props.origin The origin torrent's hash.
 * @returns The row.
 */
function MediaPairRow({ pair, origin }: { pair: CrossSeedPair; origin: string }): ReactElement {
  const { t } = useTranslation();
  const said = pair.state === "error" && pair.reason !== null ? refusalSaid({ ...pair, reason: pair.reason }) : null;
  return (
    <li className={factRow()} data-part="media/cross-seed-pair" data-origin={origin} data-tracker={pair.tracker}
      data-state={pair.state}>
      <div className={factRowBody()}>
        <span className={factName()}>{trackerName(pair.tracker)}</span>
        <span data-part="media/cross-seed-state">
          <Chip tone={CROSS_SEED_TONE[pair.state]} label={stateWord(pair.state)} />
        </span>
        {said === null ? null : (
          <span className={factDetail()} data-part="media/cross-seed-reason" data-reason={pair.reason}>
            <b>{said.family}</b> — {said.sentence}
          </span>
        )}
        {pair.state === "notSearched" && pair.waitReason !== null ? (
          <span className={factDetail()} data-part="media/cross-seed-wait">
            {t("screens.crossSeed.panel.wait", { reason: t(`screens.crossSeed.waits.${pair.waitReason}`) })}
          </span>
        ) : null}
      </div>
    </li>
  );
}

/**
 * The block, for the medium a sheet is addressed by — or nothing: for an
 * account without `trackers.view`, before the read lands, and for a medium no
 * torrent in the client carries. A CLIENT THAT DOES NOT ANSWER IS SAID
 * (NE-DOIT-PAS-5): nothing would read as a medium without a torrent; so is one the configuration switched off, and
 * a read that failed for any other reason.
 *
 * @param props.provider The provider the sheet is addressed by.
 * @param props.identifier The medium's identifier there.
 * @param props.kind What the sheet's address says the medium is, when it says.
 * @returns The block, or null.
 */
export function MediaCrossSeed(
  { provider, identifier, kind }: { provider: string; identifier: string; kind?: MediaKind },
): ReactElement | null {
  const { t } = useTranslation();
  const sees = useRights().holds("trackers.view");
  const pairs = useMediaCrossSeed(provider, identifier, sees, kind);
  const { data, error } = pairs;
  // ROWS ALREADY READ STAND: only a sheet with nothing to draw says the client is away. A refusal is an
  // OUTAGE; a client the configuration switched off is no refusal, the read says so itself (`clientOff`).
  const away = data === undefined && refusalCode(error) === "download.client_unavailable";
  const off = data?.clientOff === true;
  // ANY OTHER FAILURE IS SAID TOO, with the way to read it again: nothing drawn passed for a medium no torrent carries.
  const unread = away ? null : unreadOf(pairs);
  // THE ENGINE OFF IS SAID WHENEVER THE BLOCK HAS A TORRENT TO SPEAK OF, as the torrent's panel says it
  // over the same pairs: « pas encore cherché » is then not « not yet », and « aucun autre tracker n'est
  // éligible » alone left out that nothing is searched at all (journeys 2026-12-25).
  const engineOff = useEngineOff(sees) && (data?.torrents ?? []).length > 0;
  if (!sees || (!away && !off && unread === null && (data === undefined || data.torrents.length === 0))) return null;
  return (
    <section className={sheetFacts()} data-part="media/cross-seed" aria-label={t("screens.crossSeed.media.heading")}>
      <h2 className={sectionHeading()} data-part="heading">
        {t("screens.crossSeed.media.heading")}
      </h2>
      {away || off ? (
        <p className={factDetail()} data-part="media/cross-seed-client-unavailable" data-client={off ? "off" : "outage"}>
          {t(off ? "screens.torrents.clientOff" : "screens.torrents.clientUnavailable")}{" "}
          {t(off ? "screens.torrents.clientOffBody" : "screens.torrents.clientUnavailableBody")}
        </p>
      ) : null}
      {unread === null ? null : (
        <SurfaceUnread subject={t("screens.crossSeed.media.subject")} unread={unread} />
      )}
      {engineOff ? (
        <p className={factDetail()} data-part="media/cross-seed-engine-off">
          {t("screens.crossSeed.switch.engineOff")}
        </p>
      ) : null}
      {data?.torrents.map((origin) => (
        <div key={origin.infoHash} data-part="media/cross-seed-origin" data-origin={origin.infoHash}>
          <p className={optionKind()} data-part="media/cross-seed-origin-name">
            {origin.tracker === null
              ? t("screens.crossSeed.media.originAlone", { name: origin.name })
              : t("screens.crossSeed.media.origin", { name: origin.name, tracker: trackerName(origin.tracker) })}
          </p>
          {origin.pairs.length === 0 ? (
            <p className={factDetail()}>{t("screens.crossSeed.panel.none")}</p>
          ) : (
            <ol className={factList()}>
              {orderedPairs(origin.pairs).map((pair) => (
                <MediaPairRow key={pair.tracker} pair={pair} origin={origin.infoHash} />
              ))}
            </ol>
          )}
          {origin.titleExcluded ? (
            <p className={factDetail()} data-part="media/cross-seed-title-excluded">
              {t("screens.crossSeed.panel.titleExcluded")}
            </p>
          ) : null}
        </div>
      ))}
    </section>
  );
}
