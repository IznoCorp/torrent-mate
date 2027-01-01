// One listed title as a marked poster: its mark, its word, and what a tap does on it.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { dateLabel } from "../../lib/clock";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { providerAddress } from "../../lib/held-identity";
import { screens } from "../../lib/shell-doors";
import { MarkedPoster, type PosterPick } from "../../ui/marked-poster";
import { askable, markOf, type FollowedKeys } from "./shape";
import type { ExploreTitle } from "./types";

/**
 * The tile.
 *
 * @param props.title The title.
 * @param props.followed This account's follows.
 * @param props.onAdd The one-tap ask, absent for an account that may not ask.
 * @param props.pick The selection's check, while one is being made.
 * @param props.role Whether the role is written under it.
 * @returns The tile.
 */
export function TitleTile({ title, followed, onAdd, pick, role }: {
  title: ExploreTitle;
  followed: FollowedKeys;
  onAdd?: (title: ExploreTitle) => void;
  pick?: PosterPick;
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
  const pickable = pick !== undefined && askable(mark);
  return (
    <MarkedPoster
      title={title.title}
      artwork={posterArtwork(icons, title.poster, title.title, title.kind)}
      href={href}
      onOpen={() => screens?.mediaSheet(title.title, { title: title.title, ids: title.ids, kind: title.kind, poster: title.poster })}
      mark={mark}
      badge={partial ? `${title.heldSeasons}/${title.totalSeasons}` : "…"}
      word={word}
      year={when}
      detail={role && title.roles.length > 0 ? title.roles.join(", ") : undefined}
      pick={pickable ? pick : undefined}
      add={onAdd && pick === undefined && askable(mark)
        ? { label: t("screens.explore.add", { title: title.title }), run: () => onAdd(title) } : undefined}
    />
  );
}
