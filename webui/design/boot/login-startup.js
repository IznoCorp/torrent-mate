// Signing in navigates to a document of several megabytes; until its first frame is
// painted the browser still shows the sign-in page, so the wait belongs here: the
// startup screen (extracted from the shell like the rest of the gate) takes over at
// the submit, instead of a tap that answers nothing. Served as a file, never inline:
// the page runs under a Content-Security-Policy without `'unsafe-inline'`.
document.querySelector('#loginform').addEventListener('submit', function (e) {
  if (!e.currentTarget.checkValidity()) return;
  document.querySelector('#login').hidden = true;
  document.querySelector('#splash').hidden = false;
});
(function () {
  // ANOTHER APPLICATION PUT AT THIS ADDRESS, the former version on the way back: its server answers a page where
  // this one's says its build, and does not know this one's health. Nobody can sign in from here any more, so the
  // page becomes the one served. Looked at when the page is taken back in hand, and each minute it stays open: the
  // application's own check (`app/worker-registration.ts`) is in the bundles, which this page does not load.
  function another() {
    if (document.visibilityState !== 'visible') return;
    fetch('/build.json', { cache: 'no-store' }).then(function (answer) {
      if (!answer.ok) return;
      return answer.json().then(function () {}, function () {
        return fetch('/api/v1/health', { cache: 'no-store' }).then(function (health) {
          if (health.status === 404) location.reload();
        });
      });
    }).catch(function () {});
  }
  document.addEventListener('visibilitychange', another);
  setInterval(another, 60000);
})();
