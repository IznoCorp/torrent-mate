// THE FLOATING ACTION BUTTON — one decision point, reading two facts.
//
// A PAGE says whether it has a primary action at all (`actionButton` in the
// navigation table). A MESSAGE on screen says whether that action may be shown
// right now. Written in two places, the second writer erases the first — the
// page's own answer — and the button comes back on a page that never had one.
// That is the engine's own comment on `refreshActionButton`, and it is why this
// component computes the visibility once, from both facts, rather than being
// told to show or hide.
//
// WHY A MESSAGE HIDES IT, and it is a measurement rather than a preference. The
// message and the button are anchored to the same bottom-right corner by
// construction, and the message paints over it: the close target measures 24 by
// 24 and lands INSIDE the button's 52 by 52 box, so the reader aiming at
// « close » is aiming at « add ». Measured on the served copy with
// `elementFromPoint`, not deduced.
//
// AND IT COMES BACK WHEN THE MESSAGE HAS FINISHED LEAVING, not when it starts —
// and ONLY on that path. The message fades out over its own transition; a
// button restored on the first frame of that fade is a target appearing under a
// finger still travelling towards the close it was aiming at. The wait is the
// message's exit duration and nothing else. A page arriving with an action of
// its own waits for nothing: delaying THAT would make the button late on every
// navigation, which is a rendering change with no defect behind it.
import { useLayoutEffect, useRef, useState } from "react";
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { icons } from "./icons";
import { useMessagePresent } from "./message-presence";
import { rowFor } from "./navigation";
import { useRights } from "../lib/account";
import { Icon } from "../ui/icon";
import { useUiState } from "../lib/store-access";
import { addAction, addActionDrawing, addActionWord } from "../ui/variants";
import { InTopBar } from "../ui/in-top-bar";
import { useDesktop } from "../lib/desktop";
import { screens } from "../lib/shell-doors";

// The message's exit duration. It is the one number this component owns, and
// it is the message's, not the button's — they move together or the target
// appears under a finger that is still travelling.
const AFTER_A_MESSAGE_MS = 200;

export function ActionButton(): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  // THE « ＋ » ASKS FOR A MEDIUM, so it is offered to an account that may ask
  // (F65) — absent for a role that only sees, and under a ceiling that forbids it.
  const rights = useRights();
  const wanted = rowFor(state.page as string | undefined)?.actionButton === true
    && rights.holds("acquisition.request");
  const messageShown = useMessagePresent();
  // IN THE TOP BAR no message lies over it, so a desktop keeps it: it left the bar for five seconds otherwise.
  const desktop = useDesktop();

  // Held back only on the message's FALLING edge. `wasShown` is a ref rather
  // than state because it decides whether an effect arms a timer, and a second
  // render is not what should tell it.
  const [heldBack, setHeldBack] = useState(false);
  const wasShown = useRef(messageShown);
  // A LAYOUT EFFECT, and the difference is a painted frame. `useEffect` runs
  // AFTER the browser has painted, so the render that first sees `messageShown`
  // false committed `hidden={false}` — the button came back for one frame,
  // vanished for 200 ms and came back again. That frame is the target appearing
  // under a finger still travelling towards the close it was aiming at, which
  // is the whole reason the wait exists. The engine never had that window: its
  // `fab.hidden` stayed true until the timer fired.
  useLayoutEffect(() => {
    const leaving = wasShown.current && !messageShown;
    wasShown.current = messageShown;
    if (!leaving) return;
    setHeldBack(true);
    const timer = window.setTimeout(
      () => setHeldBack(false),
      AFTER_A_MESSAGE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [messageShown]);

  return (
    <InTopBar slot="action">
      <button
        id="fab"
        data-part="shell/add-action"
        aria-label={t("navigation.actionButtonLabel")}
        className={addAction()}
        hidden={!wanted || (!desktop && (messageShown || heldBack))}
        // The « ＋ » ALWAYS opens a FRESH search: no query handed back from a
        // previous visit, and « follow », never a mode stuck from a resolution.
        onClick={() => screens.add("", "follow")}
      >
        <Icon
          paths={icons.plus}
          strokeWidth={2.4}
          className={addActionDrawing()}
        />
        <span className={addActionWord()}>{t("navigation.actionButtonWord")}</span>
      </button>
    </InTopBar>
  );
}
