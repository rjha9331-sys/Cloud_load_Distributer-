(function () {
  var pw = document.getElementById('password');
  var toggle = document.getElementById('pw-toggle');
  var form = document.getElementById('login-form');
  var submit = document.getElementById('submit');

  toggle.addEventListener('click', function () {
    var show = pw.type === 'password';
    pw.type = show ? 'text' : 'password';
    toggle.textContent = show ? 'Hide' : 'Show';
    toggle.setAttribute('aria-pressed', String(show));
    pw.focus();
  });

  form.addEventListener('submit', function () {
    submit.disabled = true;
    submit.textContent = 'Signing in…';
  });

  // Coming back with the Back button should not leave the button stuck.
  window.addEventListener('pageshow', function () {
    submit.disabled = false;
    submit.textContent = 'Sign in';
  });

  // ----- Sign in / Create account tabs + validation -----
  var loginForm = form, regForm = document.getElementById('register-form');
  var tabL = document.getElementById('tab-login'), tabR = document.getElementById('tab-register');
  var title = document.getElementById('form-title');
  function show(reg) {
    loginForm.hidden = reg; regForm.hidden = !reg;
    tabL.classList.toggle('on', !reg); tabR.classList.toggle('on', reg);
    title.textContent = reg ? 'Create account' : 'Sign in';
  }
  tabL.addEventListener('click', function () { show(false); });
  tabR.addEventListener('click', function () { show(true); });

  var ru = document.getElementById('r-user'), rp = document.getElementById('r-pass'), rc = document.getElementById('r-conf');
  function setErr(input, id, msg) {
    document.getElementById(id).textContent = msg;
    input.classList.toggle('invalid', !!msg);
    return !msg;
  }
  function vUser() { return setErr(ru, 'r-user-err', /^[A-Za-z0-9_.-]{3,20}$/.test(ru.value.trim()) ? '' : 'Use 3-20 characters: letters, numbers, dot, dash or underscore.'); }
  function vPass() { return setErr(rp, 'r-pass-err', rp.value.length >= 8 ? '' : 'Password must be at least 8 characters.'); }
  function vConf() { return setErr(rc, 'r-conf-err', rc.value === rp.value && rc.value ? '' : 'The two passwords do not match.'); }
  ru.addEventListener('blur', vUser); rp.addEventListener('blur', vPass); rc.addEventListener('blur', vConf);
  rp.addEventListener('input', function () { if (rc.value) vConf(); });
  regForm.addEventListener('submit', function (ev) {
    var ok = [vUser(), vPass(), vConf()].every(Boolean);
    if (!ok) { ev.preventDefault(); regForm.querySelector('.invalid').focus(); }
  });

  // Respect "reduce motion" for the SVG packet animation too.
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    var svg = document.querySelector('.topology');
    if (svg && svg.pauseAnimations) svg.pauseAnimations();
  }
})();
