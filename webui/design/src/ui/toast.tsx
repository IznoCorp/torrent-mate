// THE MESSAGE — the interface's one general-purpose « something happened »
// channel, and §8's own surface: « un "rien ne se passe" sans raison visible
// est un mensonge par omission ».
//
// IT IS RENDERED ALWAYS, and that is the mechanism rather than a convenience.
// `role="status"` with `aria-live="polite"` announces what appears INSIDE a
// region that was already in the document; a live region inserted together
// with its content announces nothing at all. The engine's markup was in
// `index.html` from the first parse for exactly that reason, and only
// `#toastmsg` was ever written. Shown is a class here, never an absence — the
// same shape `ui/sheet.tsx` takes for the same reason on a different property.
//
// THE UNDO IS A REAL BUTTON. It was an `innerHTML` string with an inline
// style, injected beside the escaped message — the one write of
// `SURVEY.md` § 1.1's nineteen that a formatter could have made invisible to
// the inventory command. It is a child now, and its `id` stays `#toastundo`
// because rules select it.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "./icon";
import { icons } from "../app/icons";
import { messageClose, messageHost, messageUndo } from "./variants";

export type Message = {
  /** What happened, in the reader's own words. */
  message: string;
  /** What undoes it, where the act was a gesture and a gesture can be wrong. */
  undo?: () => void;
  /**
   * True for a message about the screen it was said on (a list sorted): it leaves when a layer
   * opens over that screen, where any other message follows the layer to the top edge, and when the
   * reader goes to another tab, lens or page.
   */
  passing?: boolean;
  /**
   * True for a message saying an act was taken and is in progress: it stays until the act's outcome
   * replaces it, or it is closed, where any other message leaves after its few seconds.
   */
  standing?: boolean;
};

/** The messages already undone: each act is undone once. */
const undone = new WeakSet<Message>();

/**
 * Undoes what a message says, the first time only.
 *
 * THE MESSAGE LEAVES OVER ITS OWN FADE, its button with it: the second tap of a double tap still meets it, and
 * undid the act again. Découvrir then answered « rien n'a été changé » over an undo that had worked.
 *
 * @param message The message whose undo was pressed.
 */
export function undoOnce(message: Message): void {
  if (undone.has(message)) return;
  undone.add(message);
  message.undo?.();
}

/** Which edge of the screen the message is placed along — its host decides. */
export type Edge = "top" | "bottom";

export function Toast({
  message,
  shown,
  edge,
  onClose,
}: {
  // The last message stays rendered while the host is hidden: the message
  // fades out over its own transition, and emptying it on close would blank
  // the text mid-exit — the same reason the sheet keeps its descriptor.
  message: Message | null;
  shown: boolean;
  // The place moves the box and nothing else: the element, its role and its
  // live region stay where they are in the document, so what is announced is
  // unchanged wherever the message is drawn.
  edge: Edge;
  onClose: () => void;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <div
      id="toast"
      role="status"
      aria-live="polite"
      data-shown={shown || undefined}
      className={messageHost({ shown, edge })}
    >
      <span id="toastmsg">
        {message?.message ?? ""}
        {message?.undo ? (
          <>
            {" "}
            <button
              id="toastundo"
              className={messageUndo()}
              onClick={(event) => {
                event.stopPropagation();
                onClose();
                undoOnce(message);
              }}
            >
              {t("message.undo")}
            </button>
          </>
        ) : null}
      </span>
      <button
        id="toastx"
        className={messageClose()}
        aria-label={t("message.close")}
        onClick={onClose}
      >
        <Icon paths={icons.x} className="w-[14px] h-[14px]" />
      </button>
    </div>
  );
}
