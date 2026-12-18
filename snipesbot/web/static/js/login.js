import { api } from './api.js';
import { $ } from './dom.js';

const form = $('#login-form'), pw = $('#login-pw'), msg = $('#login-msg');

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  msg.textContent = '';
  try {
    await api('/login', { method: 'POST', body: { password: pw.value } });
    location.replace('/');
  } catch (err) {
    msg.textContent = err.message;
    pw.select();
  }
});
