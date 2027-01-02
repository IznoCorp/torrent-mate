// WHERE THE PLAYERS ARE LOOKED FOR, under the remote (the operator, 2027-01-02): who uses it knows that it finds the
// players of the Plex server's own network, and commands none that is elsewhere.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

/** @returns The note, one small paragraph. */
export function NetworkNote(): ReactElement {
  const { t } = useTranslation();
  return (
    <p className="m-0 pt-3 text-center text-2 leading-[1.4] text-muted-foreground" data-part="remote/network">
      {t("screens.playback.remote.network")}
    </p>
  );
}
