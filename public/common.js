'use strict';

(() => {
  function readConfig() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
    const query = new URLSearchParams(location.search);
    return {
      room: hash.get('room') || query.get('room') || '',
      token: hash.get('token') || query.get('token') || ''
    };
  }

  function websocketUrl() {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${protocol}//${location.host}/ws`;
  }

  function formatClock(ms) {
    if (!Number.isFinite(ms)) return '—';
    return new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function formatAge(ms) {
    if (!Number.isFinite(ms)) return '—';
    const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
    return seconds < 2 ? 'just now' : `${seconds} s ago`;
  }

  window.RallyCommon = { readConfig, websocketUrl, formatClock, formatAge };
})();
