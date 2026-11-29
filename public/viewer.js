(() => {
  'use strict';

  const params = new URLSearchParams(location.hash.slice(1));
  const room = params.get('room') || 'rally';
  const token = params.get('token') || '';
  const el = (id) => document.getElementById(id);
  const ui = {
    serverDot: el('server-dot'), serverStatus: el('server-status'), trackerDot: el('tracker-dot'),
    trackerStatus: el('tracker-status'), liveDot: el('live-dot'), liveStatus: el('live-status'),
    speed: el('speed'), accuracy: el('accuracy'), lastUpdate: el('last-update'),
    gpsTime: el('gps-time'), trailPoints: el('trail-points'), coordinates: el('coordinates'),
    duration: el('duration'), distance: el('distance'), maxSpeed: el('max-speed'),
    fitRoute: el('fit-route'), centerCar: el('center-car'), followCar: el('follow-car'),
    newSession: el('new-session'), liveTab: el('live-tab'), historyTab: el('history-tab'),
    historyPanel: el('history-panel'), sessionList: el('session-list'),
    exportGpx: el('export-gpx'), exportCsv: el('export-csv'), note: el('viewer-note')
  };

  const map = L.map('map', {zoomControl: true}).setView([62.0, 26.0], 6);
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
  const route = L.polyline([], {color: '#e63946', weight: 4, opacity: 0.9}).addTo(map);
  let marker = null;

  const state = {
    ws: null, reconnectTimer: null, reconnectAttempt: 0, heartbeatTimer: null,
    watchdogTimer: null, lastServerMessageMs: 0, lastGpsReceivedMs: null,
    trackerOnline: false, currentSessionId: null, currentSummary: null,
    sessions: [], currentPoints: new Map(), historyPoints: new Map(),
    selectedSessionId: null, selectedSummary: null, mode: 'live', fittedOnce: false,
    syncRequestedAt: 0
  };

  function wsUrl() { return `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`; }
  function setDot(node, color) { node.className = `dot ${color}`; }
  function isOpen() { return state.ws && state.ws.readyState === WebSocket.OPEN; }
  function send(payload) {
    if (!isOpen()) return false;
    try { state.ws.send(JSON.stringify(payload)); return true; } catch { return false; }
  }
  function formatAge(ms) {
    if (ms === null || ms === undefined) return '—';
    const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
    return seconds < 2 ? 'just now' : `${seconds} s ago`;
  }
  function formatDuration(ms) {
    const total = Math.max(0, Math.floor((ms || 0) / 1000));
    const h = String(Math.floor(total / 3600)).padStart(2, '0');
    const m = String(Math.floor((total % 3600) / 60)).padStart(2, '0');
    const s = String(total % 60).padStart(2, '0');
    return `${h}:${m}:${s}`;
  }
  function sortedPoints(pointMap) { return [...pointMap.values()].sort((a, b) => a.seq - b.seq); }
  function activePoints() { return state.mode === 'live' ? sortedPoints(state.currentPoints) : sortedPoints(state.historyPoints); }
  function activeSummary() { return state.mode === 'live' ? state.currentSummary : state.selectedSummary; }
  function latestPoint(points = activePoints()) { return points.length ? points[points.length - 1] : null; }

  function updateMetricPoint(point) {
    if (!point) return;
    const speed = point.speed_mps == null ? 0 : Math.max(0, point.speed_mps * 3.6);
    ui.speed.textContent = `${speed.toFixed(1)} km/h`;
    ui.accuracy.textContent = `${Number(point.accuracy).toFixed(1)} m`;
    ui.gpsTime.textContent = new Date(point.gps_time_ms).toLocaleTimeString();
    ui.coordinates.textContent = `${Number(point.lat).toFixed(6)}, ${Number(point.lon).toFixed(6)}`;
  }

  function updateSummary(summary) {
    if (!summary) return;
    ui.trailPoints.textContent = String(summary.point_count ?? activePoints().length);
    let duration = summary.duration_ms || 0;
    if (summary.current && summary.started_ms) duration = Date.now() - summary.started_ms;
    ui.duration.textContent = formatDuration(duration);
    ui.distance.textContent = `${((summary.distance_m || 0) / 1000).toFixed(2)} km`;
    ui.maxSpeed.textContent = `${((summary.max_speed_mps || 0) * 3.6).toFixed(1)} km/h`;
  }

  function renderRoute({fit = false} = {}) {
    const points = activePoints();
    const coordinates = points.map((point) => [point.lat, point.lon]);
    route.setLatLngs(coordinates);
    const last = latestPoint(points);
    if (last) {
      if (!marker) marker = L.circleMarker([last.lat, last.lon], {
        radius: 7, color: '#fff', weight: 2, fillColor: '#1677e8', fillOpacity: 1
      }).addTo(map);
      else marker.setLatLng([last.lat, last.lon]);
      updateMetricPoint(last);
      if (state.mode === 'live' && ui.followCar.checked) map.panTo([last.lat, last.lon], {animate: false});
    } else if (marker) {
      map.removeLayer(marker);
      marker = null;
    }
    const summary = activeSummary();
    updateSummary(summary);
    if (fit && coordinates.length) {
      if (coordinates.length === 1) map.setView(coordinates[0], 16);
      else map.fitBounds(route.getBounds(), {padding: [30, 30]});
    }
  }

  function renderSessionList() {
    ui.sessionList.replaceChildren();
    for (const session of state.sessions) {
      const button = document.createElement('button');
      button.className = `session-item${session.id === (state.mode === 'live' ? state.currentSessionId : state.selectedSessionId) ? ' active' : ''}`;
      const title = document.createElement('strong');
      title.textContent = session.current ? 'Current live session' : new Date(session.started_ms).toLocaleString();
      const details = document.createElement('span');
      details.textContent = `${session.point_count} points · ${(session.distance_m / 1000).toFixed(2)} km · ${formatDuration(session.duration_ms)}`;
      button.append(title, details);
      button.addEventListener('click', () => {
        if (session.current) showLive();
        else loadHistory(session);
      });
      ui.sessionList.append(button);
    }
  }

  function applyRoomState(message) {
    const oldSessionId = state.currentSessionId;
    state.currentSessionId = message.session && message.session.id;
    state.currentSummary = message.session || state.currentSummary;
    state.sessions = Array.isArray(message.sessions) ? message.sessions : state.sessions;
    state.trackerOnline = Boolean(message.tracker_online);
    state.lastGpsReceivedMs = message.last_gps_received_ms ?? state.lastGpsReceivedMs;
    if (oldSessionId && state.currentSessionId && oldSessionId !== state.currentSessionId) {
      state.currentPoints.clear();
      state.fittedOnce = false;
      if (state.mode === 'live') renderRoute();
    }
    renderSessionList();
    if (state.mode === 'live') updateSummary(state.currentSummary);
  }

  function addCurrentPoints(points) {
    let gap = false;
    const before = sortedPoints(state.currentPoints);
    let lastSeq = before.length ? before[before.length - 1].seq : 0;
    for (const point of points) {
      if (!point || !Number.isInteger(point.seq)) continue;
      if (lastSeq && point.seq > lastSeq + 1) gap = true;
      state.currentPoints.set(point.seq, point);
      lastSeq = Math.max(lastSeq, point.seq);
    }
    if (gap) requestSync(true);
    if (state.mode === 'live') renderRoute();
  }

  function requestSync(forceFull = false) {
    if (!isOpen()) return;
    const points = sortedPoints(state.currentPoints);
    const after = forceFull || !state.currentSessionId || !points.length ? 0 : points[points.length - 1].seq;
    state.syncRequestedAt = Date.now();
    send({type: 'sync_request', session_id: forceFull ? null : state.currentSessionId, after_seq: after});
  }

  function clearConnectionTimers() {
    clearInterval(state.heartbeatTimer);
    clearInterval(state.watchdogTimer);
    state.heartbeatTimer = null;
    state.watchdogTimer = null;
  }
  function startConnectionTimers() {
    clearConnectionTimers();
    state.heartbeatTimer = setInterval(() => send({type: 'heartbeat', client_time_ms: Date.now()}), 10000);
    state.watchdogTimer = setInterval(() => {
      if (isOpen() && Date.now() - state.lastServerMessageMs > 30000) {
        ui.serverStatus.textContent = 'Connection stale — reconnecting…';
        setDot(ui.serverDot, 'yellow');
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
      ui.serverStatus.textContent = 'Missing viewer token — return to the start page';
      setDot(ui.serverDot, 'red');
      return;
    }
    if (!force && state.ws && [WebSocket.OPEN, WebSocket.CONNECTING].includes(state.ws.readyState)) return;
    if (state.ws) {
      state.ws.onclose = null;
      try { state.ws.close(); } catch { /* no-op */ }
    }
    clearConnectionTimers();
    setDot(ui.serverDot, 'yellow');
    ui.serverStatus.textContent = 'Connecting…';
    const ws = new WebSocket(wsUrl());
    state.ws = ws;
    ws.addEventListener('open', () => {
      state.lastServerMessageMs = Date.now();
      send({type: 'auth', role: 'viewer', room, token});
    });
    ws.addEventListener('message', (event) => {
      state.lastServerMessageMs = Date.now();
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      handleMessage(message);
    });
    ws.addEventListener('close', (event) => {
      clearConnectionTimers();
      if (state.ws !== ws) return;
      setDot(ui.serverDot, event.code === 4003 ? 'red' : 'yellow');
      ui.serverStatus.textContent = event.code === 4003 ? 'Authentication failed' : 'Disconnected — reconnecting…';
      if (event.code !== 4003) scheduleReconnect();
    });
    ws.addEventListener('error', () => {
      setDot(ui.serverDot, 'yellow');
      ui.serverStatus.textContent = 'Connection problem — reconnecting…';
    });
  }

  function handleMessage(message) {
    switch (message.type) {
      case 'auth_ok':
        state.reconnectAttempt = 0;
        setDot(ui.serverDot, 'green');
        ui.serverStatus.textContent = `Connected · room ${room}`;
        startConnectionTimers();
        requestSync();
        break;
      case 'heartbeat_ack':
        setDot(ui.serverDot, 'green');
        ui.serverStatus.textContent = `Connected · room ${room}`;
        break;
      case 'room_state':
        applyRoomState(message);
        break;
      case 'sync_begin':
        if (message.session && message.session.id !== state.currentSessionId) {
          state.currentSessionId = message.session.id;
          state.currentPoints.clear();
        }
        if (message.after_seq === 0 || message.truncated) state.currentPoints.clear();
        state.currentSummary = message.session || state.currentSummary;
        break;
      case 'sync_points':
        if (message.session_id === state.currentSessionId) addCurrentPoints(message.points || []);
        break;
      case 'sync_end':
        state.currentSummary = message.session || state.currentSummary;
        if (state.mode === 'live') {
          renderRoute({fit: !state.fittedOnce});
          state.fittedOnce = true;
        }
        ui.note.textContent = 'Route synchronized.';
        break;
      case 'position':
        if (message.session_id !== state.currentSessionId) {
          state.currentSessionId = message.session_id;
          state.currentPoints.clear();
        }
        state.lastGpsReceivedMs = message.last_gps_received_ms;
        state.currentSummary = message.session;
        addCurrentPoints([message.point]);
        ui.note.textContent = `Received ${new Date(message.point.received_ms).toLocaleTimeString()}`;
        break;
      case 'telemetry':
        state.lastGpsReceivedMs = message.last_gps_received_ms;
        state.currentSummary = message.session || state.currentSummary;
        if (message.speed_mps != null) ui.speed.textContent = `${Math.max(0, message.speed_mps * 3.6).toFixed(1)} km/h`;
        if (message.accuracy != null) ui.accuracy.textContent = `${Number(message.accuracy).toFixed(1)} m`;
        if (message.gps_time_ms) ui.gpsTime.textContent = new Date(message.gps_time_ms).toLocaleTimeString();
        if (state.mode === 'live') updateSummary(state.currentSummary);
        ui.note.textContent = message.filter_reason === 'stationary_drift' ? 'GPS active · stationary drift filtered' : `GPS point filtered: ${message.filter_reason}`;
        break;
      case 'tracker_status':
        state.trackerOnline = Boolean(message.online);
        break;
      case 'session_started':
        applyRoomState(message);
        state.currentPoints.clear();
        state.fittedOnce = false;
        showLive();
        ui.note.textContent = 'New session started. Phone tracking continues.';
        break;
      case 'session_begin':
        state.historyPoints.clear();
        state.selectedSummary = message.session;
        state.selectedSessionId = message.session && message.session.id;
        break;
      case 'session_points':
        for (const point of message.points || []) state.historyPoints.set(point.seq, point);
        break;
      case 'session_end':
        state.selectedSummary = message.session || state.selectedSummary;
        state.mode = 'history';
        setModeButtons();
        renderSessionList();
        renderRoute({fit: true});
        ui.note.textContent = 'Showing a previous in-memory session.';
        break;
      case 'error':
        ui.note.textContent = message.message || 'Server error.';
        break;
    }
  }

  function updateFreshness() {
    const serverAge = Date.now() - state.lastServerMessageMs;
    if (!isOpen()) {
      setDot(ui.serverDot, navigator.onLine ? 'yellow' : 'red');
    } else if (serverAge > 20000) {
      setDot(ui.serverDot, 'yellow');
      ui.serverStatus.textContent = 'Server delayed';
    } else {
      setDot(ui.serverDot, 'green');
    }

    setDot(ui.trackerDot, state.trackerOnline ? 'green' : 'red');
    ui.trackerStatus.textContent = state.trackerOnline ? 'Phone tracker online' : 'Phone tracker offline';

    const ageSeconds = state.lastGpsReceivedMs == null ? Infinity : (Date.now() - state.lastGpsReceivedMs) / 1000;
    let color = 'red'; let label = 'OFFLINE';
    if (ageSeconds <= 5) { color = 'green'; label = 'LIVE'; }
    else if (ageSeconds <= 15) { color = 'yellow'; label = 'DELAYED'; }
    setDot(ui.liveDot, color);
    ui.liveStatus.textContent = label;
    ui.lastUpdate.textContent = formatAge(state.lastGpsReceivedMs);
    if (state.mode === 'live') updateSummary(state.currentSummary);
  }

  function setModeButtons() {
    ui.liveTab.classList.toggle('active', state.mode === 'live');
    ui.historyTab.classList.toggle('active', state.mode === 'history');
    ui.historyPanel.hidden = state.mode === 'live';
  }
  function showLive() {
    state.mode = 'live';
    state.selectedSessionId = null;
    setModeButtons();
    renderSessionList();
    renderRoute({fit: true});
  }
  function showHistoryPanel() {
    state.mode = 'history';
    setModeButtons();
    const firstPrevious = state.sessions.find((session) => !session.current);
    if (firstPrevious) loadHistory(firstPrevious);
    else {
      state.historyPoints.clear();
      state.selectedSummary = null;
      renderRoute();
      ui.note.textContent = 'No previous sessions yet. ZERO / New session archives the current route here.';
    }
  }
  function loadHistory(session) {
    state.mode = 'history';
    state.selectedSessionId = session.id;
    state.selectedSummary = session;
    state.historyPoints.clear();
    setModeButtons();
    renderSessionList();
    send({type: 'load_session', session_id: session.id});
  }

  function fileSafeTimestamp(ms) {
    return new Date(ms || Date.now()).toISOString().replace(/[:.]/g, '-');
  }
  function download(filename, type, content) {
    const blob = new Blob([content], {type});
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  function xmlEscape(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;'}[char]));
  }
  function exportGpx() {
    const points = activePoints(); const summary = activeSummary();
    if (!points.length) { ui.note.textContent = 'There are no route points to export.'; return; }
    const rows = points.map((point) => {
      const ele = point.altitude == null ? '' : `<ele>${point.altitude}</ele>`;
      return `<trkpt lat="${point.lat}" lon="${point.lon}">${ele}<time>${new Date(point.gps_time_ms).toISOString()}</time><extensions><accuracy>${point.accuracy}</accuracy><speed>${point.speed_mps ?? ''}</speed></extensions></trkpt>`;
    }).join('');
    const name = `Rally route ${new Date(summary.started_ms).toLocaleString()}`;
    const gpx = `<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="Rally Live Tracker V2" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>${xmlEscape(name)}</name><trkseg>${rows}</trkseg></trk></gpx>`;
    download(`rally-${fileSafeTimestamp(summary.started_ms)}.gpx`, 'application/gpx+xml', gpx);
  }
  function exportCsv() {
    const points = activePoints(); const summary = activeSummary();
    if (!points.length) { ui.note.textContent = 'There are no route points to export.'; return; }
    const header = 'sequence,gps_time,received_time,latitude,longitude,accuracy_m,speed_kmh,heading_deg,altitude_m';
    const rows = points.map((point) => [
      point.seq, new Date(point.gps_time_ms).toISOString(), new Date(point.received_ms).toISOString(),
      point.lat, point.lon, point.accuracy, point.speed_mps == null ? '' : (point.speed_mps * 3.6).toFixed(3),
      point.heading ?? '', point.altitude ?? ''
    ].join(','));
    download(`rally-${fileSafeTimestamp(summary.started_ms)}.csv`, 'text/csv;charset=utf-8', `${header}\n${rows.join('\n')}\n`);
  }

  ui.fitRoute.addEventListener('click', () => renderRoute({fit: true}));
  ui.centerCar.addEventListener('click', () => {
    const point = latestPoint();
    if (point) map.setView([point.lat, point.lon], Math.max(map.getZoom(), 16));
  });
  ui.newSession.addEventListener('click', () => {
    if (confirm('Start a new session? The current route will stay in temporary History until the server restarts.')) {
      send({type: 'new_session'});
    }
  });
  ui.liveTab.addEventListener('click', showLive);
  ui.historyTab.addEventListener('click', showHistoryPanel);
  ui.exportGpx.addEventListener('click', exportGpx);
  ui.exportCsv.addEventListener('click', exportCsv);

  function recoverFromWake() {
    map.invalidateSize();
    if (!isOpen() || Date.now() - state.lastServerMessageMs > 20000) connect(true);
    else {
      send({type: 'heartbeat', client_time_ms: Date.now()});
      requestSync();
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') recoverFromWake();
  });
  window.addEventListener('pageshow', recoverFromWake);
  window.addEventListener('focus', () => {
    if (Date.now() - state.syncRequestedAt > 3000) recoverFromWake();
  });
  window.addEventListener('online', () => connect(true));
  window.addEventListener('offline', () => {
    setDot(ui.serverDot, 'red');
    ui.serverStatus.textContent = 'PC is offline';
  });
  window.addEventListener('beforeunload', clearConnectionTimers);

  setModeButtons();
  setInterval(updateFreshness, 500);
  connect();
})();
