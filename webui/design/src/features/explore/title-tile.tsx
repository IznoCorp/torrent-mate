// One listed title as a marked poster: its mark and its word. A tap opens its sheet, a long press its panel: it is
// followed from either.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { dateLabel } from "../../lib/clock";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { providerAddress } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import { screens } from "../../lib/shell-doors";
import { MarkedPoster } from "../../ui/marked-poster";
import { markOf, type FollowedKeys } from "./shape";
import type { ExploreTitle } from "./types";

/**
 * The tile.
 *
 * @param props.title The title.
 * @param props.followed This account's follows.
 * @param props.role Whether the role is written under it.
 * @returns The tile.
 */
export function TitleTile({ title, followed, role }: {
  title: ExploreTitle;
  followed: FollowedKeys;
  role: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const mark = markOf(title, followed);
  const address = providerAddress(title.ids, title.kind);
  const href = address === null ? null : `/media/${address.provider}/${address.id}?kind=${title.kind}`;
  const partial = mark === "partial" && title.heldSeasons !== undefined && title.totalSeasons !== undefined;
  const word = mark === "held" ? t("screens.explore.word.held")
    : mark === "followed" ? t("screens.explore.word.followed")
      : partial ? t("screens.explore.word.seasons", { count: title.heldSeasons, total: title.totalSeasons })
        : mark === "partial" ? t("screens.explore.word.partial")
          : mark === "unknown" ? t("screens.explore.word.unknown")
            : title.refused ? t("screens.explore.word.refused")
              : title.followedByOthers ? t("screens.explore.word.others") : "";
  const when = title.upcoming ? dateLabel(title.releaseDate) ?? t("screens.explore.undated")
    : title.year === null ? "" : String(title.year);
  return (
    <MarkedPoster
      title={title.title}
      artwork={posterArtwork(icons, title.poster, title.title, title.kind)}
      href={href}
      panel={mediumAddress(title.title, title)}
      onOpen={() => screens?.mediaSheet(title.title, { title: title.title, ids: title.ids, kind: title.kind, poster: title.poster })}
      mark={mark}
      badge={partial ? `${title.heldSeasons}/${title.totalSeasons}` : "…"}
      word={word}
      year={when}
      detail={role && title.roles.length > 0 ? title.roles.join(", ") : undefined}
    />
  );
}
