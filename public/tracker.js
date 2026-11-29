(() => {
  'use strict';

  const params = new URLSearchParams(location.hash.slice(1));
  const room = params.get('room') || 'rally';
  const token = params.get('token') || '';
  const el = (id) => document.getElementById(id);
  const ui = {
    start: el('start'), stop: el('stop'), gpsDot: el('gps-dot'), gpsStatus: el('gps-status'),
    serverDot: el('server-dot'), serverStatus: el('server-status'), speed: el('speed'),
    accuracy: el('accuracy'), gpsTime: el('gps-time'), queue: el('queue'),
    coordinates: el('coordinates'), wakeLock: el('wake-lock'), note: el('phone-note')
  };

  const state = {
    ws: null, tracking: false, watchId: null, wakeLock: null,
    reconnectTimer: null, reconnectAttempt: 0, heartbeatTimer: null, watchdogTimer: null,
    lastServerMessageMs: 0, pending: [], sent: 0, nextClientId: 1, sessionId: null
  };
  const MAX_PENDING = 2000;

  function wsUrl() {
    return `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`;
  }
  function setDot(node, color) { node.className = `dot ${color}`; }
  function setServer(color, text) { setDot(ui.serverDot, color); ui.serverStatus.textContent = text; }
  function setGps(color, text) { setDot(ui.gpsDot, color); ui.gpsStatus.textContent = text; }
  function isOpen() { return state.ws && state.ws.readyState === WebSocket.OPEN; }
  function updateQueue() { ui.queue.textContent = `${state.pending.length} / ${state.sent}`; }
  function send(payload) {
    if (!isOpen()) return false;
    try { state.ws.send(JSON.stringify(payload)); return true; } catch { return false; }
  }

  function clearConnectionTimers() {
    clearInterval(state.heartbeatTimer);
    clearInterval(state.watchdogTimer);
    state.heartbeatTimer = null;
    state.watchdogTimer = null;
  }

  function startConnectionTimers() {
    clearConnectionTimers();
    state.heartbeatTimer = setInterval(() => {
      send({type: 'heartbeat', client_time_ms: Date.now()});
    }, 10000);
    state.watchdogTimer = setInterval(() => {
      if (isOpen() && Date.now() - state.lastServerMessageMs > 30000) {
        setServer('yellow', 'Connection stale — reconnecting…');
        state.ws.close(4100, 'stale connection');
      }
    }, 5000);
  }

  function scheduleReconnect() {
    if (state.reconnectTimer) return;
    const delay = Math.min(15000, 750 * (2 ** state.reconnectAttempt)) + Math.random() * 500;
    state.reconnectAttempt += 1;
    state.reconnectTimer = setTimeout(() => {
      state.reconnectTimer = null;
      connect();
    }, delay);
  }

  function connect(force = false) {
    if (!token) {
      setServer('red', 'Missing tracker token — return to the start page');
      return;
    }
    if (!force && state.ws && [WebSocket.OPEN, WebSocket.CONNECTING].includes(state.ws.readyState)) return;
    if (state.ws) {
      state.ws.onclose = null;
      try { state.ws.close(); } catch { /* no-op */ }
    }
    clearConnectionTimers();
    setServer('yellow', 'Connecting to server…');
    const ws = new WebSocket(wsUrl());
    state.ws = ws;

    ws.addEventListener('open', () => {
      state.lastServerMessageMs = Date.now();
      send({type: 'auth', role: 'tracker', room, token});
    });
    ws.addEventListener('message', (event) => {
      state.lastServerMessageMs = Date.now();
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (message.type === 'auth_ok') {
        state.reconnectAttempt = 0;
        state.sessionId = message.session_id;
        setServer('green', `Connected · room ${room}`);
        startConnectionTimers();
        flushPending();
      } else if (message.type === 'heartbeat_ack') {
        if (isOpen()) setServer('green', `Connected · room ${room}`);
      } else if (message.type === 'position_ack') {
        const index = state.pending.findIndex((item) => item.client_id === message.client_id);
        if (index >= 0) state.pending.splice(index, 1);
        state.sent += 1;
        updateQueue();
      } else if (message.type === 'session_started') {
        state.sessionId = message.session && message.session.id;
        ui.note.textContent = 'PC started a new session. Tracking continues without interruption.';
      } else if (message.type === 'error') {
        ui.note.textContent = message.message || 'Server rejected a message.';
      }
    });
    ws.addEventListener('close', (event) => {
      clearConnectionTimers();
      if (state.ws !== ws) return;
      setServer('yellow', event.code === 4003 ? 'Authentication failed' : 'Disconnected — reconnecting…');
      if (event.code !== 4003) scheduleReconnect();
    });
    ws.addEventListener('error', () => {
      setServer('yellow', 'Connection problem — reconnecting…');
    });
  }

  function flushPending() {
    if (!isOpen()) return;
    for (const point of state.pending) send(point);
    updateQueue();
  }

  async function requestWakeLock() {
    if (!('wakeLock' in navigator) || document.visibilityState !== 'visible') {
      ui.wakeLock.textContent = 'Unavailable';
      return;
    }
    try {
      state.wakeLock = await navigator.wakeLock.request('screen');
      ui.wakeLock.textContent = 'Active';
      state.wakeLock.addEventListener('release', () => {
        state.wakeLock = null;
        ui.wakeLock.textContent = 'Released';
      });
    } catch {
      ui.wakeLock.textContent = 'Not active';
    }
  }

  function queuePosition(position) {
    const {latitude, longitude, accuracy, speed, heading, altitude} = position.coords;
    const point = {
      type: 'position',
      client_id: `${Date.now()}-${state.nextClientId++}`,
      lat: latitude,
      lon: longitude,
      accuracy,
      speed_mps: Number.isFinite(speed) ? speed : null,
      heading: Number.isFinite(heading) ? heading : null,
      altitude: Number.isFinite(altitude) ? altitude : null,
      gps_time_ms: position.timestamp
    };
    state.pending.push(point);
    if (state.pending.length > MAX_PENDING) state.pending.splice(0, state.pending.length - MAX_PENDING);

    const kmh = Number.isFinite(speed) ? Math.max(0, speed * 3.6) : 0;
    ui.speed.textContent = `${kmh.toFixed(1)} km/h`;
    ui.accuracy.textContent = `${accuracy.toFixed(1)} m`;
    ui.gpsTime.textContent = new Date(position.timestamp).toLocaleTimeString();
    ui.coordinates.textContent = `${latitude.toFixed(6)}, ${longitude.toFixed(6)}`;
    setGps('green', 'GPS active');
    updateQueue();
    flushPending();
  }

  function gpsError(error) {
    const messages = {1: 'Location permission denied', 2: 'GPS position unavailable', 3: 'GPS timed out'};
    setGps('red', messages[error.code] || error.message || 'GPS error');
  }

  async function startTracking() {
    if (state.tracking) return;
    if (!navigator.geolocation) {
      setGps('red', 'Geolocation is not supported');
      return;
    }
    state.tracking = true;
    ui.start.disabled = true;
    ui.stop.disabled = false;
    setGps('yellow', 'Waiting for GPS…');
    await requestWakeLock();
    state.watchId = navigator.geolocation.watchPosition(queuePosition, gpsError, {
      enableHighAccuracy: true,
      maximumAge: 0,
      timeout: 15000
    });
  }

  async function stopTracking() {
    if (state.watchId !== null) navigator.geolocation.clearWatch(state.watchId);
    state.watchId = null;
    state.tracking = false;
    ui.start.disabled = false;
    ui.stop.disabled = true;
    setGps('red', 'GPS stopped');
    if (state.wakeLock) await state.wakeLock.release();
  }

  function recoverFromWake() {
    if (isOpen() && Date.now() - state.lastServerMessageMs < 25000) {
      send({type: 'heartbeat', client_time_ms: Date.now()});
      flushPending();
    } else {
      connect(true);
    }
    if (state.tracking && !state.wakeLock) requestWakeLock();
  }

  ui.start.addEventListener('click', startTracking);
  ui.stop.addEventListener('click', stopTracking);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') recoverFromWake();
    else if (state.tracking) ui.note.textContent = 'Keep this page visible for the most reliable GPS updates.';
  });
  window.addEventListener('pageshow', recoverFromWake);
  window.addEventListener('online', () => connect(true));
  window.addEventListener('offline', () => setServer('red', 'Device is offline'));
  window.addEventListener('beforeunload', () => {
    clearConnectionTimers();
    if (state.watchId !== null) navigator.geolocation.clearWatch(state.watchId);
  });

  connect();
})();
