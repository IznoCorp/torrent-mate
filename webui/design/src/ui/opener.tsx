// WHAT OPENS A PLACE OF THE APPLICATION: a link where the place has an address, a button where it has none.
import type { ComponentProps, ReactElement } from "react";

/**
 * The opener.
 *
 * @param props.href The place's address, when it has one: a middle click or a modified one then opens it in a tab.
 * @returns A link, or a button.
 */
export function Opener({ href, ...rest }: Omit<ComponentProps<"a">, "ref"> & {
  [attribute: `data-${string}`]: string | undefined;
}): ReactElement {
  return href === undefined
    ? <button type="button" {...(rest as ComponentProps<"button">)} />
    : <a href={href} {...rest} />;
}
