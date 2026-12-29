// What a held medium's sheet says when its metadata provider gave nothing: the library's facts stand below, whole.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { SurfaceError } from "../../ui/state-surfaces";
import type { MediaSheetFields } from "./sheet-fields";

/** The status a provider's refusal is answered with where no medium is held: what words a failure read by its code. */
const UNAVAILABLE = 503;

/**
 * The provider's refusal, over the facts the library holds.
 *
 * AN ID THE PROVIDER NO LONGER KNOWS is a notice with no retry: the refusal's own words speak of a medium the library
 * does not hold either, and asking again changes nothing.
 *
 * @param props.refusal Why the provider gave nothing.
 * @param props.onRetry Reads the sheet again.
 * @returns The surface.
 */
export function ProviderSilent({ refusal, onRetry }: {
  /** Why the provider gave nothing. */
  refusal: NonNullable<MediaSheetFields["providerRefusal"]>;
  /** Reads the sheet again. */
  onRetry: () => void;
}): ReactElement {
  const { t } = useTranslation();
  if (refusal === "media.not_found")
    return <SurfaceError tone="warning" part="media/provider-unknown">{t("screens.media.providerUnknown")}</SurfaceError>;
  return (
    <SurfaceError
      subject={t("screens.media.providerSubject")}
      failure={{ status: UNAVAILABLE, code: refusal }}
      onRetry={onRetry}
    />
  );
}
