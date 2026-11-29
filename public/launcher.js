'use strict';
(() => {
  function setup(formId, page) {
    const form = document.getElementById(formId);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const values = new FormData(form);
      const room = String(values.get('room') || '').trim();
      const token = String(values.get('token') || '');
      const error = document.getElementById('launch-error');
      if (!/^[A-Za-z0-9_.-]{1,64}$/.test(room)) {
        error.textContent = 'Room may contain only letters, numbers, dot, underscore and hyphen.';
        return;
      }
      if (!token) {
        error.textContent = 'Enter the token configured in Render.';
        return;
      }
      error.textContent = '';
      const params = new URLSearchParams({room, token});
      location.href = `${page}#${params.toString()}`;
    });
  }
  setup('tracker-form', '/track.html');
  setup('viewer-form', '/view.html');
})();
