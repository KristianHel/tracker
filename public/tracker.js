'use strict';

(() => {
  const { readConfig, websocketUrl, formatClock } = window.RallyCommon;
  const config = readConfig();
  const ui = Object.fromEntries([
    'gps-dot', 'gps-status', 'server-dot', 'server-status', 'start', 'stop', 'speed',
    'accuracy', 'fix-time', 'counts', 'coordinates', 'wake-lock', 'message'
  ].map((id) => [id, document.getElementById(id)]));

  let socket;
  let authenticated = false;
  let reconnectTimer;
  let reconnectDelay = 1000;
  let watchId = null;
  let wakeLock = null;
  let tracking = false;
  let lastFix = null;
  let lastQueuedTimestamp = 0;
  let sentCount = 0;
  const queue = [];
  const MAX_QUEUE = 2000;

  function setDot(element, state) {
    element.className = `dot ${state || ''}`.trim();
  }

  function updateCounts() {
    ui.counts.textContent = `${queue.length} / ${sentCount}`;
  }

  function connect() {
    clearTimeout(reconnectTimer);
    authenticated = false;
    ui['server-status'].textContent = 'Connecting to server…';
    setDot(ui['server-dot'], 'warn');
    socket = new WebSocket(websocketUrl());

    socket.addEventListener('open', () => {
      socket.send(JSON.stringify({ type: 'auth', role: 'tracker', room: config.room, token: config.token }));
    });

    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.type === 'auth-ok') {
        authenticated = true;
        reconnectDelay = 1000;
        ui['server-status'].textContent = `Connected · room ${message.room}`;
        setDot(ui['server-dot'], 'good');
        flushQueue();
      } else if (message.type === 'error') {
        ui.message.textContent = message.message;
        ui.message.classList.add('error');
      }
    });

    socket.addEventListener('close', (event) => {
      authenticated = false;
      ui['server-status'].textContent = event.code === 4003 ? 'Authentication failed: check tracker token' : 'Disconnected · retrying…';
      setDot(ui['server-dot'], 'bad');
      if (event.code !== 4003) {
        reconnectTimer = setTimeout(connect, reconnectDelay);
        reconnectDelay = Math.min(10000, reconnectDelay * 1.7);
      }
    });

    socket.addEventListener('error', () => socket.close());
  }

  function haversineMeters(a, b) {
    const radius = 6371000;
    const toRad = (value) => value * Math.PI / 180;
    const dLat = toRad(b.lat - a.lat);
    const dLon = toRad(b.lon - a.lon);
    const lat1 = toRad(a.lat);
    const lat2 = toRad(b.lat);
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
    return 2 * radius * Math.asin(Math.sqrt(h));
  }

  function enqueue(point) {
    if (point.gpsTimestamp === lastQueuedTimestamp) return;
    lastQueuedTimestamp = point.gpsTimestamp;
    queue.push(point);
    if (queue.length > MAX_QUEUE) queue.splice(0, queue.length - MAX_QUEUE);
    updateCounts();
    flushQueue();
  }

  function flushQueue() {
    if (!authenticated || !socket || socket.readyState !== WebSocket.OPEN) return;
    while (queue.length) {
      socket.send(JSON.stringify({ type: 'point', point: queue.shift() }));
      sentCount += 1;
    }
    updateCounts();
  }

  function onPosition(position) {
    const current = {
      lat: position.coords.latitude,
      lon: position.coords.longitude,
      accuracy: position.coords.accuracy,
      speed: Number.isFinite(position.coords.speed) && position.coords.speed >= 0 ? position.coords.speed : null,
      heading: Number.isFinite(position.coords.heading) && position.coords.heading >= 0 ? position.coords.heading : null,
      gpsTimestamp: position.timestamp
    };

    if (current.speed === null && lastFix) {
      const elapsed = (current.gpsTimestamp - lastFix.gpsTimestamp) / 1000;
      if (elapsed >= 0.5) current.speed = Math.min(150, haversineMeters(lastFix, current) / elapsed);
    }
    lastFix = current;

    ui.speed.textContent = current.speed === null ? '—' : `${(current.speed * 3.6).toFixed(1)} km/h`;
    ui.accuracy.textContent = `${current.accuracy.toFixed(1)} m`;
    ui['fix-time'].textContent = formatClock(current.gpsTimestamp);
    ui.coordinates.textContent = `${current.lat.toFixed(6)}, ${current.lon.toFixed(6)}`;
    ui['gps-status'].textContent = 'Receiving high-accuracy location';
    setDot(ui['gps-dot'], 'good');
    ui.message.textContent = 'Tracking is active. Do not lock the phone or switch apps.';
    ui.message.classList.remove('error');
    enqueue(current);
  }

  function onPositionError(error) {
    const messages = {
      1: 'Location permission denied. Allow precise location for Chrome, then tap Start again.',
      2: 'Location is unavailable. Move the phone near a window and check Location is enabled.',
      3: 'Waiting for a GPS fix…'
    };
    ui['gps-status'].textContent = messages[error.code] || error.message;
    setDot(ui['gps-dot'], error.code === 3 ? 'warn' : 'bad');
    ui.message.textContent = messages[error.code] || error.message;
    ui.message.classList.add('error');
  }

  async function acquireWakeLock() {
    if (!('wakeLock' in navigator) || document.visibilityState !== 'visible') {
      ui['wake-lock'].textContent = 'Unavailable';
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request('screen');
      ui['wake-lock'].textContent = 'Active';
      wakeLock.addEventListener('release', () => { ui['wake-lock'].textContent = 'Released'; });
    } catch (error) {
      ui['wake-lock'].textContent = `Failed: ${error.name}`;
    }
  }

  async function startTracking() {
    if (!config.room || !config.token) {
      ui.message.textContent = 'Missing room or token. Return to the start page.';
      ui.message.classList.add('error');
      return;
    }
    if (!navigator.geolocation) {
      ui.message.textContent = 'This browser does not support geolocation.';
      ui.message.classList.add('error');
      return;
    }
    tracking = true;
    ui.start.disabled = true;
    ui.stop.disabled = false;
    ui['gps-status'].textContent = 'Requesting location…';
    setDot(ui['gps-dot'], 'warn');
    await acquireWakeLock();
    watchId = navigator.geolocation.watchPosition(onPosition, onPositionError, {
      enableHighAccuracy: true,
      maximumAge: 0,
      timeout: 10000
    });
  }

  async function stopTracking() {
    tracking = false;
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null;
    if (wakeLock) await wakeLock.release().catch(() => {});
    wakeLock = null;
    ui.start.disabled = false;
    ui.stop.disabled = true;
    ui['gps-status'].textContent = 'GPS stopped';
    ui['wake-lock'].textContent = 'Not active';
    setDot(ui['gps-dot'], '');
    ui.message.textContent = 'Tracking stopped.';
  }

  document.addEventListener('visibilitychange', () => {
    if (tracking && document.visibilityState === 'visible' && (!wakeLock || wakeLock.released)) acquireWakeLock();
  });
  window.addEventListener('beforeunload', (event) => {
    if (tracking) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  ui.start.addEventListener('click', startTracking);
  ui.stop.addEventListener('click', stopTracking);

  if (!config.room || !config.token) {
    ui['server-status'].textContent = 'Missing connection details';
    setDot(ui['server-dot'], 'bad');
  } else {
    connect();
  }
})();
