/* TGR-WRT Vehicle Status V3.1 — single viewer/phone client. */
'use strict';

const $ = (id) => document.getElementById(id);
const qs = (s, root = document) => root.querySelector(s);
const qsa = (s, root = document) => [...root.querySelectorAll(s)];
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, Number(n)));
const esc = (v) => String(v ?? '').replace(/[&<>'"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
const isoNow = () => new Date().toISOString();
const uid = (prefix = 'msg') => `${prefix}-${Date.now()}-${crypto.getRandomValues(new Uint32Array(1))[0].toString(16)}`;
const timeText = (value) => value ? new Date(value).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'}) : '—';
const ageText = (value) => {
  if (!value) return '—';
  const seconds = Math.max(0, (Date.now() - new Date(value).getTime()) / 1000);
  return seconds < 10 ? `${seconds.toFixed(1)} s` : seconds < 60 ? `${Math.round(seconds)} s` : `${Math.floor(seconds / 60)} min`;
};
const headingText = (heading) => {
  if (heading === null || heading === undefined || !Number.isFinite(Number(heading))) return '—';
  const points = ['N','NE','E','SE','S','SW','W','NW'];
  const n = ((Number(heading) % 360) + 360) % 360;
  return `${String(Math.round(n)).padStart(3,'0')}° ${points[Math.round(n / 45) % 8]}`;
};

const pathRole = location.pathname.includes('phone') || location.pathname.includes('tracker') ? 'tracker' : location.pathname.includes('viewer') ? 'viewer' : null;
const state = {
  role: pathRole,
  token: '', ws: null, connected: false, reconnectMs: 700, reconnectTimer: null,
  latest: null, route: [], messages: new Map(), incidents: new Map(), requests: new Map(), events: [],
  settings: null, identity: {preset:'EE', label:'EE', color:'#e30613', textColor:'#fff'},
  serviceCenter: null, serviceState: 'unknown', outstanding: 0, trackerOnline: false,
  map: null, vehicleMarker: null, routeLine: null, serviceCircle: null, serviceLabel: null, incidentLayers: new Map(),
  setServiceMode: false, lastSentId: null, activeRequestId: null, gpsWatch: null, lastGpsSent: null,
  mic: {stream:null, context:null, analyser:null, timer:null, loudSince:null},
  motionHandler: null, lastImpact: 0, audioContext: null, alarmTimer: null, soundsUnlocked: false,
  messageTimers: new Map()
};

const defaults = {
  vehicle:{preset:'EE',customInitials:'CAR'}, service:{enabled:true,radiusM:10,confirmSeconds:10,hysteresisM:5},
  microphone:{enabled:false,thresholdDbfs:-28,durationSeconds:20}, motion:{enabled:false,impactThresholdG:4.5,cooldownSeconds:20},
  sounds:{enabled:true,notificationEnabled:true,alarmEnabled:true,notificationStyle:'chime',alarmStyle:'siren',notificationVolume:.55,alarmVolume:.8}
};

function tokenKey(role) { return `tgrwrt-v31-${role}-token`; }
function getToken(role) {
  const url = new URL(location.href);
  const supplied = url.searchParams.get('token');
  if (supplied) {
    sessionStorage.setItem(tokenKey(role), supplied);
    url.searchParams.delete('token');
    history.replaceState(null, '', url.pathname + (url.search ? url.search : ''));
    return supplied;
  }
  return sessionStorage.getItem(tokenKey(role)) || '';
}

function showLogin() {
  $('login').classList.remove('hidden');
  $('login-role').value = state.role || 'viewer';
  $('login-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const role = $('login-role').value;
    const token = $('login-token').value.trim();
    if (!token) return;
    sessionStorage.setItem(tokenKey(role), token);
    location.href = role === 'tracker' ? '/phone' : '/viewer';
  });
}

async function start() {
  if (!state.role) { showLogin(); return; }
  state.token = getToken(state.role);
  if (!state.token) { showLogin(); return; }
  if (state.role === 'viewer') initViewer(); else initPhone();
  connect();
}

function connect() {
  clearTimeout(state.reconnectTimer);
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const url = `${scheme}//${location.host}/ws?role=${encodeURIComponent(state.role)}&token=${encodeURIComponent(state.token)}`;
  let ws;
  try { ws = new WebSocket(url); } catch { scheduleReconnect(); return; }
  state.ws = ws;
  updateConnection(false);
  ws.addEventListener('open', () => {
    state.connected = true; state.reconnectMs = 700; updateConnection(true); flushQueue();
  });
  ws.addEventListener('message', (event) => {
    try { handleMessage(JSON.parse(event.data)); } catch (error) { console.error('Invalid server message', error); }
  });
  ws.addEventListener('close', (event) => {
    state.connected = false; updateConnection(false);
    if (event.code === 4401) {
      sessionStorage.removeItem(tokenKey(state.role));
      $('login-error').textContent = 'Access token rejected.';
      $('viewer').classList.add('hidden'); $('phone').classList.add('hidden'); showLogin();
      return;
    }
    scheduleReconnect();
  });
  ws.addEventListener('error', () => ws.close());
}

function scheduleReconnect() {
  clearTimeout(state.reconnectTimer);
  state.reconnectTimer = setTimeout(connect, state.reconnectMs);
  state.reconnectMs = Math.min(15000, Math.round(state.reconnectMs * 1.7));
}
function send(payload) {
  if (state.ws?.readyState !== WebSocket.OPEN) return false;
  state.ws.send(JSON.stringify(payload)); return true;
}

function handleMessage(data) {
  switch (data.type) {
    case 'snapshot': applySnapshot(data); break;
    case 'gps': state.latest = data.point; state.route.push(data.point); state.route = state.route.slice(-10000); updateGpsViews(); break;
    case 'presence': state.trackerOnline = Boolean(data.trackerOnline); updateConnection(state.connected); break;
    case 'crew_message': upsertMessage(data.message); state.outstanding = data.outstanding; if (state.role === 'viewer') { renderMessages(); playForMessage(data.message); } break;
    case 'message_receipt': onReceipt(data); break;
    case 'message_acknowledged': upsertMessage(data.message); state.outstanding = data.outstanding; onAcknowledged(data.message); break;
    case 'message_resolved': upsertMessage(data.message); state.outstanding = data.outstanding; renderMessages(); updateAlarmLoop(); break;
    case 'status_request': state.requests.set(data.request.id, data.request); state.activeRequestId = data.request.id; if (state.role === 'tracker') showPhoneMessage('request','TEAM REQUESTS STATUS','Reply with CREW OK or SOS'); break;
    case 'status_request_answered': {
      const req = state.requests.get(data.requestId); if (req) req.answeredAt = isoNow();
      if (state.role === 'viewer') toast('Crew replied to the status request', 'green', 2000);
      break;
    }
    case 'status_request_cleared': state.requests.delete(data.requestId); if (state.activeRequestId === data.requestId) state.activeRequestId = null; break;
    case 'settings_updated': state.settings = data.settings; state.identity = data.identity; applySettingsToForm(); updateMapIdentity(); updateSoundState(); break;
    case 'service_updated': state.serviceCenter = data.center; drawService(); break;
    case 'service_event': state.serviceState = data.state; state.events.push(data.event); if (state.role === 'viewer') { toast(data.event.label,'green',10000); playSound('notification'); } updateGpsViews(); break;
    case 'incident_marker': state.incidents.set(data.incident.id, data.incident); drawIncidents(); break;
    case 'incident_marker_deleted': state.incidents.delete(data.incidentId); drawIncidents(); break;
    case 'sensor_status': if (state.role === 'viewer') updateSensor(data.sensor, data.value); break;
  }
}

function applySnapshot(data) {
  state.latest = data.latest; state.route = data.route || []; state.settings = data.settings || structuredClone(defaults);
  state.identity = data.identity || state.identity; state.serviceCenter = data.serviceCenter; state.serviceState = data.serviceState || 'unknown';
  state.messages = new Map((data.messages || []).map((m) => [m.id,m])); state.incidents = new Map((data.incidents || []).map((m) => [m.id,m]));
  state.requests = new Map((data.requests || []).map((m) => [m.id,m])); state.events = data.events || []; state.outstanding = data.outstanding || 0;
  const active = [...state.requests.values()].find((r) => !r.answeredAt); state.activeRequestId = active?.id || null;
  applySettingsToForm(); updateConnection(state.connected); updateSoundState();
  if (state.role === 'viewer') { initMapIfReady(); updateGpsViews(); drawIncidents(); renderMessages(); }
  else {
    const last = [...state.messages.values()].filter((m) => m.acknowledgedAt).sort((a,b) => new Date(b.acknowledgedAt)-new Date(a.acknowledgedAt))[0];
    if (last) showPhoneAcknowledged(last);
    else if (active) showPhoneMessage('request','TEAM REQUESTS STATUS','Reply with CREW OK or SOS');
    flushQueue();
  }
}

function upsertMessage(message) { if (message?.id) state.messages.set(message.id, message); }

function updateConnection(online) {
  if (state.role === 'viewer') {
    const el = $('viewer-connection'); if (!el) return;
    el.className = `pill ${online ? 'online' : 'offline'}`;
    el.innerHTML = `<i></i>${online ? (state.trackerOnline ? 'Live' : 'Server live / phone offline') : 'Reconnecting'}`;
  } else {
    const el = $('phone-connection'); if (!el) return;
    el.className = `phone-connection ${online ? 'online' : 'offline'}`;
    el.querySelector('strong').textContent = online ? 'CONNECTED' : 'RECONNECTING';
    updateQueueCount();
  }
}

/* ----------------------------- Viewer ----------------------------- */
function initViewer() {
  $('viewer').classList.remove('hidden');
  $('open-settings').onclick = openSettings;
  $('enable-sound').onclick = enableSounds;
  $('request-status').onclick = () => send({type:'request_status',id:uid('request')});
  $('locate-vehicle').onclick = locateVehicle;
  $('set-service').onclick = () => { state.setServiceMode = true; toast('Click the map to set the service centre','orange',6000); };
  $('clear-service').onclick = () => send({type:'clear_service'});
  $('new-session').onclick = () => { if (confirm('Start a new route session? Active messages and incident markers will remain.')) send({type:'new_session'}); };
  $('open-events').onclick = openEvents;
  $('export-csv').onclick = exportCsv; $('export-gpx').onclick = exportGpx;
  $('events-dialog').addEventListener('click', (e) => { if (e.target.classList.contains('close')) $('events-dialog').close(); });
  setInterval(() => updateGpsViews(), 1000);
  waitForLeaflet();
}
function waitForLeaflet() { if (window.L) initMapIfReady(); else setTimeout(waitForLeaflet,80); }
async function initMapIfReady() {
  if (state.map || !window.L || !$('map')) return;
  state.map = L.map('map', {zoomControl:true}).setView([64.5,26],5);
  let key = '';
  try { key = (await fetch('/config',{cache:'no-store'}).then(r=>r.json())).maptilerKey || ''; } catch {}
  const tileUrl = key ? `https://api.maptiler.com/maps/streets-v2/{z}/{x}/{y}.png?key=${encodeURIComponent(key)}` : 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
  L.tileLayer(tileUrl, {maxZoom:20, attribution:key?'© MapTiler © OpenStreetMap contributors':'© OpenStreetMap contributors'}).addTo(state.map);
  state.routeLine = L.polyline([], {color:'#d80b17',weight:3,opacity:.8}).addTo(state.map);
  state.map.on('click', (event) => { if (state.setServiceMode) { state.setServiceMode=false; send({type:'set_service',lat:event.latlng.lat,lng:event.latlng.lng}); } });
  updateGpsViews(); drawService(); drawIncidents();
}
function vehicleIcon(point) {
  const h = Number(point?.heading || 0);
  return L.divIcon({className:'',iconSize:[44,44],iconAnchor:[22,22],html:`<div class="vehicle-icon" style="--marker-color:${esc(state.identity.color)};--marker-text:${esc(state.identity.textColor)}"><i class="vehicle-arrow" style="transform:rotate(${h}deg)"></i><div class="vehicle-circle">${esc(state.identity.label)}</div></div>`});
}
function updateMapIdentity() { if (state.vehicleMarker) state.vehicleMarker.setIcon(vehicleIcon(state.latest)); $('vehicle-identity') && ($('vehicle-identity').textContent=state.identity.label); }
function updateGpsViews() {
  const p = state.latest;
  if (state.role === 'viewer') {
    $('vehicle-identity').textContent = state.identity.label;
    $('vehicle-speed').textContent = p ? `${Math.round(p.speedKph || 0)} km/h` : '—';
    $('vehicle-heading').textContent = p ? headingText(p.heading) : '—';
    $('vehicle-gps').textContent = p ? `±${Math.round(p.accuracy || 0)} m` : '—';
    $('vehicle-update').textContent = p ? ageText(p.receivedAt || p.timestamp) : '—';
    $('vehicle-state').textContent = !p ? 'Waiting' : (p.speedKph || 0) > 5 ? 'Moving' : 'Stopped';
    $('vehicle-service').textContent = !state.serviceCenter ? 'Not set' : state.serviceState === 'inside' ? 'Inside' : state.serviceState === 'outside' ? 'Outside' : 'Checking';
  }
  if (!state.map || !p) return;
  const latlng = [p.lat,p.lng];
  if (!state.vehicleMarker) { state.vehicleMarker=L.marker(latlng,{icon:vehicleIcon(p),zIndexOffset:1000}).addTo(state.map); state.map.setView(latlng,16); }
  else { state.vehicleMarker.setLatLng(latlng).setIcon(vehicleIcon(p)); }
  state.routeLine?.setLatLngs(state.route.map((r)=>[r.lat,r.lng]));
  drawService();
}
function locateVehicle() { if (state.map && state.latest) state.map.setView([state.latest.lat,state.latest.lng],Math.max(state.map.getZoom(),16),{animate:true}); }
function drawService() {
  if (!state.map) return;
  if (state.serviceCircle) state.serviceCircle.remove(); if (state.serviceLabel) state.serviceLabel.remove();
  state.serviceCircle=state.serviceLabel=null; if (!state.serviceCenter) return;
  const radius = Number(state.settings?.service?.radiusM || 10);
  const c = [state.serviceCenter.lat,state.serviceCenter.lng];
  state.serviceCircle=L.circle(c,{radius,color:'#16a45b',weight:2,fillColor:'#37c879',fillOpacity:.20}).addTo(state.map);
  state.serviceLabel=L.marker(c,{interactive:false,icon:L.divIcon({className:'service-label',html:'SERVICE',iconSize:[60,16],iconAnchor:[30,22]})}).addTo(state.map);
}
function drawIncidents() {
  if (!state.map) return;
  for (const layer of state.incidentLayers.values()) layer.remove(); state.incidentLayers.clear();
  for (const incident of state.incidents.values()) {
    const p=incident.position; if (!p?.lat || !p?.lng) continue;
    const cls=incident.incidentType==='sos'?'sos':'';
    const icon=L.divIcon({className:'',html:`<div class="incident-dot ${cls}"></div>`,iconSize:[22,22],iconAnchor:[11,22]});
    const marker=L.marker([p.lat,p.lng],{icon,zIndexOffset:900}).addTo(state.map);
    marker.bindPopup(`<div class="incident-popup"><strong>${esc(incident.label)}</strong><br><small>${esc(new Date(incident.createdAt).toLocaleString())}</small><br><span>${Number(p.lat).toFixed(6)}, ${Number(p.lng).toFixed(6)}</span><br><button onclick="window.deleteIncidentMarker('${esc(incident.id)}')">Delete marker</button><p><small>Deleting this marker does not acknowledge or resolve the alarm.</small></p></div>`);
    state.incidentLayers.set(incident.id,marker);
  }
}
window.deleteIncidentMarker=(id)=>{ if(confirm('Delete only this incident-location marker? The alarm and event history will remain.')) send({type:'delete_incident_marker',incidentId:id}); };
function renderMessages() {
  if (state.role !== 'viewer') return;
  const messages=[...state.messages.values()].sort((a,b)=>new Date(b.createdAt)-new Date(a.createdAt));
  const outstanding=messages.filter((m)=>m.requiresAcknowledgement&&!m.acknowledgedAt);
  state.outstanding=outstanding.length;
  $('unack-count').textContent=`Unacknowledged ${state.outstanding}`; $('side-count').textContent=String(state.outstanding);
  $('unack-count').classList.toggle('urgent',outstanding.some((m)=>m.messageType==='sos'||m.messageType==='incident'));
  const active=messages.filter((m)=>!m.resolvedAt && (!m.acknowledgedAt || m.messageType==='sos'||m.messageType==='incident'));
  $('active-messages').innerHTML=active.length?active.map(messageCard).join(''):'<p class="empty">No outstanding messages</p>';
  const major=active.filter((m)=>!m.acknowledgedAt).slice(0,3);
  $('alert-stack').innerHTML=major.map((m)=>alertCard(m)).join('');
  qsa('[data-ack]').forEach((b)=>b.onclick=()=>send({type:'acknowledge_message',messageId:b.dataset.ack}));
  qsa('[data-resolve]').forEach((b)=>b.onclick=()=>send({type:'resolve_message',messageId:b.dataset.resolve}));
  qsa('[data-locate]').forEach((b)=>b.onclick=()=>locateMessage(b.dataset.locate));
  updateAlarmLoop();
}
function messageCard(m) {
  const kind=esc(m.messageType), ack=m.acknowledgedAt?'Team acknowledged':'Needs Team Acknowledgement';
  return `<article class="message-item ${kind} ${m.acknowledgedAt?'':'unack'}"><header><span>${esc(m.vehicle?.label||state.identity.label)} | ${esc(m.label)}</span><time>${timeText(m.createdAt)}</time></header><small>${ack}${m.resolvedAt?' · Resolved':''}</small><div class="actions">${!m.acknowledgedAt?`<button data-ack="${esc(m.id)}" class="primary">Team acknowledge</button>`:''}${m.position?`<button data-locate="${esc(m.id)}">Locate</button>`:''}${m.acknowledgedAt&&['sos','incident'].includes(m.messageType)&&!m.resolvedAt?`<button data-resolve="${esc(m.id)}">Resolve</button>`:''}</div></article>`;
}
function alertCard(m) {
  const ok=m.messageType==='crew_ok'; return `<article class="map-alert ${ok?'ok':''} ${m.messageType} ${m.acknowledgedAt?'':'unack'}"><header><span>${esc(m.vehicle?.label||state.identity.label)} | ${esc(m.label)}</span><time>${timeText(m.createdAt)}</time></header><p>Team Acknowledgement required</p><button data-ack="${esc(m.id)}">Team acknowledge</button></article>`;
}
function locateMessage(id) { const p=state.messages.get(id)?.position; if(p&&state.map) state.map.setView([p.lat,p.lng],17,{animate:true}); }
function playForMessage(m) { if(m.messageType==='crew_ok') playSound('notification'); else playSound('alarm'); }
function onAcknowledged(message) {
  if (state.role==='tracker') showPhoneAcknowledged(message);
  else { toast(`Team acknowledged ${message.label}`,'green',4000); playSound('notification'); renderMessages(); }
}
function openEvents() {
  $('event-list').innerHTML=state.events.length?[...state.events].reverse().map((e)=>`<div class="event-row"><time>${esc(new Date(e.createdAt).toLocaleString())}</time><strong>${esc(e.label)}</strong></div>`).join(''):'<p class="empty">No events in this session.</p>';
  $('events-dialog').showModal();
}
function toast(text,tone='green',duration=5000) { if(state.role!=='viewer')return; const el=document.createElement('div'); el.className=`toast ${tone==='orange'?'orange':''}`; el.textContent=text; $('toast-stack').append(el); setTimeout(()=>el.remove(),duration); }

/* ------------------------------ Phone ----------------------------- */
function initPhone() {
  $('phone').classList.remove('hidden');
  setupHoldButton($('sos-button'),'sos'); setupHoldButton($('ok-button'),'crew_ok');
  $('phone-settings').onclick=openSettings;
  setInterval(()=>{ $('phone-last-update').textContent=state.lastGpsSent?ageText(state.lastGpsSent):'—'; },1000);
  startGps();
}
function setupHoldButton(button,kind) {
  let timer=null, completed=false;
  const cancel=()=>{clearTimeout(timer);timer=null;button.classList.remove('holding');};
  const begin=(event)=>{event.preventDefault();completed=false;cancel();button.classList.add('holding');timer=setTimeout(()=>{completed=true;button.classList.remove('holding');button.classList.add('sent');setTimeout(()=>button.classList.remove('sent'),280);sendCrew(kind);},400);};
  button.addEventListener('pointerdown',begin); button.addEventListener('pointerup',cancel); button.addEventListener('pointercancel',cancel); button.addEventListener('pointerleave',(e)=>{if(e.buttons)cancel();});
  button.addEventListener('contextmenu',(e)=>e.preventDefault());
}
function queueKey(){return'tgrwrt-v31-outbox';}
function readQueue(){try{return JSON.parse(localStorage.getItem(queueKey())||'[]').filter((x)=>x&&x.id);}catch{return[];}}
function writeQueue(items){localStorage.setItem(queueKey(),JSON.stringify(items.slice(-50)));updateQueueCount();}
function updateQueueCount(){if($('phone-queue'))$('phone-queue').textContent=`${readQueue().length} queued`;}
function sendCrew(kind) {
  unlockAudio(); if(kind==='crew_ok') playConfirmation();
  const id=uid(kind), payload={type:'crew_message',id,messageType:kind,createdAt:isoNow(),position:state.latest,requestId:state.activeRequestId};
  state.lastSentId=id; const queue=readQueue();queue.push(payload);writeQueue(queue);
  showPhoneMessage('sending',kind==='sos'?'SENDING SOS…':'SENDING CREW OK…','Waiting for server receipt'); flushQueue();
}
function flushQueue(){if(!state.connected)return;for(const item of readQueue())send(item);}
function onReceipt(data){
  const queued=readQueue(), sent=queued.find((x)=>x.id===data.messageId);
  writeQueue(queued.filter((x)=>x.id!==data.messageId));
  if(state.role==='tracker'&&data.messageId===state.lastSentId){
    const m=state.messages.get(data.messageId), kind=sent?.messageType||m?.messageType;
    showPhoneMessage('delivered',kind==='sos'?'SOS DELIVERED':'CREW OK DELIVERED','Waiting for Team Acknowledgement');
  }
}
function showPhoneMessage(tone,title,subtitle){const el=$('phone-message');if(!el)return;el.className=`phone-message ${tone}`;el.innerHTML=`<strong>${esc(title)}</strong><span>${esc(subtitle)}</span>`;}
function showPhoneAcknowledged(message){
  state.lastSentId=message.id;showPhoneMessage('acknowledged','TEAM ACKNOWLEDGED',`${message.label} · ${timeText(message.acknowledgedAt)}`);
  clearTimeout(state.messageTimers.get('phone-ack'));state.messageTimers.set('phone-ack',setTimeout(()=>showPhoneMessage('idle','Ready','Last Team Acknowledgement received'),10000));
}
function startGps(){
  if(!navigator.geolocation){$('phone-gps-state').textContent='Unavailable';$('phone-diagnostic').textContent='This browser does not expose geolocation.';return;}
  if(state.gpsWatch!==null)return;$('phone-gps-state').textContent='Requesting permission';
  state.gpsWatch=navigator.geolocation.watchPosition((pos)=>{
    const c=pos.coords;const p={type:'gps',lat:c.latitude,lng:c.longitude,accuracy:c.accuracy,speedKph:Number.isFinite(c.speed)?c.speed*3.6:0,heading:Number.isFinite(c.heading)?c.heading:null,timestamp:new Date(pos.timestamp).toISOString()};
    state.latest={...p,receivedAt:isoNow()};state.lastGpsSent=isoNow();$('phone-gps-state').textContent=`Active ±${Math.round(c.accuracy)} m`;if(state.connected)send(p);
  },(error)=>{$('phone-gps-state').textContent='GPS error';$('phone-diagnostic').textContent=`GPS ${error.code}: ${error.message}`;},{enableHighAccuracy:true,maximumAge:1000,timeout:15000});
}

/* ----------------------------- Settings --------------------------- */
function openSettings(){applySettingsToForm();$('settings-dialog').showModal();}
function settingsValueFromForm(){
  return {vehicle:{preset:$('identity-preset').value,customInitials:$('custom-initials').value.toUpperCase().replace(/[^A-Z0-9]/g,'').slice(0,3)||'CAR'},service:{enabled:$('service-enabled').checked,radiusM:Number($('service-radius').value),confirmSeconds:Number($('service-confirm').value),hysteresisM:Number(state.settings?.service?.hysteresisM||5)},microphone:{enabled:$('mic-enabled').checked,thresholdDbfs:Number($('mic-threshold').value),durationSeconds:Number($('mic-duration').value)},motion:{enabled:$('motion-enabled').checked,impactThresholdG:Number($('impact-threshold').value),cooldownSeconds:Number(state.settings?.motion?.cooldownSeconds||20)},sounds:{enabled:$('sounds-enabled').checked,notificationEnabled:$('notification-enabled').checked,alarmEnabled:$('alarm-enabled').checked,notificationStyle:$('notification-style').value,alarmStyle:$('alarm-style').value,notificationVolume:Number($('notification-volume').value),alarmVolume:Number($('alarm-volume').value)}};
}
function applySettingsToForm(){
  const s=state.settings||defaults;$('identity-preset').value=s.vehicle.preset;$('custom-initials').value=s.vehicle.customInitials;$('service-enabled').checked=s.service.enabled;$('service-radius').value=s.service.radiusM;$('service-confirm').value=s.service.confirmSeconds;$('mic-enabled').checked=s.microphone.enabled;$('mic-threshold').value=s.microphone.thresholdDbfs;$('mic-duration').value=s.microphone.durationSeconds;$('motion-enabled').checked=s.motion.enabled;$('impact-threshold').value=s.motion.impactThresholdG;$('sounds-enabled').checked=s.sounds.enabled;$('notification-enabled').checked=s.sounds.notificationEnabled;$('notification-style').value=s.sounds.notificationStyle;$('notification-volume').value=s.sounds.notificationVolume;$('alarm-enabled').checked=s.sounds.alarmEnabled;$('alarm-style').value=s.sounds.alarmStyle;$('alarm-volume').value=s.sounds.alarmVolume;updateIdentityPreview();
  const viewerOnly=state.role!=='viewer';$('identity-settings').classList.toggle('hidden',viewerOnly);$('service-settings').classList.toggle('hidden',viewerOnly);
}
function updateIdentityPreview(){const palette={EE:['#e30613','#fff'],OS:['#00a9df','#fff'],SP:['#7337a6','#fff'],TK:['#00a94f','#fff'],OI:['#f5bd00','#111'],KR:['#111','#fff'],CUSTOM:['#70757d','#fff']};const p=$('identity-preset').value,[bg,fg]=palette[p];const el=$('identity-preview');el.textContent=p==='CUSTOM'?($('custom-initials').value||'CAR').slice(0,3).toUpperCase():p;el.style.background=bg;el.style.color=fg;}
function bindSettings(){
  $('settings-form').addEventListener('submit',(event)=>{event.preventDefault();const next=settingsValueFromForm();if(state.role==='viewer')send({type:'update_settings',settings:next});else{state.settings={...(state.settings||defaults),microphone:next.microphone,motion:next.motion,sounds:next.sounds};localStorage.setItem('tgrwrt-v31-phone-settings',JSON.stringify({microphone:next.microphone,motion:next.motion}));}updateSoundState();$('settings-dialog').close();});
  $('settings-dialog').addEventListener('click',(e)=>{if(e.target.classList.contains('close'))$('settings-dialog').close();});
  $('identity-preset').onchange=updateIdentityPreview;$('custom-initials').oninput=updateIdentityPreview;
  $('enable-mic').onclick=enableMicrophone;$('stop-mic').onclick=stopMicrophone;$('enable-motion').onclick=enableMotion;
  // Important V3.1 fix: tests read the live form value, not the last-saved settings object.
  $('test-notification').onclick=()=>{unlockAudio();playSound('notification',settingsValueFromForm().sounds);};
  $('test-alarm').onclick=()=>{unlockAudio();playSound('alarm',settingsValueFromForm().sounds,true);};
}

/* ------------------------- Microphone/motion ----------------------- */
async function enableMicrophone(){
  const out=$('mic-diagnostics');out.textContent='Checking browser and policy…';
  if(!window.isSecureContext){out.textContent='Blocked: microphone requires HTTPS (or localhost).';return;}
  if(!navigator.mediaDevices?.getUserMedia){out.textContent='Unsupported: navigator.mediaDevices.getUserMedia is unavailable in this Edge build/policy.';return;}
  let permission='unknown';try{permission=(await navigator.permissions.query({name:'microphone'})).state;}catch{}
  try{
    stopMicrophone();
    const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false},video:false});
    const AudioCtx=window.AudioContext||window.webkitAudioContext;const ctx=new AudioCtx();await ctx.resume();
    const source=ctx.createMediaStreamSource(stream),analyser=ctx.createAnalyser();analyser.fftSize=2048;analyser.smoothingTimeConstant=.75;source.connect(analyser);
    state.mic={stream,context:ctx,analyser,timer:null,loudSince:null};const samples=new Float32Array(analyser.fftSize);
    state.mic.timer=setInterval(()=>{analyser.getFloatTimeDomainData(samples);let sum=0;for(const v of samples)sum+=v*v;const rms=Math.sqrt(sum/samples.length);const db=Math.max(-100,20*Math.log10(rms||1e-5));const pct=clamp((db+70)/69*100,0,100);$('mic-meter').style.width=`${pct}%`;out.textContent=`Active · ${db.toFixed(1)} dBFS\nPermission: ${permission}\nAudio is processed locally and is not recorded.`;const cfg=settingsValueFromForm().microphone;if(db>=cfg.thresholdDbfs){state.mic.loudSince??=Date.now();if(Date.now()-state.mic.loudSince>=cfg.durationSeconds*1000)send({type:'sensor_status',sensor:'microphone',state:'high',dbfs:Number(db.toFixed(1))});}else{state.mic.loudSince=null;send({type:'sensor_status',sensor:'microphone',state:'low',dbfs:Number(db.toFixed(1))});}},250);
  }catch(error){
    const reasons={NotAllowedError:'Permission denied or blocked by company policy. In Edge: site info → Permissions → Microphone, then reload.',NotFoundError:'No microphone input device is available.',NotReadableError:'Microphone is busy, disabled by Android, or blocked by device policy.',SecurityError:'Browser/device security policy blocked microphone access.',AbortError:'Microphone start was interrupted. Reload and try again.',OverconstrainedError:'The requested audio constraints are not available.'};
    out.textContent=`${error.name||'Microphone error'}: ${reasons[error.name]||error.message||'Unknown failure'}\nSecure context: ${window.isSecureContext}\nMediaDevices: ${Boolean(navigator.mediaDevices)}`;
    send({type:'sensor_status',sensor:'microphone',state:'error',error:error.name||'Error'});
  }
}
function stopMicrophone(){const m=state.mic;if(m.timer)clearInterval(m.timer);m.stream?.getTracks().forEach((t)=>t.stop());m.context?.close?.();state.mic={stream:null,context:null,analyser:null,timer:null,loudSince:null};if($('mic-meter'))$('mic-meter').style.width='0';}
async function enableMotion(){
  const out=$('motion-diagnostics');try{if(typeof DeviceMotionEvent==='undefined')throw new Error('DeviceMotionEvent is unavailable in this browser/policy.');if(typeof DeviceMotionEvent.requestPermission==='function'){const result=await DeviceMotionEvent.requestPermission();if(result!=='granted')throw new Error('Motion permission was not granted.');}if(state.motionHandler)window.removeEventListener('devicemotion',state.motionHandler);state.motionHandler=(event)=>{const a=event.accelerationIncludingGravity;if(!a)return;const g=Math.sqrt((a.x||0)**2+(a.y||0)**2+(a.z||0)**2)/9.80665;out.textContent=`Active · ${g.toFixed(2)} g`;const cfg=settingsValueFromForm().motion;if(cfg.enabled&&g>=cfg.impactThresholdG&&Date.now()-state.lastImpact>(cfg.cooldownSeconds||20)*1000){state.lastImpact=Date.now();send({type:'incident_event',id:uid('impact'),createdAt:isoNow(),position:state.latest,details:{peakG:Number(g.toFixed(2))}});}};window.addEventListener('devicemotion',state.motionHandler,{passive:true});out.textContent='Active · waiting for motion data';send({type:'sensor_status',sensor:'motion',state:'active'});}catch(error){out.textContent=`Motion unavailable: ${error.message}`;send({type:'sensor_status',sensor:'motion',state:'error',error:error.message});}}
