// What a search says when one provider did not contribute to its lot ([947]).
//
// READ, NEVER DERIVED: the server names the provider whose television search failed while the lot was
// served from the other, and why — a refused key, which no wait repairs, apart from an outage. Silent,
// a lot of TMDB's shows alone read as the whole answer.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import type { Schemas } from "../../lib/contract-schemas";
import { refusalReason } from "./variants";

type Degraded = Schemas["SearchDegraded"];

/**
 * The notice of a degraded search: one line per provider the lot is missing.
 *
 * @param props.degraded The providers the server names, if any.
 * @returns The notice, or nothing for a whole lot.
 */
export function SearchDegraded({ degraded }: { degraded: readonly Degraded[] | undefined }): ReactElement | null {
  const { t } = useTranslation();
  if (degraded === undefined || degraded.length === 0) return null;
  return (
    <>
      {degraded.map((one) => (
        <p key={one.provider} className={refusalReason()} data-part="add/degraded" data-cause={one.cause} role="status">
          {t(`screens.add.degraded.${one.cause}`, { provider: t(`screens.system.dependency.${one.provider}`) })}
        </p>
      ))}
    </>
  );
}
