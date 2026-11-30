'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const auth = readAuth('tracker');
  const ui = {
    bar: $('connection-bar'), serverLight: $('server-light'), gpsLight: $('gps-light'), connectionText: $('connection-text'), gpsBarText: $('gps-bar-text'),
    sos: $('sos-button'), ok: $('ok-button'), messageStatus: $('message-status'), messageDetail: $('message-detail'), statusRequest: $('status-request'),
    gpsState: $('gps-state'), lastUpdate: $('last-update'), speed: $('speed'), heading: $('heading'), accuracy: $('accuracy'), battery: $('battery'), noise: $('noise'), acceleration: $('acceleration'),
    settings: $('phone-settings'), settingsOpen: $('phone-settings-open'), wakeEnabled: $('wake-lock-enabled'), enableSensors: $('enable-sensors'), note: $('tracker-note')
  };

  const state = {
    ws: null, reconnectTimer: null, reconnectAttempt: 0, heartbeatTimer: null, watchId: null,
    connected: false, authenticated: false, gpsFresh: false, lastPosition: null, lastPositionMs: 0,
    pendingPositions: new Map(), crewEvents: loadCrewEvents(), currentEventId: null,
    batteryPct: null, noiseDbfs: null, noiseActive: null, accelG: null, motionActive: null,
    monitoring: {noise_enabled: false, noise_threshold_dbfs: -28, noise_duration_ms: 1500, incident_enabled: true, incident_threshold_g: 2.5, incident_cooldown_ms: 30000},
    microphoneStarted: false, motionStarted: false, noiseAboveSince: null, lastIncidentMs: 0,
    microphoneContext: null, audio: null, acknowledgementTimer: null,
    wakeLock: null, screenWakeWanted: true
  };

  if (!auth.token) {
    ui.connectionText.textContent = 'MISSING TOKEN';
    ui.note.textContent = 'Return to the start page and enter the tracker token.';
    return;
  }

  function readAuth(role) {
    const fragment = new URLSearchParams(location.hash.slice(1));
    const key = `tgr-v3-auth-${role}`;
    let room = fragment.get('room');
    let token = fragment.get('token');
    if (room && token) {
      sessionStorage.setItem(key, JSON.stringify({room, token}));
      history.replaceState(null, '', location.pathname);
    } else {
      try {
        const saved = JSON.parse(sessionStorage.getItem(key) || '{}');
        room = saved.room; token = saved.token;
      } catch { room = null; token = null; }
    }
    return {room: room || 'rally', token: token || ''};
  }

  function eventStoreKey() { return `tgr-v3-events-${auth.room}`; }
  function loadCrewEvents() {
    try { return JSON.parse(localStorage.getItem(`tgr-v3-events-${auth.room || 'rally'}`) || '{}'); } catch { return {}; }
  }
  function saveCrewEvents() {
    const ids = Object.keys(state.crewEvents).sort((a, b) => state.crewEvents[b].created_ms - state.crewEvents[a].created_ms);
    ids.slice(50).forEach((id) => delete state.crewEvents[id]);
    localStorage.setItem(eventStoreKey(), JSON.stringify(state.crewEvents));
  }
  function newId(prefix) {
    const random = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    return `${prefix}:${random}`;
  }
  function wsUrl() { return `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`; }
  function isOpen() { return state.ws && state.ws.readyState === WebSocket.OPEN && state.authenticated; }
  function send(payload) {
    if (!isOpen()) return false;
    try { state.ws.send(JSON.stringify(payload)); return true; } catch { return false; }
  }
  function setLight(node, color) { node.className = `signal-light ${color}`; }
  function setBar(mode, text) {
    ui.bar.className = `connection-bar status-${mode}`;
    setLight(ui.serverLight, mode);
    ui.connectionText.textContent = text;
  }
  function connect() {
    clearTimeout(state.reconnectTimer);
    setBar('amber', 'CONNECTING');
    const ws = new WebSocket(wsUrl());
    state.ws = ws;
    ws.addEventListener('open', () => ws.send(JSON.stringify({type: 'auth', role: 'tracker', room: auth.room, token: auth.token})));
    ws.addEventListener('message', (event) => {
      let data; try { data = JSON.parse(event.data); } catch { return; }
      handleMessage(data);
    });
    ws.addEventListener('close', (event) => {
      state.connected = false; state.authenticated = false;
      clearInterval(state.heartbeatTimer);
      setBar('red', event.code === 4003 ? 'AUTH FAILED' : 'OFFLINE · RETRYING');
      markUndelivered();
      scheduleReconnect();
    });
    ws.addEventListener('error', () => ws.close());
  }
  function scheduleReconnect() {
    clearTimeout(state.reconnectTimer);
    const delay = Math.min(30000, 1000 * (2 ** Math.min(state.reconnectAttempt++, 5))) + Math.random() * 500;
    state.reconnectTimer = setTimeout(connect, delay);
  }
  function handleMessage(data) {
    if (data.type === 'auth_ok') {
      state.connected = true; state.authenticated = true; state.reconnectAttempt = 0;
      setBar('green', 'CONNECTED');
      clearInterval(state.heartbeatTimer);
      state.heartbeatTimer = setInterval(() => send({type: 'heartbeat', client_time_ms: Date.now()}), 10000);
      retryCrewEvents();
      if (state.lastPosition) transmitPosition(state.lastPosition);
    } else if (data.type === 'room_state') {
      if (data.monitoring) applyMonitoring(data.monitoring);
      reconcileCrewEvents(data.events || []);
    } else if (data.type === 'monitoring_updated') {
      applyMonitoring(data.monitoring || {});
    } else if (data.type === 'position_ack') {
      state.pendingPositions.delete(data.client_id);
    } else if (data.type === 'event_delivery') {
      handleDelivery(data);
    } else if (data.type === 'team_acknowledgement') {
      handleTeamAck(data.event);
    } else if (data.type === 'event_updated') {
      if (data.event && data.event.acknowledged_ms) handleTeamAck(data.event);
      if (data.event && data.event.resolved_ms && data.event.id === state.currentEventId) {
        ui.messageDetail.textContent = 'Resolved by team.';
      }
    } else if (data.type === 'control_message' && data.control === 'request_status') {
      ui.statusRequest.classList.remove('hidden');
      navigator.vibrate?.([250, 120, 250]);
      setTimeout(() => ui.statusRequest.classList.add('hidden'), 30000);
    } else if (data.type === 'event_created' && /^service_/.test(data.event?.kind || '')) {
      ui.messageDetail.textContent = data.event.kind === 'service_arrival' ? 'Arrived at SERVICE.' : 'Departed SERVICE.';
    } else if (data.type === 'session_started') {
      state.pendingPositions.clear();
      state.crewEvents = {}; state.currentEventId = null; saveCrewEvents();
      clearTimeout(state.acknowledgementTimer); ui.statusRequest.classList.add('hidden');
      ui.messageStatus.closest('.last-message')?.classList.remove('team-acknowledged');
      ui.messageStatus.textContent = 'No crew message sent'; ui.messageDetail.textContent = 'Server delivery and Team Acknowledgement appear here.';
    }
  }

  function applyMonitoring(next) {
    state.monitoring = {...state.monitoring, ...next};
    if (!state.monitoring.noise_enabled) {
      state.noiseActive = null;
      ui.noise.textContent = state.microphoneStarted ? 'Ready · disabled by team' : 'Off';
    }
  }

  function reconcileCrewEvents(serverEvents) {
    const server = new Map(serverEvents.map((event) => [event.id, event])); let changed = false;
    Object.values(state.crewEvents).forEach((record) => {
      const remote = server.get(record.event_id);
      if (remote?.acknowledged_ms) handleTeamAck(remote);
      else if (!remote && !record.acknowledged && record.delivered) { record.delivered = false; changed = true; }
    });
    if (changed) saveCrewEvents(); retryCrewEvents();
  }

  function crewLabel(kind) { return kind === 'crew_sos' ? 'SOS' : kind === 'crew_ok' ? 'CREW OK' : 'POSSIBLE INCIDENT'; }
  function triggerCrewEvent(kind, detail) {
    const eventId = newId(kind);
    const record = {event_id: eventId, kind, detail: detail || null, created_ms: Date.now(), delivered: false, acknowledged: false, attempts: 0};
    state.crewEvents[eventId] = record;
    state.currentEventId = eventId;
    saveCrewEvents();
    ui.messageStatus.textContent = `${crewLabel(kind)} · SENDING`;
    ui.messageDetail.textContent = 'Waiting for server delivery confirmation.';
    sendCrewEvent(record);
    setTimeout(() => ui.statusRequest.classList.add('hidden'), 2000);
    if (kind === 'crew_ok') playOkConfirmation();
    navigator.vibrate?.(kind === 'crew_sos' ? [300, 100, 300] : 160);
  }
  function sendCrewEvent(record) {
    record.attempts += 1; record.last_attempt_ms = Date.now(); saveCrewEvents();
    const sent = send({type: 'crew_event', event_id: record.event_id, kind: record.kind, detail: record.detail});
    if (!sent && record.event_id === state.currentEventId) {
      ui.messageStatus.textContent = `${crewLabel(record.kind)} · NOT DELIVERED`;
      ui.messageDetail.textContent = 'Connection unavailable. Retrying automatically.';
    }
  }
  function retryCrewEvents() {
    Object.values(state.crewEvents).filter((item) => !item.delivered).forEach(sendCrewEvent);
  }
  function handleDelivery(data) {
    const record = state.crewEvents[data.event_id];
    if (!record || !data.delivered) return;
    record.delivered = true; record.delivered_ms = data.server_time_ms || Date.now(); saveCrewEvents();
    state.currentEventId = record.event_id;
    ui.messageStatus.textContent = `${crewLabel(record.kind)} · DELIVERED TO SERVER`;
    ui.messageDetail.textContent = record.kind === 'crew_ok' ? 'Waiting for Team Acknowledgement.' : 'Waiting for Team Acknowledgement. Keep official safety communications active.';
  }
  function handleTeamAck(event) {
    if (!event) return;
    const record = state.crewEvents[event.id];
    if (record) { record.acknowledged = true; record.acknowledged_ms = event.acknowledged_ms; saveCrewEvents(); }
    if (event.id === state.currentEventId || record) {
      state.currentEventId = event.id;
      ui.messageStatus.textContent = `${crewLabel(event.kind)} · TEAM ACKNOWLEDGED`;
      ui.messageDetail.textContent = `Team acknowledgement received ${new Date(event.acknowledged_ms).toLocaleTimeString()}.`;
      const panel = ui.messageStatus.closest('.last-message'); panel?.classList.add('team-acknowledged'); clearTimeout(state.acknowledgementTimer);
      state.acknowledgementTimer = setTimeout(() => panel?.classList.remove('team-acknowledged'), 10000);
      navigator.vibrate?.([120, 70, 120]);
    }
  }

  function audioContext() { state.audio ||= new (window.AudioContext || window.webkitAudioContext)(); if (state.audio.state === 'suspended') state.audio.resume(); return state.audio; }
  function playOkConfirmation() {
    try {
      const context = audioContext(); [[660,.13,0],[920,.18,.13]].forEach(([frequency,duration,offset]) => {
        const oscillator = context.createOscillator(); const gain = context.createGain(); oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(.0001,context.currentTime+offset); gain.gain.exponentialRampToValueAtTime(.12,context.currentTime+offset+.012); gain.gain.exponentialRampToValueAtTime(.0001,context.currentTime+offset+duration);
        oscillator.connect(gain).connect(context.destination); oscillator.start(context.currentTime+offset); oscillator.stop(context.currentTime+offset+duration+.02);
      });
    } catch { /* confirmation remains visible and tactile */ }
  }
  function markUndelivered() {
    const record = state.crewEvents[state.currentEventId];
    if (record && !record.delivered) {
      ui.messageStatus.textContent = `${crewLabel(record.kind)} · NOT DELIVERED / RETRYING`;
      ui.messageDetail.textContent = 'The server has not confirmed receipt.';
    }
  }

  function setupHold(button, kind) {
    let timer = null; let fired = false;
    const cancel = () => { clearTimeout(timer); timer = null; button.classList.remove('holding'); };
    button.addEventListener('pointerdown', (event) => {
      event.preventDefault(); fired = false; button.setPointerCapture?.(event.pointerId); button.classList.add('holding');
      timer = setTimeout(() => {
        fired = true; button.classList.remove('holding'); button.classList.add('sent');
        triggerCrewEvent(kind); setTimeout(() => button.classList.remove('sent'), 550);
      }, 400);
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach((name) => button.addEventListener(name, () => { if (!fired) cancel(); else button.classList.remove('holding'); }));
    button.addEventListener('contextmenu', (event) => event.preventDefault());
  }

  function startGps() {
    if (!navigator.geolocation) {
      ui.gpsState.textContent = 'Unsupported'; ui.gpsBarText.textContent = 'NO GPS'; return;
    }
    state.watchId = navigator.geolocation.watchPosition((position) => {
      state.lastPosition = position; state.lastPositionMs = Date.now(); state.gpsFresh = true;
      setLight(ui.gpsLight, 'green'); ui.gpsBarText.textContent = 'GPS LIVE'; ui.gpsState.textContent = 'Active';
      ui.speed.textContent = position.coords.speed == null ? '—' : `${(position.coords.speed * 3.6).toFixed(1)} km/h`;
      ui.heading.textContent = position.coords.heading == null ? '—' : `${Math.round(position.coords.heading)}°`;
      ui.accuracy.textContent = `${position.coords.accuracy.toFixed(1)} m`; ui.lastUpdate.textContent = 'just now';
      transmitPosition(position);
    }, (error) => {
      state.gpsFresh = false; setLight(ui.gpsLight, 'red'); ui.gpsBarText.textContent = 'GPS ERROR';
      ui.gpsState.textContent = error.code === 1 ? 'Permission denied' : 'Unavailable';
      ui.note.textContent = `GPS error: ${error.message}. Edge must have location permission and the page must use HTTPS.`;
    }, {enableHighAccuracy: true, maximumAge: 1000, timeout: 15000});
  }
  function transmitPosition(position) {
    const id = newId('pos');
    const payload = {
      type: 'position', client_id: id, lat: position.coords.latitude, lon: position.coords.longitude,
      accuracy: position.coords.accuracy, speed_mps: position.coords.speed, heading: position.coords.heading,
      altitude: position.coords.altitude, gps_time_ms: position.timestamp, battery_pct: state.batteryPct,
      noise_dbfs: state.noiseDbfs, noise_active: state.noiseActive, accel_g: state.accelG, motion_active: state.motionActive
    };
    if (send(payload)) state.pendingPositions.set(id, Date.now());
  }

  async function setupBattery() {
    if (!navigator.getBattery) { ui.battery.textContent = 'Unsupported'; return; }
    try {
      const battery = await navigator.getBattery();
      const update = () => { state.batteryPct = Math.round(battery.level * 100); ui.battery.textContent = `${state.batteryPct}%${battery.charging ? ' · charging' : ''}`; };
      update(); battery.addEventListener('levelchange', update); battery.addEventListener('chargingchange', update);
    } catch { ui.battery.textContent = 'Unavailable'; }
  }
  async function startMicrophone() {
    if (state.microphoneStarted) { ui.noise.textContent = state.monitoring.noise_enabled ? 'Active' : 'Ready · disabled by team'; return; }
    if (!window.isSecureContext) { ui.noise.textContent = 'HTTPS required'; ui.note.textContent = 'Microphone not active: Edge allows microphone access only on a secure HTTPS page.'; return; }
    if (!navigator.mediaDevices?.getUserMedia) { ui.noise.textContent = 'Browser unsupported'; ui.note.textContent = 'Microphone not active: media access is unavailable in this browser or blocked by company policy.'; return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: false}});
      const context = new (window.AudioContext || window.webkitAudioContext)(); await context.resume(); state.microphoneContext = context; const source = context.createMediaStreamSource(stream); const analyser = context.createAnalyser();
      analyser.fftSize = 1024; source.connect(analyser); const samples = new Float32Array(analyser.fftSize); state.microphoneStarted = true;
      const sample = () => {
        analyser.getFloatTimeDomainData(samples); let sum = 0; for (const value of samples) sum += value * value;
        const rms = Math.sqrt(sum / samples.length); state.noiseDbfs = Math.max(-100, 20 * Math.log10(rms || 0.00001));
        const above = state.noiseDbfs >= state.monitoring.noise_threshold_dbfs;
        if (above && state.noiseAboveSince == null) state.noiseAboveSince = Date.now();
        if (!above) state.noiseAboveSince = null;
        state.noiseActive = state.monitoring.noise_enabled && above && Date.now() - state.noiseAboveSince >= state.monitoring.noise_duration_ms;
        ui.noise.textContent = state.monitoring.noise_enabled ? `${state.noiseDbfs.toFixed(0)} dBFS${state.noiseActive ? ' · ACTIVE' : ''}` : 'Ready · disabled by team';
        requestAnimationFrame(sample);
      };
      sample();
    } catch (error) {
      const labels = {NotAllowedError:'Permission or company policy denied',NotFoundError:'No microphone found',NotReadableError:'Microphone is in use',AbortError:'Audio start failed',SecurityError:'Security policy blocked'};
      const reason = labels[error.name] || error.message || 'Unavailable'; ui.noise.textContent = reason; ui.note.textContent = `Microphone not active: ${reason}. GPS and crew messages continue normally.`;
    }
  }
  async function startMotion() {
    try {
      if (typeof DeviceMotionEvent !== 'undefined' && typeof DeviceMotionEvent.requestPermission === 'function') {
        const permission = await DeviceMotionEvent.requestPermission(); if (permission !== 'granted') throw new Error('permission denied');
      }
      window.addEventListener('devicemotion', (event) => {
        const a = event.accelerationIncludingGravity || event.acceleration;
        if (!a || [a.x, a.y, a.z].some((v) => typeof v !== 'number')) return;
        const g = Math.sqrt(a.x ** 2 + a.y ** 2 + a.z ** 2) / 9.80665;
        state.accelG = g; state.motionActive = Math.abs(g - 1) > 0.18; ui.acceleration.textContent = `${g.toFixed(2)} g${state.motionActive ? ' · ACTIVE' : ''}`;
        if (state.monitoring.incident_enabled && g >= state.monitoring.incident_threshold_g && Date.now() - state.lastIncidentMs >= state.monitoring.incident_cooldown_ms) {
          state.lastIncidentMs = Date.now(); triggerCrewEvent('possible_incident', `Acceleration ${g.toFixed(2)} g`);
        }
      });
      state.motionStarted = true;
    } catch (error) { ui.acceleration.textContent = `Unavailable · ${error.message}`; }
  }
  async function requestWakeLock() {
    if (!state.screenWakeWanted || !navigator.wakeLock) return;
    try { state.wakeLock = await navigator.wakeLock.request('screen'); } catch { /* policy or power-saving mode */ }
  }

  setupHold(ui.sos, 'crew_sos'); setupHold(ui.ok, 'crew_ok');
  ui.settingsOpen.addEventListener('click', () => ui.settings.showModal());
  ui.enableSensors.addEventListener('click', async () => { await startMicrophone(); await startMotion(); });
  ui.wakeEnabled.addEventListener('change', () => { state.screenWakeWanted = ui.wakeEnabled.checked; if (state.screenWakeWanted) requestWakeLock(); else state.wakeLock?.release(); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') requestWakeLock(); });
  setInterval(() => {
    const age = Date.now() - state.lastPositionMs;
    if (state.lastPositionMs) ui.lastUpdate.textContent = age < 1500 ? 'just now' : `${Math.round(age / 1000)} s ago`;
    if (age > 15000) { state.gpsFresh = false; setLight(ui.gpsLight, age > 60000 ? 'red' : 'amber'); ui.gpsBarText.textContent = age > 60000 ? 'GPS STALE' : 'GPS DELAYED'; }
    retryCrewEvents();
  }, 3000);

  startGps(); setupBattery(); requestWakeLock(); connect();
})();
