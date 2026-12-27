const $ = id => document.getElementById(id), form = $('auth');
let next = ''; try { next = sessionStorage.getItem('next') || ''; } catch {}
const enter = () => { try { sessionStorage.removeItem('next'); } catch {} location.replace('/app.html' + (next.startsWith('#/') ? next : '')); };
let fresh = false;
function mode(isNew) {
  fresh = isNew; $('msg').textContent = '';
  document.title = `${isNew ? 'Create your' : 'Sign in to'} TableWatch${isNew ? ' account' : ''}`;
  $('title').textContent = isNew ? 'Create your account' : 'Sign in'; $('go').textContent = isNew ? 'Create account' : 'Sign in';
  $('ask').textContent = isNew ? 'Already have an account?' : 'New to TableWatch?'; $('swap').textContent = isNew ? 'Sign in' : 'Create an account';
  $('pwLabel').textContent = isNew ? 'Password (at least 10 characters)' : 'Password';
  document.querySelectorAll('[data-new]').forEach(l => { l.hidden = !isNew; l.querySelector('input').required = isNew; });
  form.password.minLength = isNew ? 10 : 0; form.password.autocomplete = isNew ? 'new-password' : 'current-password';
}
$('swap').onclick = () => mode(!fresh);
mode(location.hash === '#new');
fetch('/api/me').then(r => { if (r.ok) enter(); }).catch(() => {});
form.onsubmit = async e => {
  e.preventDefault(); $('msg').textContent = ''; $('go').disabled = true;
  try {
    const r = await fetch(fresh ? '/api/signup' : '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(Object.fromEntries(new FormData(form))) });
    if (r.ok) return enter();
    const d = await r.json().catch(() => ({}));
    $('msg').textContent = typeof d.detail === 'string' ? d.detail : r.status === 422 ? 'Check the email address, and use a password of at least 10 characters.' : 'The site had a problem. Try again shortly.';
  } catch { $('msg').textContent = 'No connection. Check your internet and try again.'; }
  $('go').disabled = false;
};
