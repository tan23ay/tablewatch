const form = document.getElementById('auth'), msg = document.getElementById('msg'), go = document.getElementById('go');
let mode = 'login';
fetch('/api/me').then(r => { if (r.ok) location.replace('/app.html'); }).catch(() => {});
document.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => {
  mode = b.dataset.mode; msg.textContent = '';
  document.querySelectorAll('[data-mode]').forEach(x => x.setAttribute('aria-pressed', x === b));
  document.querySelectorAll('[data-new]').forEach(l => { l.hidden = mode === 'login'; l.querySelector('input').required = mode !== 'login'; });
  form.password.minLength = mode === 'login' ? 0 : 10;
  form.password.autocomplete = mode === 'login' ? 'current-password' : 'new-password';
  go.textContent = mode === 'login' ? 'Sign in' : 'Create account';
});
form.onsubmit = async e => {
  e.preventDefault(); msg.textContent = ''; go.disabled = true;
  try {
    const r = await fetch('/api/' + mode, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(Object.fromEntries(new FormData(form))) });
    if (r.ok) return location.assign('/app.html');
    const d = await r.json().catch(() => ({}));
    msg.textContent = typeof d.detail === 'string' ? d.detail : r.status === 422 ? 'Check the email, and use a password of 10 or more characters.' : 'The site had a problem. Try again shortly.';
  } catch { msg.textContent = 'No connection. Check your internet and try again.'; }
  go.disabled = false;
};
