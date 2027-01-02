// A BAR ONE SLIDES TO MOVE IN A MEDIUM. A finger slides it from where it is, so a stray touch never jumps; a mouse
// points; pulled far up, it cancels; the keys step. The place is asked once, on release.
//
// IT KNOWS NO DOMAIN: the words of a place, the ticks and what a release does are the caller's.
import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactElement } from "react";
import { dragged, keyStep, type Hold } from "./seek-gesture";
import { seekBar, seekBubble, seekFill, seekKnob, seekTimes, seekTrack } from "./variants/seek";

/**
 * The bar.
 *
 * @param props.position Where it stands, milliseconds.
 * @param props.length The medium's length, milliseconds.
 * @param props.label Its accessible name.
 * @param props.valueText A place in words, for assistive technology.
 * @param props.clock A place as a player writes it.
 * @param props.ticks Places marked on the track, milliseconds.
 * @param props.note What stands under the place in the bubble.
 * @param props.cancelWords The bubble's two lines when a release would cancel.
 * @param props.onSeek Asked once, on release, with the place in milliseconds.
 * @param props.disabled Drawn, never moved.
 * @returns The bar.
 */
export function SeekBar({ position, length, label, valueText, clock, ticks = [], note, cancelWords, onSeek, disabled = false }: {
  position: number;
  length: number;
  label: string;
  valueText: (place: number, length: number) => string;
  clock: (place: number) => string;
  ticks?: readonly number[];
  note?: (place: number, from: number) => string;
  cancelWords: readonly [string, string];
  onSeek: (place: number) => void;
  disabled?: boolean;
}): ReactElement {
  const [drag, setDrag] = useState<{ target: number; from: number; cancel: boolean } | null>(null);
  const hold = useRef<Hold | null>(null);
  const shown = drag?.target ?? position;
  const percent = length > 0 ? Math.min(100, (100 * shown) / length) : 0;

  const follow = (x: number, y: number) => {
    const held = hold.current;
    if (!held) return;
    const moved = dragged(held, x, y);
    if (!moved.moved || moved.target === null) return;
    held.moved = true;
    setDrag({ target: moved.target * 1000, from: held.from * 1000, cancel: moved.cancel });
  };
  const press = (event: PointerEvent<HTMLDivElement>) => {
    if (disabled) return;
    const box = event.currentTarget.getBoundingClientRect();
    hold.current = {
      mouse: event.pointerType === "mouse", x: event.clientX, y: event.clientY, from: position / 1000,
      length: length / 1000, left: box.left, width: box.width, moved: false,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    if (hold.current.mouse) follow(event.clientX, event.clientY);
  };
  const release = (cancelled: boolean) => {
    const asked = drag;
    const held = hold.current;
    hold.current = null;
    setDrag(null);
    if (!held?.moved || !asked || asked.cancel || cancelled) return;
    onSeek(asked.target);
  };
  const key = (event: KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;
    const next = keyStep(event.key, position / 1000, length / 1000);
    if (next === null) return;
    event.preventDefault();
    event.stopPropagation();
    onSeek(next * 1000);
  };

  return (
    <div
      className={seekBar({ disabled })} data-part="remote/seek" role="slider" tabIndex={disabled ? -1 : 0}
      aria-label={label} aria-valuemin={0} aria-valuemax={Math.round(length / 1000)} aria-valuenow={Math.round(shown / 1000)}
      aria-valuetext={valueText(shown, length)} aria-disabled={disabled}
      onPointerDown={press} onPointerMove={(event) => follow(event.clientX, event.clientY)}
      onPointerUp={() => release(false)} onPointerCancel={() => release(true)} onKeyDown={key}
    >
      <span className={seekTrack({ dragging: drag !== null })}>
        <span className={seekFill({ cancel: drag?.cancel === true })} style={{ width: `${percent}%` }} />
        {ticks.map((at) => (
          <i key={at} className="absolute top-0 bottom-0 w-[2px] bg-popover" style={{ left: `${(100 * at) / length}%` }} />
        ))}
      </span>
      <span className={seekKnob({ dragging: drag !== null, cancel: drag?.cancel === true })} style={{ left: `${percent}%` }} />
      {drag ? (
        <span className={seekBubble()} data-part="remote/seek-bubble" style={{ left: `clamp(64px, ${percent}%, calc(100% - 64px))` }}>
          {drag.cancel
            ? <><b>{cancelWords[0]}</b><small>{cancelWords[1]}</small></>
            : <><b>{clock(drag.target)}</b><small>{note?.(drag.target, drag.from)}</small></>}
        </span>
      ) : null}
      <span className={seekTimes()} data-part="remote/seek-at">{clock(shown)}</span>
      <span className={seekTimes({ end: true })} data-part="remote/seek-left">−{clock(Math.max(0, length - shown))}</span>
    </div>
  );
}