function updateSensor(sensor,value){if(sensor==='battery'&&value?.level!==undefined){$('battery-row').classList.remove('hidden');$('vehicle-battery').textContent=`${Math.round(value.level*100)}%${value.charging?' charging':''}`;}}

/* ------------------------------- Audio ---------------------------- */
function unlockAudio(){const Ctx=window.AudioContext||window.webkitAudioContext;if(!state.audioContext&&Ctx)state.audioContext=new Ctx();state.audioContext?.resume?.();state.soundsUnlocked=Boolean(state.audioContext);updateSoundState();}
function enableSounds(){unlockAudio();if(state.settings)state.settings.sounds.enabled=true;updateSoundState();playSound('notification');}
function tone(ctx,freq,start,duration,volume,type='sine'){const o=ctx.createOscillator(),g=ctx.createGain();o.type=type;o.frequency.setValueAtTime(freq,start);g.gain.setValueAtTime(.0001,start);g.gain.exponentialRampToValueAtTime(Math.max(.0002,volume),start+.012);g.gain.exponentialRampToValueAtTime(.0001,start+duration);o.connect(g).connect(ctx.destination);o.start(start);o.stop(start+duration+.02);}
function playSound(kind,override=null,force=false){
  const s=override||state.settings?.sounds||defaults.sounds;if(!s.enabled&&!force)return;if(kind==='notification'&&!s.notificationEnabled&&!force)return;if(kind==='alarm'&&!s.alarmEnabled&&!force)return;unlockAudio();const ctx=state.audioContext;if(!ctx)return;const now=ctx.currentTime+.01;
  if(kind==='notification'){const v=clamp(s.notificationVolume,0,1)*.16;switch(s.notificationStyle){case'ping':tone(ctx,880,now,.18,v,'sine');break;case'soft':tone(ctx,523,now,.16,v*.7,'sine');tone(ctx,659,now+.10,.22,v*.65,'sine');break;default:tone(ctx,660,now,.16,v,'sine');tone(ctx,880,now+.13,.24,v,'sine');}}
  else{const v=clamp(s.alarmVolume,0,1)*.18;switch(s.alarmStyle){case'pulse':for(let i=0;i<4;i++)tone(ctx,760,now+i*.18,.12,v,'square');break;case'bell':tone(ctx,988,now,.42,v,'sine');tone(ctx,494,now,.55,v*.75,'sine');break;default:tone(ctx,620,now,.35,v,'sawtooth');tone(ctx,930,now+.36,.35,v,'sawtooth');}}
}
function playConfirmation(){playSound('notification',{...defaults.sounds,enabled:true,notificationEnabled:true,notificationStyle:'soft',notificationVolume:.5},true);}
function updateSoundState(){if(state.role!=='viewer'||!$('sound-state'))return;const s=state.settings?.sounds||defaults.sounds;const enabled=s.enabled&&s.alarmEnabled&&state.soundsUnlocked;$('sound-state').textContent=enabled?'Sound ready':'Sound disabled';$('sound-state').className=`pill ${enabled?'online':'warning'}`;$('enable-sound').textContent=enabled?'Sound enabled':'Enable sound';}
function updateAlarmLoop(){if(state.role!=='viewer')return;const active=[...state.messages.values()].some((m)=>!m.acknowledgedAt&&!m.resolvedAt&&['sos','incident'].includes(m.messageType));if(active&&!state.alarmTimer){playSound('alarm');state.alarmTimer=setInterval(()=>playSound('alarm'),1800);}else if(!active&&state.alarmTimer){clearInterval(state.alarmTimer);state.alarmTimer=null;}}

/* ------------------------------- Export --------------------------- */
function download(name,text,type){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
function exportCsv(){const rows=['timestamp,latitude,longitude,speed_kph,heading,accuracy_m',...state.route.map((p)=>[p.timestamp,p.lat,p.lng,p.speedKph??'',p.heading??'',p.accuracy??''].join(','))];download('vehicle-route.csv',rows.join('\n'),'text/csv');}
function exportGpx(){const pts=state.route.map((p)=>`<trkpt lat="${p.lat}" lon="${p.lng}"><time>${esc(p.timestamp)}</time><speed>${((p.speedKph||0)/3.6).toFixed(3)}</speed></trkpt>`).join('');download('vehicle-route.gpx',`<?xml version="1.0"?><gpx version="1.1" creator="TGR-WRT Vehicle Status"><trk><name>Vehicle route</name><trkseg>${pts}</trkseg></trk></gpx>`,'application/gpx+xml');}

bindSettings();
window.addEventListener('beforeunload',stopMicrophone);
window.addEventListener('online',()=>state.ws?.readyState!==WebSocket.OPEN&&connect());
start();
