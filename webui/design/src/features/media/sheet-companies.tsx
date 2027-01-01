// The studios, the networks and the saga of a sheet, each a link to its page. A network is never called a studio.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { keyValueRow } from "../../ui/variants";
import { SheetNameLink, type SheetTarget } from "./sheet-link";
import { linkNames, linkRow } from "./variants";
import type { MediaSheet } from "./types";

/**
 * One row of names that lead somewhere.
 *
 * @param props.label What they are.
 * @param props.named Each name with its target.
 * @param props.part The row's part.
 * @returns The row.
 */
function Row({ label, named, part }: { label: string; named: { name: string; target: SheetTarget }[]; part: string }): ReactElement {
  return (
    <div className={`${keyValueRow()} ${linkRow()}`} data-part={part}>
      <span>{label}</span>
      <span className={linkNames()}>
        {named.map(({ name, target }) => <SheetNameLink key={target.id} target={target}>{name}</SheetNameLink>)}
      </span>
    </div>
  );
}

/**
 * The saga's row, the asking accounts' alone: its page lists what the library lacks.
 *
 * @param props.saga The collection.
 * @returns The row, or nothing.
 */
function SagaRow({ saga }: { saga: NonNullable<MediaSheet["saga"]> }): ReactElement | null {
  const { t } = useTranslation();
  if (!useRights().holds("acquisition.request")) return null;
  return (
    <Row label={t("screens.media.saga")} part="key-value/saga"
      named={[{ name: saga.name, target: { to: "/saga/$sagaId", id: saga.id, name: saga.name } }]} />
  );
}

/**
 * The rows; nothing for a sheet that names none.
 *
 * @param props.sheet The sheet.
 * @returns Them.
 */
export function SheetCompanies({ sheet }: { sheet: Partial<Pick<MediaSheet, "studios" | "networks" | "saga">> }): ReactElement {
  const { t } = useTranslation();
  const named = (list: NonNullable<MediaSheet["studios"]>, of: "studio" | "network") =>
    list.map((one) => ({ name: one.name, target: { to: "/studio/$studioId", id: one.id, of } as const }));
  return (
    <>
      {sheet.studios?.length ? (
        <Row label={t("screens.media.studios", { count: sheet.studios.length })} named={named(sheet.studios, "studio")} part="key-value/studios" />
      ) : null}
      {sheet.networks?.length ? (
        <Row label={t("screens.media.networks", { count: sheet.networks.length })} named={named(sheet.networks, "network")} part="key-value/networks" />
      ) : null}
      {sheet.saga ? <SagaRow saga={sheet.saga} /> : null}
    </>
  );
}
