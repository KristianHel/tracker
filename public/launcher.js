'use strict';

(() => {
  const error = document.getElementById('launch-error');

  function openRole(role) {
    const room = document.getElementById(`${role}-room`).value.trim();
    const token = document.getElementById(`${role}-token`).value;

    if (!/^[A-Za-z0-9_-]{1,64}$/.test(room)) {
      error.textContent = 'Room must contain only letters, numbers, underscore or hyphen.';
      return;
    }

    if (!token) {
      error.textContent = 'Enter the token configured on the server.';
      return;
    }

    error.textContent = '';

    const page = role === 'tracker' ? 'track.html' : 'view.html';

    window.location.href =
      `/${page}#room=${encodeURIComponent(room)}&token=${encodeURIComponent(token)}`;
  }

  document.getElementById('open-tracker')
    .addEventListener('click', () => openRole('tracker'));

  document.getElementById('open-viewer')
    .addEventListener('click', () => openRole('viewer'));
})();
