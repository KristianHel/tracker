'use strict';

(() => {

  function setupForm(formId, page) {

    const form = document.getElementById(formId);

    if (!form) {
      console.error('Missing form:', formId);
      return;
    }

    form.addEventListener('submit', (event) => {

      event.preventDefault();

      const values = new FormData(form);

      const room = String(values.get('room') || '').trim();
      const token = String(values.get('token') || '');

      const error = document.getElementById('launch-error');

      if (!/^[A-Za-z0-9_-]{1,64}$/.test(room)) {
        error.textContent = 'Invalid room name.';
        return;
      }

      if (!token) {
        error.textContent = 'Please enter your token.';
        return;
      }

      error.textContent = '';

      const params = new URLSearchParams({
        room: room,
        token: token
      });

      window.location.href =
        `${page}#${params.toString()}`;

    });

  }

  setupForm('tracker-form', '/track.html');
  setupForm('viewer-form', '/view.html');

})();
