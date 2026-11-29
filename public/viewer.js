'use strict';

(() => {
  const { readConfig, websocketUrl, formatClock, formatAge } = window.RallyCommon;
  const config = readConfig();
  const ui = Object.fromEntries([
    'connection-dot', 'connection-status', 'tracker-dot', 'tracker-status', 'speed',
    'accuracy', 'last-update', 'gps-time', 'point-count', 'coordinates', 'fit-route',
    'center-car', 'auto-follow', 'viewer-message'
  ].map((id) => [id, document.getElementById(id)]));

  const map = L.map('map', { zoomControl: true }).setView([62.0, 26.0], 6);
L.tileLayer(
  'https://api.maptiler.com/maps/streets-v4/{z}/{x}/{y}.png?key=PdeJFW1phMm1i9IbMmXK',
{
  tileSize: 512,
  zoomOffset: -1,
  maxZoom: 19,
  referrerPolicy: 'strict-origin-when-cross-origin',
  attribution: '&copy; MapTiler &copy; OpenStreetMap contributors'
}
).addTo(map);
  const route = L.polyline([], { color: '#e63946', weight: 4, opacity: 0.9 }).addTo(map);
  let marker = null;
  let accuracyCircle = null;
  let latestPoint = null;
  let socket;
  let reconnectTimer;
  let reconnectDelay = 1000;
  const seenSequences = new Set();

  function setDot(element, state) {
    element.className = `dot ${state || ''}`.trim();
  }

  function setTrackerOnline(online) {
    ui['tracker-status'].textContent = online ? 'Phone tracker online' : 'Phone tracker offline';
    setDot(ui['tracker-dot'], online ? 'good' : 'bad');
  }

  function applyPoint(point, follow = true) {
    if (seenSequences.has(point.seq)) return;
    seenSequences.add(point.seq);
    const latLng = [point.lat, point.lon];
    route.addLatLng(latLng);
    latestPoint = point;

    if (!marker) {
      marker = L.circleMarker(latLng, {
        radius: 9, color: '#ffffff', weight: 3, fillColor: '#1267e5', fillOpacity: 1
      }).addTo(map);
      accuracyCircle = L.circle(latLng, {
        radius: point.accuracy, color: '#1267e5', weight: 1, fillColor: '#1267e5', fillOpacity: 0.1
      }).addTo(map);
    } else {
      marker.setLatLng(latLng);
      accuracyCircle.setLatLng(latLng).setRadius(point.accuracy);
    }

    ui.speed.textContent = point.speed === null ? '—' : `${(point.speed * 3.6).toFixed(1)} km/h`;
    ui.accuracy.textContent = `${point.accuracy.toFixed(1)} m`;
    ui['gps-time'].textContent = formatClock(point.gpsTimestamp);
    ui['last-update'].textContent = formatAge(point.serverReceivedAt);
    ui['point-count'].textContent = String(route.getLatLngs().length);
    ui.coordinates.textContent = `${point.lat.toFixed(6)}, ${point.lon.toFixed(6)}`;
    ui['viewer-message'].textContent = `Received ${formatClock(point.serverReceivedAt)}`;

    if (follow && ui['auto-follow'].checked) map.setView(latLng, Math.max(map.getZoom(), 15), { animate: true });
  }

  function loadHistory(history) {
    route.setLatLngs([]);
    seenSequences.clear();
    if (!history.length) return;
    for (const point of history) applyPoint(point, false);
    const bounds = route.getBounds();
    if (bounds.isValid()) map.fitBounds(bounds.pad(0.15), { maxZoom: 16 });
  }

  function connect() {
    clearTimeout(reconnectTimer);
    ui['connection-status'].textContent = 'Connecting…';
    setDot(ui['connection-dot'], 'warn');
    socket = new WebSocket(websocketUrl());

    socket.addEventListener('open', () => {
      socket.send(JSON.stringify({ type: 'auth', role: 'viewer', room: config.room, token: config.token }));
    });

    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.type === 'auth-ok') {
        reconnectDelay = 1000;
        ui['connection-status'].textContent = `Connected · room ${message.room}`;
        setDot(ui['connection-dot'], 'good');
        setTrackerOnline(message.trackerOnline);
        loadHistory(message.history || []);
      } else if (message.type === 'point') {
        applyPoint(message.point, true);
      } else if (message.type === 'tracker-status') {
        setTrackerOnline(message.online);
      }
    });

    socket.addEventListener('close', (event) => {
      ui['connection-status'].textContent = event.code === 4003 ? 'Authentication failed: check viewer token' : 'Disconnected · retrying…';
      setDot(ui['connection-dot'], 'bad');
      if (event.code !== 4003) {
        reconnectTimer = setTimeout(connect, reconnectDelay);
        reconnectDelay = Math.min(10000, reconnectDelay * 1.7);
      }
    });
    socket.addEventListener('error', () => socket.close());
  }

  ui['fit-route'].addEventListener('click', () => {
    const bounds = route.getBounds();
    if (bounds.isValid()) map.fitBounds(bounds.pad(0.15), { maxZoom: 17 });
  });
  ui['center-car'].addEventListener('click', () => {
    if (latestPoint) map.setView([latestPoint.lat, latestPoint.lon], Math.max(map.getZoom(), 16));
  });
  setInterval(() => {
    if (latestPoint) {
      ui['last-update'].textContent = formatAge(latestPoint.serverReceivedAt);
      const ageSeconds = (Date.now() - latestPoint.serverReceivedAt) / 1000;
      if (ageSeconds > 10) ui['viewer-message'].textContent = `Position is stale (${Math.round(ageSeconds)} seconds old)`;
    }
  }, 1000);

  if (!config.room || !config.token) {
    ui['connection-status'].textContent = 'Missing room or token. Return to the start page.';
    setDot(ui['connection-dot'], 'bad');
  } else {
    connect();
  }
})();
