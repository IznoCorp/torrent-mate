// A medium's picture on the remote: the episode's still where the server gives one, else the poster, else its number.
import { useState, type ReactElement } from "react";
import type { Schemas } from "../../lib/contract-schemas";
import { still } from "./remote-variants";
import type { VariantProps } from "class-variance-authority";

type Size = NonNullable<VariantProps<typeof still>["size"]>;

/**
 * One picture.
 *
 * @param props.sources The addresses to try, in order: each that fails gives its place to the next.
 * @param props.fallback What stands where none answers.
 * @param props.size Its place.
 * @returns It.
 */
export function Picture({ sources, fallback = "", size }: {
  sources: readonly (string | null | undefined)[];
  fallback?: string;
  size: Size;
}): ReactElement {
  const [failed, setFailed] = useState(0);
  const held = sources.filter((one): one is string => Boolean(one));
  const source = held[failed];
  return (
    <span className={still({ size })} data-part="remote/picture">
      {source
        ? <img src={source} alt="" onError={() => setFailed(failed + 1)} />
        : <span className="grid h-full w-full place-items-center text-2 text-muted-foreground">{fallback}</span>}
    </span>
  );
}

/** The picture of what is watched: an episode's still, else the poster. */
export function PlayedPicture({ played, size, fallback }: {
  played: Schemas["MediumPlayed"] | undefined;
  size: Size;
  fallback?: string;
}): ReactElement {
  const film = played?.kind === "movie";
  return <Picture size={size} fallback={fallback} sources={film ? [played?.poster] : [played?.still, played?.poster]} />;
}
