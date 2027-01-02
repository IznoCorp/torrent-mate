(function () {
  // The page's own data, read from the element that loaded this file: a file is the same for every
  // visitor, so the place to return to and the reasons v1 may give ride as attributes of its tag.
  var data = document.currentScript.dataset;
  var RETURN_TO = JSON.parse(data.returnTo);
  var REASONS = JSON.parse(data.reasons);
  var form = document.querySelector('#loginform');
  var refusal = document.querySelector('#loginerr');
  // The refusal line's own words are « bad credentials »: kept, since an unanswered request borrows the line.
  var INVALID = refusal ? refusal.textContent : '';
  // AN ALERT, SET HERE AND NOT IN THE SHELL'S MARKUP: the line is a live region before anything is written
  // into it, so a screen reader says the refusal, and the shell's sign-in region stays as it is.
  if (refusal && refusal.setAttribute) refusal.setAttribute('role', 'alert');
  function refused(code) {
    return '/?refus=1&why=' + code + '&next=' + encodeURIComponent(RETURN_TO);
  }
  // A REFUSAL WITH NO REASON OF ITS OWN IS SAID IN PLACE. The page used to be served again for it, with an
  // empty form: a mistyped password cost the e-mail too. The form is shown again (the startup screen took its
  // place at the submit), the e-mail kept, the password cleared and focused, and the line — an alert — says
  // which of the two happened: credentials refused, or a request the server never answered.
  function stay(words) {
    var login = document.querySelector('#login');
    var splash = document.querySelector('#splash');
    if (splash) splash.hidden = true;
    if (login) login.hidden = false;
    if (refusal) {
      refusal.textContent = words;
      refusal.hidden = false;
    }
    form.password.value = '';
    form.password.focus();
  }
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
  form.addEventListener('submit', function (event) {
    event.preventDefault();
    if (!form.checkValidity()) return;
    fetch('/api/v1/auth/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: form.username.value.trim(), password: form.password.value })
    }).then(function (answer) {
      if (answer.ok) {
        // The application boots from scratch after this page: the mark is how its first boot
        // knows a person has just signed in, and proposes the install (`app/install-state.ts`).
        try { sessionStorage.setItem('tm-signed-in', '1'); } catch (e) {}
        return location.replace(RETURN_TO);
      }
      return answer.json().catch(function () { return {}; })
        .then(function (problem) {
          var code = problem && problem.code;
          // A refusal v1 explains (an access switched off) is its own page: the reason line says why.
          if (REASONS.indexOf(code) >= 0) return location.replace(refused(code));
          // A SERVER ERROR WITH NO CODED BODY (a proxy's 502 while the service restarts) checked nothing:
          // it is said as an unanswered request, never as « bad credentials ».
          if (answer.status >= 500 && !code) return stay(data.noAnswer || INVALID);
          stay(INVALID);
        });
    }).catch(function () { stay(data.noAnswer || INVALID); });
  });
})();
