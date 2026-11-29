'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const auth = readAuth('viewer');
  const ui = {
    serverDot: $('server-dot'), serverStatus: $('server-status'), trackerDot: $('tracker-dot'), trackerStatus: $('tracker-status'), gpsDot: $('gps-dot'), gpsStatus: $('gps-status'),
    liveState: $('live-state'), speed: $('speed'), coordinates: $('coordinates'), heading: $('heading'), accuracy: $('accuracy'), lastUpdate: $('last-update'), battery: $('battery'), noise: $('noise'), acceleration: $('acceleration'), serviceState: $('service-state'),
    primaryAlerts: $('primary-alerts'), toasts: $('toast-stack'), activeEvents: $('active-events'), activeCount: $('active-count'), outstandingCount: $('outstanding-count'), vehicleIdentityLabel: $('vehicle-identity-label'), eventLog: $('event-log'),
    duration: $('duration'), distance: $('distance'), maxSpeed: $('max-speed'), trailPoints: $('trail-points'), follow: $('follow-car'),
    liveTab: $('live-tab'), historyTab: $('history-tab'), eventsTab: $('events-tab'), livePanel: $('live-panel'), historyPanel: $('history-panel'), eventsPanel: $('events-panel'), sessionList: $('session-list'),
    locate: $('locate-vehicle'), fit: $('fit-route'), setService: $('set-service'), cancelPick: $('cancel-map-pick'), pickNote: $('map-pick-note'), requestStatus: $('request-status'), newSession: $('new-session'), exportGpx: $('export-gpx'), exportCsv: $('export-csv'),
    settingsOpen: $('settings-open'), settings: $('settings-dialog'), settingsForm: $('settings-form'), serviceDiameter: $('service-diameter'), serviceConfirm: $('service-confirm'), serviceHysteresis: $('service-hysteresis'), repositionService: $('reposition-service'), clearService: $('clear-service'),
    noiseEnabled: $('noise-enabled'), noiseThreshold: $('noise-threshold'), noiseDuration: $('noise-duration'), incidentEnabled: $('incident-enabled'), incidentThreshold: $('incident-threshold'), incidentCooldown: $('incident-cooldown'),
    vehiclePreset: $('vehicle-preset'), customInitials: $('custom-initials'), vehiclePreview: $('vehicle-preview'),
    alarmPattern: $('alarm-pattern'), infoPattern: $('info-pattern'), soundVolume: $('sound-volume'), testAlarm: $('test-alarm'), testInfo: $('test-info')
  };

  if (!auth.token) {
    ui.serverStatus.textContent = 'MISSING VIEWER TOKEN';
    return;
  }

  function readAuth(role) {
    const fragment = new URLSearchParams(location.hash.slice(1));
    const key = `tgr-v3-auth-${role}`;
    let room = fragment.get('room'); let token = fragment.get('token');
    if (room && token) {
      sessionStorage.setItem(key, JSON.stringify({room, token}));
      history.replaceState(null, '', location.pathname);
    } else {
      try { const saved = JSON.parse(sessionStorage.getItem(key) || '{}'); room = saved.room; token = saved.token; } catch { room = null; token = null; }
    }
    return {room: room || 'rally', token: token || ''};
  }

  const map = L.map('map', {zoomControl: true, preferCanvas: true}).setView([62, 26], 6);
  L.tileLayer('https://api.maptiler.com/maps/streets-v4/{z}/{x}/{y}.png?key=PdeJFW1phMm1i9IbMmXK', {
    tileSize: 512, zoomOffset: -1, maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
    attribution: '&copy; MapTiler &copy; OpenStreetMap contributors'
  }).addTo(map);
  const route = L.polyline([], {color: '#e31937', weight: 4, opacity: .92}).addTo(map);
  const incidentLayer = L.layerGroup().addTo(map);

  const state = {
    ws: null, reconnectTimer: null, reconnectAttempt: 0, heartbeatTimer: null, authenticated: false, trackerOnline: false,
    currentSessionId: null, selectedSessionId: null, mode: 'live', sessions: [], currentPoints: new Map(), historyPoints: new Map(), currentSummary: null, selectedSummary: null,
    latest: null, lastGpsMs: null, events: new Map(), monitoring: {}, service: {}, serviceInside: null,
    vehicleIdentity: {preset:'EE',initials:'EE',color:'#e31937',text_color:'#ffffff'}, serviceCircle: null, vehicleMarker: null,
    mapPickService: false, fittedOnce: false, soundTimer: null, audio: null,
    sound: loadSoundSettings()
  };

  function loadSoundSettings() {
    try { return {...{alarm: 'urgent', info: 'chime', volume: .7}, ...JSON.parse(localStorage.getItem('tgr-v3-sound') || '{}')}; }
    catch { return {alarm: 'urgent', info: 'chime', volume: .7}; }
  }
  function saveSoundSettings() { localStorage.setItem('tgr-v3-sound', JSON.stringify(state.sound)); }
  function wsUrl() { return `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`; }
  function isOpen() { return state.ws && state.ws.readyState === WebSocket.OPEN && state.authenticated; }
  function send(payload) { if (!isOpen()) return false; try { state.ws.send(JSON.stringify(payload)); return true; } catch { return false; } }
  function setLight(node, color) { node.className = `signal-light ${color}`; }
  function connect() {
    clearTimeout(state.reconnectTimer); setLight(ui.serverDot, 'amber'); ui.serverStatus.textContent = 'CONNECTING';
    const ws = new WebSocket(wsUrl()); state.ws = ws;
    ws.addEventListener('open', () => ws.send(JSON.stringify({type: 'auth', role: 'viewer', room: auth.room, token: auth.token})));
    ws.addEventListener('message', (event) => { let data; try { data = JSON.parse(event.data); } catch { return; } handleMessage(data); });
    ws.addEventListener('close', (event) => {
      state.authenticated = false; clearInterval(state.heartbeatTimer); setLight(ui.serverDot, 'red');
      ui.serverStatus.textContent = event.code === 4003 ? 'AUTH FAILED' : 'OFFLINE'; scheduleReconnect(); refreshSignals();
    });
    ws.addEventListener('error', () => ws.close());
  }
  function scheduleReconnect() {
    const delay = Math.min(30000, 1000 * (2 ** Math.min(state.reconnectAttempt++, 5))) + Math.random() * 500;
    clearTimeout(state.reconnectTimer); state.reconnectTimer = setTimeout(connect, delay);
  }
  function handleMessage(data) {
    if (data.type === 'auth_ok') {
      state.authenticated = true; state.reconnectAttempt = 0; setLight(ui.serverDot, 'green'); ui.serverStatus.textContent = 'SERVER LIVE';
      clearInterval(state.heartbeatTimer); state.heartbeatTimer = setInterval(() => send({type: 'heartbeat', client_time_ms: Date.now()}), 10000);
      const lastSeq = Math.max(0, ...state.currentPoints.keys());
      send({type: 'sync_request', session_id: state.currentSessionId, after_seq: lastSeq});
    } else if (data.type === 'room_state') {
      applyRoomState(data);
    } else if (data.type === 'sync_begin') {
      if (data.truncated || data.session.id !== state.currentSessionId) state.currentPoints.clear();
      state.currentSessionId = data.session.id; state.currentSummary = data.session;
    } else if (data.type === 'sync_points') {
      data.points.forEach((point) => state.currentPoints.set(point.seq, point));
    } else if (data.type === 'sync_end') {
      state.currentSummary = data.session; if (state.mode === 'live') refreshRoute(); refreshSessionUi();
    } else if (data.type === 'position') {
      if (data.session_id !== state.currentSessionId) { state.currentSessionId = data.session_id; state.currentPoints.clear(); }
      state.currentPoints.set(data.point.seq, data.point); state.latest = data.point; state.lastGpsMs = data.last_gps_received_ms; state.currentSummary = data.session;
      updateTelemetry(data.point); if (state.mode === 'live') { route.addLatLng([data.point.lat, data.point.lon]); updateVehicle(data.point); if (ui.follow.checked) panVehicleSafely(data.point); }
      refreshSessionUi(); refreshSignals();
    } else if (data.type === 'telemetry') {
      state.lastGpsMs = data.last_gps_received_ms; state.currentSummary = data.session || state.currentSummary; updateTelemetry(data); refreshSessionUi(); refreshSignals();
    } else if (data.type === 'tracker_status') {
      state.trackerOnline = data.online; refreshSignals();
    } else if (data.type === 'session_started') {
      state.currentPoints.clear(); state.currentSessionId = data.session.id; state.currentSummary = data.session; state.sessions = data.sessions || []; state.latest = null; state.lastGpsMs = null; route.setLatLngs([]); if (state.vehicleMarker) map.removeLayer(state.vehicleMarker); state.vehicleMarker = null; refreshSessionUi(); refreshSessions();
    } else if (data.type === 'session_begin') {
      state.historyPoints.clear(); state.selectedSessionId = data.session.id; state.selectedSummary = data.session;
    } else if (data.type === 'session_points') {
      data.points.forEach((point) => state.historyPoints.set(point.seq, point));
    } else if (data.type === 'session_end') {
      state.selectedSummary = data.session; state.mode = 'history'; refreshRoute(); refreshSessionUi();
    } else if (data.type === 'event_created') {
      upsertEvent(data.event, true);
    } else if (data.type === 'event_updated') {
      upsertEvent(data.event, false);
    } else if (data.type === 'monitoring_updated') {
      state.monitoring = data.monitoring || {}; populateSettings();
    } else if (data.type === 'service_updated') {
      state.service = data.service || {}; state.serviceInside = data.service_inside; renderService(); populateSettings();
    } else if (data.type === 'vehicle_identity_updated') {
      state.vehicleIdentity = data.vehicle_identity || state.vehicleIdentity; updateVehicle(state.latest); refreshEvents(); populateSettings();
    } else if (data.type === 'error') {
      showToast(data.message || 'Server error', 'danger');
    }
  }

  function applyRoomState(data) {
    state.currentSessionId = data.session?.id || state.currentSessionId; state.currentSummary = data.session || state.currentSummary; state.sessions = data.sessions || [];
    state.trackerOnline = Boolean(data.tracker_online); state.lastGpsMs = data.last_gps_received_ms; state.latest = data.latest || state.latest;
    state.monitoring = data.monitoring || state.monitoring; state.service = data.service || state.service; state.serviceInside = data.service_inside;
    state.vehicleIdentity = data.vehicle_identity || state.vehicleIdentity;
    (data.events || []).forEach((event) => state.events.set(event.id, event));
    if (state.latest) { updateTelemetry(state.latest); updateVehicle(state.latest); }
    renderService(); refreshSignals(); refreshSessions(); refreshEvents(); populateSettings();
  }

  function sortedPoints(pointMap) { return [...pointMap.values()].sort((a, b) => a.seq - b.seq); }
  function activePointMap() { return state.mode === 'history' ? state.historyPoints : state.currentPoints; }
  function refreshRoute() {
    const points = sortedPoints(activePointMap()); route.setLatLngs(points.map((p) => [p.lat, p.lon]));
    if (points.length) { updateVehicle(points.at(-1)); fitPoints(points); }
    ui.trailPoints.textContent = String(points.length);
  }
  function updateVehicle(point) {
    if (!Number.isFinite(point?.lat) || !Number.isFinite(point?.lon)) return;
    const heading = Number.isFinite(point.heading) ? point.heading : 0;
    const hasIncident = [...state.events.values()].some((e) => !e.resolved_ms && (e.kind === 'crew_sos' || e.kind === 'possible_incident'));
    const identity = state.vehicleIdentity || {};
    const initials = escapeHtml(identity.initials || 'EE');
    const color = /^#[0-9a-f]{6}$/i.test(identity.color || '') ? identity.color : '#e31937';
    const textColor = /^#[0-9a-f]{6}$/i.test(identity.text_color || '') ? identity.text_color : '#ffffff';
    const icon = L.divIcon({className: '', iconSize: [48, 48], iconAnchor: [24, 24], html: `<div class="vehicle-identity-marker${hasIncident ? ' incident' : ''}" style="--vehicle-color:${color};--vehicle-text:${textColor}"><span>${initials}</span><i class="heading-arrow" style="transform:rotate(${heading}deg)"></i></div>`});
    if (!state.vehicleMarker) state.vehicleMarker = L.marker([point.lat, point.lon], {icon, zIndexOffset: 1000}).addTo(map);
    else state.vehicleMarker.setLatLng([point.lat, point.lon]).setIcon(icon);
    ui.vehicleIdentityLabel.textContent = identity.initials || 'EE';
    ui.vehicleIdentityLabel.style.backgroundColor = color;
    ui.vehicleIdentityLabel.style.color = textColor;
  }
  function panVehicleSafely(point) {
    if (!Number.isFinite(point?.lat)) return;
    const target = L.latLng(point.lat, point.lon); const pointPx = map.latLngToContainerPoint(target); const size = map.getSize();
    if (pointPx.x < 360 || pointPx.y < 110 || pointPx.x > size.x - 80 || pointPx.y > size.y - 80) map.panTo(target, {animate: true});
  }
  function fitPoints(points) {
    if (!points.length) return; const bounds = L.latLngBounds(points.map((p) => [p.lat, p.lon]));
    if (bounds.isValid()) map.fitBounds(bounds, {paddingTopLeft: [360, 90], paddingBottomRight: [50, 80], maxZoom: 16});
  }
  function locateVehicle() {
    const point = state.latest || sortedPoints(state.currentPoints).at(-1); if (!point) return;
    map.setView([point.lat, point.lon], Math.max(map.getZoom(), 15), {animate: true});
    setTimeout(() => map.panBy([-120, 40]), 250);
  }

  function updateTelemetry(data) {
    const speed = data.speed_mps == null ? null : data.speed_mps * 3.6;
    if (speed != null) ui.speed.textContent = speed.toFixed(1);
    if (Number.isFinite(data.lat) && Number.isFinite(data.lon)) ui.coordinates.textContent = `${data.lat.toFixed(6)}, ${data.lon.toFixed(6)}`;
    if (data.heading != null) ui.heading.textContent = `${Math.round(data.heading)}° ${headingName(data.heading)}`;
    if (data.accuracy != null) ui.accuracy.textContent = `${Number(data.accuracy).toFixed(1)} m`;
    if (data.battery_pct != null) ui.battery.textContent = `${Math.round(data.battery_pct)}%`;
    if (data.noise_dbfs != null) ui.noise.textContent = `${Number(data.noise_dbfs).toFixed(0)} dBFS${data.noise_active ? ' · ACTIVE' : ''}`;
    if (data.accel_g != null) ui.acceleration.textContent = `${Number(data.accel_g).toFixed(2)} g${data.motion_active ? ' · ACTIVE' : ''}`;
    ui.liveState.textContent = speed != null && speed > 3 ? 'On the move' : 'Vehicle tracked';
  }
  function headingName(degrees) { return ['N','NE','E','SE','S','SW','W','NW'][Math.round(((degrees % 360) + 360) % 360 / 45) % 8]; }
  function formatAge(stamp) { if (!stamp) return '—'; const seconds = Math.max(0, Math.round((Date.now() - stamp) / 1000)); return seconds < 2 ? 'just now' : `${seconds} s ago`; }
  function formatDuration(ms) { const total = Math.max(0, Math.floor((ms || 0) / 1000)); return `${String(Math.floor(total / 3600)).padStart(2,'0')}:${String(Math.floor((total % 3600) / 60)).padStart(2,'0')}:${String(total % 60).padStart(2,'0')}`; }
  function refreshSignals() {
    setLight(ui.serverDot, state.authenticated ? 'green' : 'red'); ui.serverStatus.textContent = state.authenticated ? 'SERVER LIVE' : 'OFFLINE';
    setLight(ui.trackerDot, state.trackerOnline ? 'green' : 'red'); ui.trackerStatus.textContent = state.trackerOnline ? 'PHONE ONLINE' : 'PHONE OFFLINE';
    const age = state.lastGpsMs ? Date.now() - state.lastGpsMs : Infinity; const color = age < 15000 ? 'green' : age < 60000 ? 'amber' : 'red';
    setLight(ui.gpsDot, color); ui.gpsStatus.textContent = age < 15000 ? 'GPS LIVE' : age < 60000 ? 'GPS DELAYED' : 'GPS STALE'; ui.lastUpdate.textContent = formatAge(state.lastGpsMs);
  }
  function refreshSessionUi() {
    const summary = state.mode === 'history' ? state.selectedSummary : state.currentSummary; const points = activePointMap();
    if (!summary) return; let duration = summary.duration_ms || 0;
    if (state.mode === 'live' && summary.started_ms) duration = Date.now() - summary.started_ms;
    ui.duration.textContent = formatDuration(duration); ui.distance.textContent = `${((summary.distance_m || 0) / 1000).toFixed(2)} km`; ui.maxSpeed.textContent = `${((summary.max_speed_mps || 0) * 3.6).toFixed(1)} km/h`; ui.trailPoints.textContent = String(points.size);
  }

  function upsertEvent(event, announce) {
    if (!event?.id) return; state.events.set(event.id, event); refreshEvents(); updateVehicle(state.latest);
    if (announce) {
      if (event.kind === 'crew_sos' || event.kind === 'possible_incident') { playAlarm(); locateEvent(event); }
      else if (event.kind === 'crew_ok') { showEventToast(event); playInfo(); }
      else if (event.kind === 'service_arrival') { state.serviceInside = true; renderService(); showToast('Vehicle arrived at SERVICE'); playInfo(); }
      else if (event.kind === 'service_departure') { state.serviceInside = false; renderService(); showToast('Vehicle departed SERVICE'); playInfo(); }
    }
  }
  function eventTitle(kind) { return ({crew_sos:'CREW SOS',possible_incident:'POSSIBLE INCIDENT',crew_ok:'CREW OK',service_arrival:'ARRIVED AT SERVICE',service_departure:'DEPARTED SERVICE',status_request:'STATUS REQUEST'})[kind] || kind.replaceAll('_',' ').toUpperCase(); }
  function dangerEvent(event) { return event.kind === 'crew_sos' || event.kind === 'possible_incident'; }
  function crewMessage(event) { return event.kind === 'crew_sos' || event.kind === 'crew_ok'; }
  function vehicleInitials() { return state.vehicleIdentity?.initials || 'EE'; }
  function primaryEvent(event) {
    if (!dangerEvent(event) || event.resolved_ms) return false;
    if (!event.acknowledged_ms) return true;
    return event.kind === 'crew_sos' && Date.now() - event.created_ms < 60000;
  }
  function refreshEvents() {
    const events = [...state.events.values()].sort((a,b) => b.created_ms - a.created_ms);
    const active = events.filter((e) => (dangerEvent(e) && !e.resolved_ms) || (e.kind === 'crew_ok' && !e.acknowledged_ms) || (e.kind === 'status_request' && !e.resolved_ms));
    const outstanding = events.filter((e) => crewMessage(e) && !e.acknowledged_ms);
    ui.activeCount.textContent = String(active.length); ui.activeEvents.innerHTML = active.length ? active.map((e) => eventCard(e, true)).join('') : '<p class="empty">No active alerts.</p>';
    ui.outstandingCount.textContent = `${outstanding.length} UNACK`;
    ui.outstandingCount.classList.toggle('danger', outstanding.some((e) => e.kind === 'crew_sos'));
    ui.vehicleIdentityLabel.textContent = vehicleInitials();
    ui.vehicleIdentityLabel.style.backgroundColor = state.vehicleIdentity?.color || '#e31937';
    ui.vehicleIdentityLabel.style.color = state.vehicleIdentity?.text_color || '#ffffff';
    ui.eventLog.innerHTML = events.length ? events.map((e) => eventCard(e, false)).join('') : '<p class="empty">No events in this temporary session.</p>';
    const primary = events.filter(primaryEvent);
    ui.primaryAlerts.innerHTML = primary.map((e) => primaryCard(e)).join('');
    renderIncidentMarkers(events);
    bindEventActions();
    if (!primary.some((e) => !e.muted_ms)) stopAlarm();
  }
  function eventCard(event, active) {
    const cls = dangerEvent(event) ? 'danger' : event.kind === 'status_request' ? 'request' : 'info';
    const status = event.kind === 'status_request' && !event.resolved_ms ? 'Waiting for crew response' : event.resolved_ms ? 'Resolved' : event.acknowledged_ms ? `Team acknowledged ${new Date(event.acknowledged_ms).toLocaleTimeString()}` : event.delivered_ms ? 'Delivered · awaiting Team Acknowledgement' : 'Open';
    const showActions = dangerEvent(event) ? !event.resolved_ms : event.kind === 'crew_ok' && !event.acknowledged_ms;
    const buttons = showActions ? `<div class="event-actions">${event.acknowledged_ms ? '' : `<button data-action="acknowledge" data-event="${escapeHtml(event.id)}">Team acknowledge</button>`}${dangerEvent(event) ? `<button data-locate="${escapeHtml(event.id)}">Locate</button>${event.muted_ms ? '' : `<button data-action="mute" data-event="${escapeHtml(event.id)}">Mute</button>`}<button data-action="resolve" data-event="${escapeHtml(event.id)}">Resolve</button>` : ''}</div>` : '';
    const identity = crewMessage(event) ? `${escapeHtml(vehicleInitials())} · ` : '';
    return `<article class="event-item ${cls}"><header><strong>${identity}${eventTitle(event.kind)}</strong><time>${new Date(event.created_ms).toLocaleTimeString()}</time></header><p>${status}${event.detail ? ` · ${escapeHtml(event.detail)}` : ''}</p>${buttons}</article>`;
  }
  function primaryCard(event) {
    const blinking = event.kind === 'crew_sos' && !event.acknowledged_ms;
    return `<article class="primary-alert${blinking ? ' blinking' : ''}"><header><h2>${escapeHtml(vehicleInitials())} · ${eventTitle(event.kind)}</h2><time>${new Date(event.created_ms).toLocaleTimeString()}</time></header><p>${event.acknowledged_ms ? 'TEAM ACKNOWLEDGED · incident remains open' : 'Awaiting Team Acknowledgement'}</p><div class="event-actions">${event.acknowledged_ms ? '' : `<button data-action="acknowledge" data-event="${escapeHtml(event.id)}">TEAM ACKNOWLEDGE</button>`}<button data-locate="${escapeHtml(event.id)}">LOCATE VEHICLE</button>${event.muted_ms ? '' : `<button data-action="mute" data-event="${escapeHtml(event.id)}">MUTE</button>`}</div></article>`;
  }
  function bindEventActions() {
    document.querySelectorAll('[data-action]').forEach((button) => button.addEventListener('click', () => send({type:'event_action', event_id:button.dataset.event, action:button.dataset.action})));
    document.querySelectorAll('[data-locate]').forEach((button) => button.addEventListener('click', () => locateEvent(state.events.get(button.dataset.locate))));
  }
  function locateEvent(event) {
    if (Number.isFinite(event?.lat) && Number.isFinite(event?.lon)) { map.setView([event.lat,event.lon], Math.max(map.getZoom(),16), {animate:true}); setTimeout(() => map.panBy([-120,40]),250); }
    else locateVehicle();
  }
  function renderIncidentMarkers(events) {
    incidentLayer.clearLayers();
    events.filter((e) => dangerEvent(e) && !e.marker_deleted_ms && Number.isFinite(e.lat) && Number.isFinite(e.lon)).forEach((event) => {
      const icon = L.divIcon({className:'', iconSize:[22,22], iconAnchor:[11,22], html:`<div class="incident-pin${event.kind === 'crew_sos' ? ' sos' : ''}"></div>`});
      const popup = document.createElement('div'); popup.className = 'incident-popup';
      const heading = document.createElement('strong'); heading.textContent = `${vehicleInitials()} · ${eventTitle(event.kind)}`;
      const detail = document.createElement('p');
      detail.textContent = `${new Date(event.created_ms).toLocaleString()} · ${event.lat.toFixed(6)}, ${event.lon.toFixed(6)} · ${event.acknowledged_ms ? 'Team acknowledged' : 'Not acknowledged'}`;
      const button = document.createElement('button'); button.type = 'button'; button.textContent = 'DELETE MARKER';
      button.addEventListener('click', () => {
        if (confirm('Delete only this incident marker? The event and any active alarm will remain.')) send({type:'event_action',event_id:event.id,action:'delete_marker'});
      });
      popup.append(heading, detail, button);
      L.marker([event.lat,event.lon],{icon,zIndexOffset:900}).bindTooltip(eventTitle(event.kind)).bindPopup(popup).addTo(incidentLayer);
    });
  }
  function escapeHtml(value) { return String(value).replace(/[&<>'"]/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char])); }
  function showToast(text, style = '') { const toast = document.createElement('div'); toast.className = `toast${style ? ` ${style}` : ''}`; toast.textContent = text; ui.toasts.append(toast); setTimeout(() => toast.remove(), 10000); }
  function showEventToast(event) {
    const toast = document.createElement('div'); toast.className = 'toast';
    const label = document.createElement('strong'); label.textContent = `${vehicleInitials()} · CREW OK · ${new Date(event.created_ms).toLocaleTimeString()}`;
    const button = document.createElement('button'); button.type = 'button'; button.textContent = 'TEAM ACKNOWLEDGE'; button.style.marginLeft = '.7rem';
    button.addEventListener('click', () => { send({type:'event_action',event_id:event.id,action:'acknowledge'}); toast.remove(); });
    toast.append(label, button); ui.toasts.append(toast); setTimeout(() => toast.remove(), 10000);
  }

  function audioContext() { state.audio ||= new (window.AudioContext || window.webkitAudioContext)(); if (state.audio.state === 'suspended') state.audio.resume(); return state.audio; }
  function tone(frequency, duration, offset = 0, volume = state.sound.volume) {
    if (volume <= 0) return; const context = audioContext(); const oscillator = context.createOscillator(); const gain = context.createGain();
    oscillator.frequency.value = frequency; gain.gain.setValueAtTime(0.0001, context.currentTime + offset); gain.gain.exponentialRampToValueAtTime(Math.max(.001, volume * .16), context.currentTime + offset + .015); gain.gain.exponentialRampToValueAtTime(.0001, context.currentTime + offset + duration);
    oscillator.connect(gain).connect(context.destination); oscillator.start(context.currentTime + offset); oscillator.stop(context.currentTime + offset + duration + .02);
  }
  function alarmPulse(pattern = state.sound.alarm, volume = state.sound.volume) {
    if (pattern === 'off') return;
    if (pattern === 'siren') { tone(620,.34,0,volume); tone(920,.34,.35,volume); }
    else { tone(880,.16,0,volume); tone(880,.16,.23,volume); tone(660,.24,.48,volume); }
  }
  function playAlarm() { alarmPulse(); clearInterval(state.soundTimer); if (state.sound.alarm !== 'off') state.soundTimer = setInterval(alarmPulse, 1800); }
  function stopAlarm() { clearInterval(state.soundTimer); state.soundTimer = null; }
  function playInfo(pattern = state.sound.info, volume = state.sound.volume) { if (pattern === 'off') return; if (pattern === 'beep') tone(760,.18,0,volume); else { tone(660,.14,0,volume); tone(920,.22,.16,volume); } }
  function previewAlarm() {
    const pattern = ui.alarmPattern.value; const volume = Number(ui.soundVolume.value);
    if (pattern === 'off' || volume <= 0) { showToast('Alarm sound is off'); return; }
    alarmPulse(pattern, volume);
  }
  function previewInfo() {
    const pattern = ui.infoPattern.value; const volume = Number(ui.soundVolume.value);
    if (pattern === 'off' || volume <= 0) { showToast('Information sound is off'); return; }
    playInfo(pattern, volume);
  }

  function renderService() {
    if (state.serviceCircle) { map.removeLayer(state.serviceCircle); state.serviceCircle = null; }
    if (Number.isFinite(state.service?.lat) && Number.isFinite(state.service?.lon)) {
      state.serviceCircle = L.circle([state.service.lat,state.service.lon], {radius:(state.service.diameter_m || 20)/2,color:'#159b55',weight:2,fillColor:'#37d47f',fillOpacity:.2}).addTo(map);
      state.serviceCircle.bindTooltip('SERVICE',{permanent:true,direction:'top',offset:[0,-6],className:'service-label'});
      ui.serviceState.textContent = state.serviceInside == null ? 'Defined' : state.serviceInside ? 'IN SERVICE' : 'Outside service';
    } else ui.serviceState.textContent = 'Not defined';
  }
  function beginServicePick() { state.mapPickService = true; ui.pickNote.classList.remove('hidden'); ui.settings.close(); map.getContainer().style.cursor = 'crosshair'; }
  function cancelServicePick() { state.mapPickService = false; ui.pickNote.classList.add('hidden'); map.getContainer().style.cursor = ''; }
  map.on('click', (event) => {
    if (!state.mapPickService) return;
    send({type:'service_update',service:{lat:event.latlng.lat,lon:event.latlng.lng,diameter_m:Number(ui.serviceDiameter.value),confirm_seconds:Number(ui.serviceConfirm.value),hysteresis_m:Number(ui.serviceHysteresis.value)}});
    cancelServicePick(); showToast('SERVICE area defined');
  });

  function populateSettings() {
    const m = state.monitoring || {}; const s = state.service || {};
    if (s.diameter_m != null) ui.serviceDiameter.value = s.diameter_m; if (s.confirm_seconds != null) ui.serviceConfirm.value = s.confirm_seconds; if (s.hysteresis_m != null) ui.serviceHysteresis.value = s.hysteresis_m;
    ui.noiseEnabled.checked = Boolean(m.noise_enabled); if (m.noise_threshold_dbfs != null) ui.noiseThreshold.value = m.noise_threshold_dbfs; if (m.noise_duration_ms != null) ui.noiseDuration.value = m.noise_duration_ms;
    ui.incidentEnabled.checked = m.incident_enabled !== false; if (m.incident_threshold_g != null) ui.incidentThreshold.value = m.incident_threshold_g; if (m.incident_cooldown_ms != null) ui.incidentCooldown.value = m.incident_cooldown_ms / 1000;
    ui.vehiclePreset.value = state.vehicleIdentity?.preset || 'EE';
    if (state.vehicleIdentity?.preset === 'CUSTOM') ui.customInitials.value = state.vehicleIdentity.initials || '';
    refreshVehiclePreview();
    ui.alarmPattern.value = state.sound.alarm; ui.infoPattern.value = state.sound.info; ui.soundVolume.value = state.sound.volume;
  }
  const vehiclePresets = {
    EE:{initials:'EE',color:'#e31937',text:'#ffffff'}, OS:{initials:'OS',color:'#00a9e0',text:'#ffffff'},
    SP:{initials:'SP',color:'#7030a0',text:'#ffffff'}, TK:{initials:'TK',color:'#00a651',text:'#ffffff'},
    OI:{initials:'OI',color:'#f6b800',text:'#111111'}, KR:{initials:'KR',color:'#000000',text:'#ffffff'},
    CUSTOM:{initials:'CAR',color:'#6b7280',text:'#ffffff'}
  };
  function selectedVehicleIdentity() {
    const preset = ui.vehiclePreset.value;
    const base = vehiclePresets[preset] || vehiclePresets.EE;
    const initials = preset === 'CUSTOM' ? (ui.customInitials.value.trim().toUpperCase().replace(/[^A-Z0-9]/g,'').slice(0,4) || 'CAR') : base.initials;
    return {preset,initials,color:base.color,text_color:base.text};
  }
  function refreshVehiclePreview() {
    const identity = selectedVehicleIdentity();
    ui.customInitials.disabled = identity.preset !== 'CUSTOM';
    ui.vehiclePreview.textContent = identity.initials;
    ui.vehiclePreview.style.backgroundColor = identity.color;
    ui.vehiclePreview.style.color = identity.text_color;
  }
  function saveSettings() {
    state.sound = {alarm:ui.alarmPattern.value,info:ui.infoPattern.value,volume:Number(ui.soundVolume.value)}; saveSoundSettings();
    send({type:'vehicle_identity_update',vehicle_identity:selectedVehicleIdentity()});
    send({type:'monitoring_update',monitoring:{noise_enabled:ui.noiseEnabled.checked,noise_threshold_dbfs:Number(ui.noiseThreshold.value),noise_duration_ms:Number(ui.noiseDuration.value),incident_enabled:ui.incidentEnabled.checked,incident_threshold_g:Number(ui.incidentThreshold.value),incident_cooldown_ms:Number(ui.incidentCooldown.value)*1000}});
    if (Number.isFinite(state.service?.lat)) send({type:'service_update',service:{lat:state.service.lat,lon:state.service.lon,diameter_m:Number(ui.serviceDiameter.value),confirm_seconds:Number(ui.serviceConfirm.value),hysteresis_m:Number(ui.serviceHysteresis.value)}});
  }

  function refreshSessions() {
    ui.sessionList.innerHTML = state.sessions.length ? state.sessions.map((session) => `<button class="session-row" data-session="${escapeHtml(session.id)}"><strong>${session.current ? 'Current session' : new Date(session.started_ms).toLocaleString()}</strong><span>${session.point_count} points · ${(session.distance_m/1000).toFixed(2)} km</span></button>`).join('') : '<p class="empty">No previous sessions.</p>';
    ui.sessionList.querySelectorAll('[data-session]').forEach((button) => button.addEventListener('click', () => send({type:'load_session',session_id:button.dataset.session})));
  }
  function selectTab(name) {
    state.mode = name === 'history' ? 'history' : 'live';
    [ui.liveTab,ui.historyTab,ui.eventsTab].forEach((node) => node.classList.remove('active'));
    [ui.livePanel,ui.historyPanel,ui.eventsPanel].forEach((node) => node.classList.add('hidden'));
    if (name === 'live') { ui.liveTab.classList.add('active'); ui.livePanel.classList.remove('hidden'); refreshRoute(); }
    else if (name === 'history') { ui.historyTab.classList.add('active'); ui.historyPanel.classList.remove('hidden'); refreshSessions(); }
    else { ui.eventsTab.classList.add('active'); ui.eventsPanel.classList.remove('hidden'); }
  }

  function exportData(format) {
    const points = sortedPoints(activePointMap()); if (!points.length) { showToast('No route points to export'); return; }
    let content; let type; let extension;
    if (format === 'csv') {
      const header = 'seq,latitude,longitude,accuracy_m,speed_mps,heading,altitude,gps_time_iso,received_time_iso,battery_pct,noise_dbfs,accel_g';
      const rows = points.map((p) => [p.seq,p.lat,p.lon,p.accuracy,p.speed_mps??'',p.heading??'',p.altitude??'',new Date(p.gps_time_ms).toISOString(),new Date(p.received_ms).toISOString(),p.battery_pct??'',p.noise_dbfs??'',p.accel_g??''].join(','));
      content = [header,...rows].join('\n'); type = 'text/csv'; extension = 'csv';
    } else {
      const segments = points.map((p) => `<trkpt lat="${p.lat}" lon="${p.lon}">${p.altitude == null ? '' : `<ele>${p.altitude}</ele>`}<time>${new Date(p.gps_time_ms).toISOString()}</time></trkpt>`).join('');
      content = `<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="TGR-WRT Vehicle Status V3.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>${escapeHtml(auth.room)}</name><trkseg>${segments}</trkseg></trk></gpx>`; type = 'application/gpx+xml'; extension = 'gpx';
    }
    const link = document.createElement('a'); link.href = URL.createObjectURL(new Blob([content],{type})); link.download = `tgr-wrt-${auth.room}-${Date.now()}.${extension}`; link.click(); setTimeout(() => URL.revokeObjectURL(link.href),1000);
  }

  ui.locate.addEventListener('click', locateVehicle); ui.fit.addEventListener('click', () => fitPoints(sortedPoints(activePointMap()))); ui.setService.addEventListener('click', beginServicePick); ui.cancelPick.addEventListener('click', cancelServicePick); ui.repositionService.addEventListener('click', beginServicePick);
  ui.clearService.addEventListener('click', () => { send({type:'service_update',service:{clear:true}}); ui.settings.close(); });
  ui.requestStatus.addEventListener('click', () => send({type:'request_status'}));
  ui.newSession.addEventListener('click', () => { if (confirm('ZERO the live route and start a new temporary session?')) send({type:'new_session'}); });
  ui.liveTab.addEventListener('click', () => selectTab('live')); ui.historyTab.addEventListener('click', () => selectTab('history')); ui.eventsTab.addEventListener('click', () => selectTab('events'));
  ui.exportCsv.addEventListener('click', () => exportData('csv')); ui.exportGpx.addEventListener('click', () => exportData('gpx'));
  ui.settingsOpen.addEventListener('click', () => { populateSettings(); ui.settings.showModal(); });
  ui.settingsForm.addEventListener('submit', saveSettings);
  ui.vehiclePreset.addEventListener('change', refreshVehiclePreview); ui.customInitials.addEventListener('input', refreshVehiclePreview);
  ui.testAlarm.addEventListener('click', previewAlarm); ui.testInfo.addEventListener('click', previewInfo);
  setInterval(() => { refreshSignals(); refreshSessionUi(); refreshEvents(); },1000);
  window.addEventListener('resize', () => map.invalidateSize());
  populateSettings(); connect();
})();
