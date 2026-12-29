// The not-found block of the resolution screen: Plex shows no item for the filed folder.
//
// NOTHING WAS MATCHED, so there is nothing to confirm and nothing to pick: the card drawn is the
// title HELD, the one Plex was searched for, with the identity it was held under, and the three acts
// are « Corriger » (look the item up again and match it to what is held — refused while Plex still
// shows none), « Revérifier » (run the Plex check again, `requeueJourney`) and « Abandonner » (end
// the journey, the medium staying filed: the way out when Plex never shows it, `abandonJourney`).
//
// NO HANDLER, like the screen that draws it: `data-plex-correct`, `data-journey-requeue` and
// `data-plex-abandon` are the verbs the card's foot carries, answered by the same registry (R43, one
// card, one behaviour).
import { JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import type { QueueCard } from "../../lib/engine-queue";
import type { Schemas } from "../../lib/contract-schemas";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { actionButton, sheetActions } from "../../ui/variants";
import { actOffered } from "./act-rights";
import { plexNoSection } from "./card-markup";
import { ReleaseCard } from "./resolution-cards";

/**
 * The title searched, and the three acts on it.
 *
 * @param folder The folder the screen is about, which every act names.
 * @param held The title held and searched.
 * @param card The folder's card, whose identity and requesters the block reads.
 * @returns The card of the title searched, and the acts the account is offered.
 */
export function PlexNotFoundBlock({ folder, held, card }: {
  folder: string;
  held: Schemas["PlexMatch"];
  card: QueueCard | undefined;
}) {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const rights = useRights();
  // THE SERVER NAMES NO IDS FOR A MATCH IT DID NOT FIND: the identity held is the card's own.
  const [identity] = Object.entries(card?.ids ?? {});
  const named = identity === undefined ? "" : ` · ${identity[0].toUpperCase()} ${identity[1]}`;
  const acts = [
    // NO SECTION, NO ITEM TO CORRECT: the act could only be refused.
    ...(plexNoSection(held) ? [] : [{ verb: "plex-correct", icon: icons.search, tone: "primary" as const,
      label: t("screens.acquisition.plexCorrectFoot") }]),
    { verb: "journey-requeue", icon: icons.refresh, tone: "plain" as const,
      label: t("screens.acquisition.plexRecheckFoot") },
    { verb: "plex-abandon", icon: icons.trash, tone: "danger" as const,
      label: t("screens.acquisition.abandonFoot") },
    // EACH ACT CARRIES THE CARD'S OWN JOURNEY (served-state P1) and is not offered where the card serves none.
  ].filter((act) => idOffered(card?.journeyId) && actOffered(act.verb, card ?? {}, rights));
  return (
    <>
      <ReleaseCard
        title={held.title}
        year={null}
        meta={`${t("screens.resolution.plexSearched")}${named}`}
        confidence={null}
        opts={{
          genre: "searched",
          noPick: true,
          poster: card?.poster ?? null,
          // NO LINK WHERE NOTHING SAYS THE KIND: its number may be another title's.
          identity: identity === undefined || card?.kind == null ? undefined
            : { provider: identity[0], id: identity[1] as number | string, kind: card.kind },
        }}
      />
      {acts.length === 0 ? null : (
        <div className={sheetActions({ flush: true })} data-part="sheet/actions">
          {acts.map((act) => (
            <button
              key={act.verb}
              type="button"
              className={actionButton({ kind: "panelAction", tone: act.tone })}
              data-part="sheet/action"
              {...{ [`data-${act.verb}`]: folder, [`data-${JOURNEY_ID}`]: carriedId(card?.journeyId) }}
            >
              <Icon paths={act.icon} />
              {act.label}
            </button>
          ))}
        </div>
      )}
    </>
  );
}
