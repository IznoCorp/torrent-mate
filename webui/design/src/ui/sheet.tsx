// design/src/ui/sheet.tsx
// The bottom-sheet LAYER — the scrim behind it, the panel body, the handle one
// drags down to dismiss. It replaces the envelope's `#scrim`/`#sheet` cluster
// at IDENTICAL ids, tags and class chains (`div#scrim.scrim`,
// `div#sheet.sheet > div#sheetgrab.sheetgrab + div#sheetin.sheetin`), so the
// stylesheet applies unchanged and every probe that reads them by selector
// measures the React layer without knowing anything changed. Only the owner
// moved.
//
// It paints ABOVE a screen: the
// sheet is z-47 and a screen is z-45, and the React mount node (`#shell`)
// creates no stacking context of its own, so the two z-indexes are compared
// in the SAME context even though the elements now live in different subtrees.
//
// The layer is mounted with the shell and rendered ALWAYS: closed is a class,
// not an absence — the CSS transition that carries the sheet in and out needs
// both states on the same element, and the legacy `#sheetin` likewise kept its
// content after closing.
//
// BESIDE A LIST IT IS NO LAYER (choice 2B of 2027-01-01): the same node and the same content, `data-docked` in place of
// `data-open`, so nothing that asks whether a layer is open counts it. A panel opened meanwhile takes its place as the
// layer it always was, and the row's detail is back once it closes.
import { useLayoutEffect, useRef, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { closeLayers } from "../app/layers";
import { useUiState } from "../lib/store-access";
import { feedback } from "../lib/feedback";
import { panelOpening } from "../lib/panel-opening";
import { isDesktop } from "../app/rail";
import type { DockedPanel } from "../lib/docked-list";
import { PanelContent } from "../ui/panel";
import type { PanelDescriptor } from "../ui/panel/contract";
import { bottomSheet, dialogScrim, drawerScrim, sheetDragBand, sheetGrab, sheetBeside, sheetNothing, sheetScrim, sheetViewport } from "./variants";

// How far the sheet must travel before the lift closes it — the legacy
// `SEUIL_FERMETURE`, unchanged.
const CLOSE_THRESHOLD = 70;

// THE AXIS THE SHEET LEAVES BY: down on a phone, to the right on a desktop, where it is a side
// sheet (DECIDED 3) — the drag follows the edge the sheet is anchored to. `dy` is the travel along it.
type Drag = { y: number; dy: number; axis: "x" | "y" };

/**
 * The content of the panel opened.
 *
 * KEYED BY THE OPENING: a field typed in one panel is never the next one's, whatever its kind; one drawn again is the
 * same field, with what is being typed in it.
 *
 * @param descriptor The panel's facts.
 * @returns Its content.
 */
export function openedContent(descriptor: PanelDescriptor): ReactElement {
  return <PanelContent key={panelOpening()} descriptor={descriptor} />;
}

export function Sheet({
  close,
}: {
  // The layer's own closer, handed down rather than reached for on
  // `window.__panel`: the shell owns the verb, this component only decides
  // WHEN a gesture amounts to a dismissal.
  close: (pop?: boolean) => void;
}) {
  const state = useUiState();
  const { t } = useTranslation();
  const open = state.panelOpen === true;
  const beside = (state.dockedPanel ?? null) as DockedPanel | null;
  const docked = !open && beside !== null;
  // THE SCRIM IS SHARED GROUND, and since L15 its React owner derives it from
  // every scrim-backed layer it can see rather than from the sheet alone. The
  // drawer and the dialog are components now and neither raises an attribute
  // of its own, so this is the ONE owner Part 6 asks for: the scrim is up while
  // any scrim-backed layer is, and nobody else writes it.
  const scrimOpen =
    open || state.drawerOpen === true || state.dialogOpen === true;
  // The last descriptor stays rendered while closed. The legacy layer kept
  // `#sheetin`'s markup after `closeSheet`, and the sheet slides out over
  // several frames — emptying it on close would blank the panel mid-exit.
  const descriptor = docked
    ? beside.descriptor
    : ((state.panelDescriptor ?? null) as PanelDescriptor | null);
  // HOW IT LAST STOOD says how it leaves: a layer slides away, a part of the page goes with its page.
  const stoodDocked = useRef(false);
  useLayoutEffect(() => {
    if (open || docked) stoodDocked.current = docked;
  }, [open, docked]);
  const at = open ? "open" : docked ? "docked" : stoodDocked.current ? "gone" : "closed";

  const sheetRef = useRef<HTMLDivElement | null>(null);
  const innerRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<Drag | null>(null);

  // E-003's whole arbitration, in one condition: AT THE TOP of the content a
  // downward drag is a dismissal; anywhere else it is a scroll. A sheet that
  // opens is always at the top, so the first gesture is always a dismissal and
  // the content keeps its scrolling.
  //
  // It is React state and not a ref because the band's `touch-action` and
  // `pointer-events` are what it decides, and those are CLASSES — the browser
  // has to be told before the gesture starts, not during it. `dragging` is the
  // opposite case and stays a direct DOM write for the reason written below.
  const [atTop, setAtTop] = useState(true);

  // A panel opens at its TOP. The legacy layer got that for free — replacing
  // `#sheetin`'s innerHTML reset its scroll — and the persistent node does
  // not: a long panel left scrolled down would hand its offset to the next
  // one, which then opens in its own middle. Before the paint, not after, so
  // the offset is never briefly visible.
  //
  // AND A PANEL DRAWN AGAIN IS NOT A PANEL OPENED. A verb pressed inside a
  // panel redraws it from the cache, which hands this layer a NEW descriptor
  // for the SAME panel — and keyed on the descriptor object, the reset threw
  // the reader back to the top with the pressed act out from under the finger
  // (698 px → 0, the act from y 764 to y 1462). So it is keyed on what makes a
  // different panel: the layer opening, or another panel taking this one's
  // place — its address, or its title for a panel that has none. The offset
  // is KEPT, never restored: nothing is measured and written back.
  const panelIdentity = descriptor
    ? (descriptor.address ?? descriptor.title)
    : null;
  const waiting = docked && beside.state === "waiting";
  useLayoutEffect(() => {
    if (!open && !docked) return;
    if (innerRef.current) innerRef.current.scrollTop = 0;
    // AND THE FLAG WITH IT. The offset is reset here, so a panel opened after
    // a scrolled one would otherwise start with `atTop` false and its first
    // gesture would scroll instead of dismissing — the sheet would open unable
    // to be closed by the gesture that just closed the previous one.
    setAtTop(true);
  }, [open, docked, panelIdentity]);

  // The drag writes the DOM directly, through the ref, exactly as the legacy
  // handler did — and deliberately NOT through the store. `dragging` has to
  // land in the same task as the `pointerdown` that starts the gesture (it is
  // what kills the CSS transition; one frame late and the first move animates
  // instead of tracking the finger), and the transform is rewritten on every
  // move — a re-render per frame of the whole panel to move one element.
  function endDrag(cancelled: boolean) {
    const current = dragRef.current;
    if (!current) return;
    dragRef.current = null;
    const node = sheetRef.current;
    if (node) {
      node.classList.remove("dragging");
      node.style.transform = "";
    }
    // The CSS transition carries the settle both ways: closing from here, or
    // springing back to `transform: none` when the lift was too short.
    if (!cancelled && current.dy > CLOSE_THRESHOLD) {
      // Through the seam, like every other gesture — one call site (D9).
      feedback("commit", node);
      close();
    }
  }

  return (
    <>
      <div
        id="scrim"
        data-part="scrim"
        aria-hidden="true"
        data-open={scrimOpen || undefined}
        className={(state.dialogOpen === true ? dialogScrim : state.drawerOpen === true ? drawerScrim : sheetScrim)(
          { open: scrimOpen },
        )}
        // The scrim is shared ground: the drawer and the dialog raise it
        // themselves and a tap on it closes whichever of the three is up. The
        // ladder owns that decision (`app/layers.ts`) — reproduced here by
        // calling its verb, rather than by closing the sheet alone and
        // leaving the other two open.
        onClick={() => closeLayers()}
      />
      {/* A MODAL DIALOG, and only while it is open. The layer is rendered
          always — closed is a class, not an absence — so a permanent
          `role="dialog"` would leave a nameless dialog in the tree at all
          times, which an assistive technology announces and a reader cannot
          reach. The role appears with the descriptor that names it. */}
      <div
        ref={sheetRef}
        id="sheet"
        data-part="sheet"
        data-open={open || undefined}
        data-docked={docked || undefined}
        role={open ? "dialog" : docked ? "region" : undefined}
        aria-modal={open ? true : undefined}
        aria-label={open || docked ? descriptor?.title ?? t("navigation.detailNone") : undefined}
        aria-busy={waiting || undefined}
        className={docked ? `${bottomSheet({ at })} ${sheetBeside()}` : bottomSheet({ at })}
      >
        {/* The handle CAPTURES the pointer and claims its axis (`touch-action`
            comes from the stylesheet). Without the capture a real finger
            delivered `pointerdown`, two `pointermove`s and then
            `pointercancel`: the compositor took the vertical drag, the pointer
            stream died, `pointerup` never came, and the sheet — whose closing
            hangs off that lift — simply stayed open. Capture also keeps the
            events coming once the finger leaves a 22px strip, which happens
            within the first centimetre of a gesture that has to travel 70px. */}
        {docked ? null : <div
          id="sheetgrab"
          className={sheetGrab()}
          onPointerDown={(event) => {
            const axis = isDesktop() ? "x" : "y";
            dragRef.current = { y: axis === "x" ? event.clientX : event.clientY, dy: 0, axis };
            sheetRef.current?.classList.add("dragging");
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            const current = dragRef.current;
            if (!current) return;
            const position = current.axis === "x" ? event.clientX : event.clientY;
            current.dy = Math.max(0, position - current.y);
            const node = sheetRef.current;
            if (node)
              node.style.transform =
                current.axis === "x" ? `translateX(${current.dy}px)` : `translateY(${current.dy}px)`;
          }}
          onPointerUp={() => endDrag(false)}
          // A cancel is not a lift: it must put the sheet back where it was
          // rather than close it on a gesture the browser took away.
          onPointerCancel={() => endDrag(true)}
        />}
        {/* THE DRAG BAND, four times the handle (E-003). It overlays the top of
            the content rather than pushing it: `#sheetin` is capped at 78% of
            the frame and 88px in flow would cost the poster and the title
            their scrolling. What that costs was measured across all five sheet
            states — nothing interactive sits in the top 88px, so no tap is
            swallowed. It stops at the sheet's edge; the 12px of scrim above it
            keep their tap-to-close, arbitrated by the operator on 2026-08-29. */}
        {docked ? null : <div
          data-part="sheet/drag-band"
          data-at-top={atTop || undefined}
          className={sheetDragBand({ atTop })}
          aria-hidden="true"
          onPointerDown={(event) => {
            // The primary button only: a right-drag is a context menu on its
            // way, and dismissing on it takes the sheet out from under it.
            if (event.button !== 0) return;
            dragRef.current = { y: event.clientY, dy: 0, axis: "y" };
            sheetRef.current?.classList.add("dragging");
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            const current = dragRef.current;
            if (!current) return;
            const travelled = event.clientY - current.y;
            // A FINGER THAT GOES UP IS SCROLLING, AND THE BAND MUST GIVE IT
            // BACK. `touch-action: none` takes BOTH axes from the compositor,
            // so while the band is armed — which is every sheet the moment it
            // opens — an upward swipe begun in the top 88px scrolled nothing,
            // dismissed nothing, and did nothing at all. Measured: 0 against
            // 399 for the same gesture twelve pixels lower.
            //
            // The arbitration the operator settled is POSITIONAL — at the top
            // of the content a DOWNWARD drag is a dismissal — and what shipped
            // was bidirectional. This is that condition finished, not a gesture
            // engine: the upward half is handed straight back to the content as
            // scroll, and the drag ends. The full press/drag/scroll arbitration
            // is still L12's.
            if (travelled < 0 && current.dy === 0) {
              const inner = innerRef.current;
              if (inner) inner.scrollTop -= travelled;
              endDrag(true);
              return;
            }
            current.dy = Math.max(0, travelled);
            const node = sheetRef.current;
            if (node) node.style.transform = `translateY(${current.dy}px)`;
          }}
          onPointerUp={() => endDrag(false)}
          onPointerCancel={() => endDrag(true)}
        />}
        <div
          ref={innerRef}
          id="sheetin"
          className={sheetViewport({ docked })}
          inert={waiting || undefined}
          data-part="sheet/viewport"
          // The band is armed and disarmed from here rather than from a
          // measurement taken when the gesture starts: `touch-action` has to be
          // in force BEFORE the finger lands, because the compositor reads it
          // at that instant and not afterwards.
          onScroll={(event) => setAtTop(event.currentTarget.scrollTop === 0)}
        >
          {descriptor === null ? (docked && !waiting
            ? <p className={sheetNothing()} data-part="sheet/nothing">
                {t(beside.state === "failed" ? "navigation.detailFailed" : "navigation.detailNone")}
              </p>
            : null)
            : docked ? <PanelContent key={`docked:${panelIdentity}`} descriptor={descriptor} beside /> : openedContent(descriptor)}
        </div>
      </div>
    </>
  );
}
