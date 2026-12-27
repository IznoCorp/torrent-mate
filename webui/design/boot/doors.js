// The served sign-in page's two doors, as the application's gate drives them (`src/app/gate.ts`):
// Plex first, the password behind its link. A file of its own and not a module of the application:
// a visitor with no session receives none of it, and this page runs under a
// Content-Security-Policy without `'unsafe-inline'`.
//
// THE PLEX PIN RUNS ON THE SERVER: it answers a PIN and Plex's page, the page is opened, then the
// PIN is asked about once a second while unclaimed. Both operations are public.
//
// EVERY ENDING IS SAID, from the words the page carries by code; Plex not answering opens the
// password, the door of last resort. Nothing is asked of the server on load.
(function () {
  var PENDING = 202;
  var UNREACHABLE = 503;
  var POLL_EVERY = 1000;
  var REFUSALS = JSON.parse(document.currentScript.dataset.refusals);
  // The place the visitor was going, written once on the password's own script tag.
  var RETURN_TO = JSON.parse(document.querySelector('script[data-return-to]').dataset.returnTo);

  function part(name) {
    return document.querySelector('[data-part="login/' + name + '"]');
  }
  var screen = document.querySelector('#login');
  var form = document.querySelector('#loginform');
  var password = form.querySelector('input[name="password"]');
  var reveal = part('password-reveal');
  var disclosure = part('password-disclosure');
  var submit = part('plex-submit');
  var SUBMIT_WORDS = submit.textContent;

  // THE SIGN-IN IN FLIGHT: its generation, so a wait cancelled or superseded stops asking, and
  // the window opened for it, closed once it ends.
  var generation = 0;
  var asked = false;
  var plexPage = null;

  function show(shown) {
    password.type = shown ? 'text' : 'password';
    reveal.setAttribute('aria-pressed', String(shown));
  }

  function openPassword(open) {
    form.hidden = !open;
    if (!open) show(false);
    disclosure.setAttribute('aria-expanded', String(open));
  }

  // SAID AT THE TAP, ONE AT A TIME: the button showed nothing while the server was slow, and each further tap asked
  // another PIN. It is off, with its words, until the sign-in ends or is cancelled.
  function draw(under) {
    asked = under;
    submit.disabled = under;
    submit.textContent = under ? submit.dataset.asked : SUBMIT_WORDS;
  }

  function stop() {
    generation += 1;
    draw(false);
    part('plex-pending').hidden = true;
    if (plexPage) plexPage.close();
    plexPage = null;
  }

  function down() {
    stop();
    part('plex-unreachable').hidden = false;
    openPassword(true);
  }

  function refused(answer) {
    stop();
    return answer.json().catch(function () { return {}; }).then(function (problem) {
      var code = problem && problem.code;
      var line = part('plex-refusal');
      line.textContent = Object.prototype.hasOwnProperty.call(REFUSALS, code) ? REFUSALS[code] : REFUSALS[''];
      line.hidden = false;
    });
  }

  // A 503 SAYS ITS OWN CODE when it carries one the page words (a Plex server that is not configured is not
  // one that « does not answer »), else that Plex does not answer; the password door opens in every case.
  // plex.tv down (`plex.unreachable`) IS the « does not answer » line, and keeps it.
  function unavailable(answer) {
    stop();
    return answer.json().catch(function () { return {}; }).then(function (problem) {
      var code = problem && problem.code;
      if (code === 'plex.unreachable' || !Object.prototype.hasOwnProperty.call(REFUSALS, code)) return down();
      var line = part('plex-refusal');
      line.textContent = REFUSALS[code];
      line.hidden = false;
      openPassword(true);
    });
  }

  function land() {
    stop();
    // The application boots from scratch after this page: the mark is how its first boot knows a
    // person has just signed in, and proposes the install (`app/install-state.ts`).
    try { sessionStorage.setItem('tm-signed-in', '1'); } catch (e) {}
    screen.hidden = true;
    document.querySelector('#splash').hidden = false;
    location.replace(RETURN_TO);
  }

  function wait(pinId, mine) {
    return fetch('/api/v1/auth/plex', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinId: pinId })
    }).catch(function () { return null; }).then(function (answer) {
      if (mine !== generation) return;
      if (answer && answer.status === PENDING) {
        part('plex-pending').hidden = false;
        setTimeout(function () {
          if (mine !== generation) return;
          // A screen no longer shown asks nothing more: the password has taken over.
          if (screen.hidden) return stop();
          wait(pinId, mine);
        }, POLL_EVERY);
        return;
      }
      if (answer && answer.ok) return land();
      if (!answer) return down();
      if (answer.status === UNREACHABLE) return unavailable(answer);
      return refused(answer);
    });
  }

  function start() {
    if (asked) return;
    stop();
    var mine = generation;
    draw(true);
    part('plex-unreachable').hidden = true;
    part('plex-refusal').hidden = true;
    // OPENED IN THE TAP, before the server answers: a window opened later is a blocked popup.
    plexPage = window.open('', '_blank');
    fetch('/api/v1/auth/plex/start', { method: 'POST', credentials: 'same-origin' })
      .catch(function () { return null; })
      .then(function (answer) {
        if (mine !== generation) return;
        if (!answer) return down();
        if (answer.status === UNREACHABLE) return unavailable(answer);
        if (!answer.ok) return refused(answer);
        return answer.json().then(function (started) {
          if (mine !== generation) return;
          if (plexPage) plexPage.location.href = started.signInUrl;
          part('plex-reopen').setAttribute('href', started.signInUrl);
          return wait(started.pinId, mine);
        });
      });
  }

  submit.addEventListener('click', start);
  part('plex-cancel').addEventListener('click', stop);
  disclosure.addEventListener('click', function () { openPassword(form.hidden); });
  // WHATEVER BECOMES OF THE SUBMIT, the secret is hidden again.
  form.addEventListener('submit', function () { show(false); });
  // The field keeps the focus and the caret when a pointer presses the button.
  reveal.addEventListener('mousedown', function (event) { event.preventDefault(); });
  reveal.addEventListener('click', function () {
    var kept = document.activeElement === password;
    var from = password.selectionStart;
    var to = password.selectionEnd;
    show(password.type === 'password');
    if (!kept) return;
    password.focus();
    password.setSelectionRange(from, to);
    // A change of type rebuilds the field's box, and the browser resets the caret after this
    // handler: it is put back on the frame that follows.
    requestAnimationFrame(function () { password.setSelectionRange(from, to); });
  });
})();
