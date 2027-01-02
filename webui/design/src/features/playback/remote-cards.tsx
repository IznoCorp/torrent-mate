// ONE CARD A TELEVISION, on « Lecture »: its name and what it plays. It names nobody.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { Chip } from "../../ui/chip";
import { sectionHeading } from "../../ui/variants";
import { NetworkNote } from "./remote-note";
import { PlayedPicture } from "./remote-picture";
import { televisionCard } from "./remote-variants";
import { subOf, titleOf } from "./words";

const say = "screens.playback.remote.";

type Device = Schemas["RemoteDevice"];

/** What a television's card says under its name. */
function stateOf(one: Device, t: ReturnType<typeof useTranslation>["t"]): string {
  if (one.state === "seen") return t(`${say}panel.silent`);
  return one.playing ? [titleOf(one.playing), subOf(one.playing)].filter(Boolean).join(" · ") : t(`${say}panel.ready`);
}

/**
 * The televisions, or that none was found; under them, where they are looked for.
 *
 * @param props.devices The televisions, ready ones first.
 * @param props.chosen The one shown beside the list, on a desktop.
 * @param props.onOpen What a card's tap does.
 * @returns The section.
 */
export function TelevisionCards({ devices, chosen, onOpen }: {
  devices: readonly Device[];
  chosen?: number;
  onOpen: (deviceId: number) => void;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-4" data-part="remote/cards">
      <h2 className={sectionHeading()}>{t(`${say}cards.title`)}</h2>
      {devices.map((one) => (
        <button type="button" key={one.device.id} className={televisionCard({ chosen: one.device.id === chosen })}
          aria-current={one.device.id === chosen || undefined} data-part="remote/card" data-state={one.state}
          onClick={() => onOpen(one.device.id)}>
          <PlayedPicture played={one.playing} size={one.playing?.kind === "movie" ? "poster" : "row"} />
          <span className="min-w-0">
            <span className="block text-5 font-semibold">{one.device.name}</span>
            <span className="block text-3 text-muted-foreground">{stateOf(one, t)}</span>
            {one.state === "ready" && one.playing && one.playingState ? (
              <span className="mt-2 block">
                <Chip tone={one.playingState === "paused" ? "warning" : "success"} label={t(`${say}cards.${one.playingState}`)} />
              </span>
            ) : null}
          </span>
        </button>
      ))}
      {devices.length === 0 ? (
        <p className="m-0 text-center text-4 text-muted-foreground" data-part="remote/none">{t(`${say}empty.none`)}</p>
      ) : null}
      <NetworkNote />
    </div>
  );
}
