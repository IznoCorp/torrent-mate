// A NAME ON THE SHEET THAT LEADS TO ITS PAGE: a real link — middle click, keyboard, focus — 44 px under the finger.
import type { ReactElement, ReactNode } from "react";

import { useEngineDrawing } from "../../lib/engine-drawing";
import { go } from "../../lib/navigate";
import { Icon } from "../../ui/icon";
import { plainClick } from "../../ui/marked-poster";

/** Where a name leads. */
export type SheetTarget =
  | { to: "/person/$personId"; id: number }
  | { to: "/studio/$studioId"; id: number; of: "studio" | "network" }
  | { to: "/saga/$sagaId"; id: number; name: string };

/**
 * The address of a target, as the route reads it.
 *
 * @param target Where it leads.
 * @returns The path, with its query.
 */
export function hrefOf(target: SheetTarget): string {
  if (target.to === "/person/$personId") return `/person/${target.id}`;
  if (target.to === "/studio/$studioId") return `/studio/${target.id}${target.of === "network" ? "?of=network" : ""}`;
  return `/saga/${target.id}?name=${encodeURIComponent(target.name)}`;
}

/**
 * Opens a target inside the application.
 *
 * @param target Where it leads.
 */
function open(target: SheetTarget): void {
  const id = String(target.id);
  if (target.to === "/person/$personId") return go({ to: target.to, params: { personId: id } });
  if (target.to === "/studio/$studioId") {
    return go({ to: target.to, params: { studioId: id }, search: target.of === "network" ? { of: "network" } : {} });
  }
  go({ to: target.to, params: { sagaId: id }, search: { name: target.name } });
}

/**
 * The link.
 *
 * @param props.target Where it leads.
 * @param props.children What is written.
 * @param props.className Its shape.
 * @returns It.
 */
export function SheetNameLink({ target, children, className }: {
  target: SheetTarget;
  children: ReactNode;
  className?: string;
}): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <a href={hrefOf(target)} data-part="sheet-link"
      className={className ?? "inline-flex min-h-[44px] items-center justify-end gap-2 font-semibold text-primary-text"}
      onClick={(event) => {
        if (!plainClick(event)) return;
        event.preventDefault();
        open(target);
      }}>
      {children}
      {className === undefined ? <Icon paths={icons.right} className="h-[14px] w-[14px] shrink-0" /> : null}
    </a>
  );
}
