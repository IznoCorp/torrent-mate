// Registration is best-effort here: the live host is the only place a
// worker exists. On a static server (a preview) there is
// nothing to register, and an unhandled rejection would say otherwise.
if ("serviceWorker" in navigator)
  addEventListener("load", () =>
    navigator.serviceWorker.register("/sw.js").catch(() => {}),
  );
