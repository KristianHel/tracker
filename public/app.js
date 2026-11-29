'use strict';

const $ = (id) => document.getElementById(id);
const APP = {
  version: '3.1.1', role: 'viewer', token: '', ws: null, reconnectTimer: null,
  reconnectDelay: 1000, connected: false, state: null, config: null,
  map: null, vehicleMarker: null, routeLine: null, serviceCircle: null, serviceLabel: null,
  incidentMarkers: new Map(), selectingService: false, muted: false, lastAlertSound: null,
  watchId: null, latestPosition: null, lastTelemetrySent: 0, battery: null,
  micStream: null, micContext: null, micAnalyser: null, micTimer: null, noiseLevel: null,
  noiseAboveSince: 0, engineActive: false,
  motionHandler: null, motionLastIncident: 0, serviceState: null, serviceCandidateAt: 0,
  localSettings: {}, holdTimers: new Map(), freshnessTimer: null,
};

const DEFAULTS = {
  staleSeconds: 15, offlineSeconds: 45, serviceDiameter: 20, serviceConfirmSeconds: 5,
  serviceHysteresis: 5, noiseThreshold: 70, noiseSeconds: 20, impactThreshold: 3.2,
  impactFilterMs: 1200, notificationSound: 'double', alarmSound: 'urgent', soundEnabled: true,
  microphoneEnabled: false, motionEnabled: false,
};
const VEHICLES = [
  {preset:'EE',initials:'EE',color:'#ef1b24'}, {preset:'OS',initials:'OS',color:'#05afe0'},
  {preset:'SP',initials:'SP',color:'#7434a7'}, {preset:'TK',initials:'TK',color:'#06ac4e'},
  {preset:'OI',initials:'OI',color:'#f4b713'}, {preset:'KR',initials:'KR',color:'#050505'},
  {preset:'CUSTOM',initials:'CAR',color:'#747980'},
];

function formatTime(ts) {
  if (!ts) return '--';
  return new Date(ts).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
}
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
}
function compass(deg) {
  if (deg === null || deg === undefined || Number.isNaN(Number(deg))) return '--';
  return ['N','NE','E','SE','S','SW','W','NW'][Math.round(Number(deg) / 45) % 8];
}
function metersBetween(a, b) {
  const R=6371000, dLat=(b.lat-a.lat)*Math.PI/180, dLon=(b.lon-a.lon)*Math.PI/180;
  const x=Math.sin(dLat/2)**2+Math.cos(a.lat*Math.PI/180)*Math.cos(b.lat*Math.PI/180)*Math.sin(dLon/2)**2;
  return 2*R*Math.atan2(Math.sqrt(x),Math.sqrt(1-x));
}
function localStoreKey(name) { return `tgr-wrt-v31-${name}`; }
function loadLocalSettings() {
  try { APP.localSettings = {...DEFAULTS, ...JSON.parse(localStorage.getItem(localStoreKey('settings')) || '{}')}; }
  catch { APP.localSettings = {...DEFAULTS}; }
}
function saveLocalSettings() { localStorage.setItem(localStoreKey('settings'), JSON.stringify(APP.localSettings)); }

async function boot() {
  loadLocalSettings();
  try { APP.config = await fetch('/config', {cache:'no-store'}).then(r => r.json()); }
  catch { APP.config = {maptilerKey:'', mapProvider:'osm'}; }
  const roleButtons = document.querySelectorAll('.role');
  roleButtons.forEach(button => button.addEventListener('click', () => {
    APP.role = button.dataset.role;
    roleButtons.forEach(b => b.classList.toggle('active', b === button));
    $('tokenInput').value = localStorage.getItem(localStoreKey(`${APP.role}-token`)) || '';
  }));
  APP.role = localStorage.getItem(localStoreKey('role')) || 'viewer';
  const selected = document.querySelector(`.role[data-role="${APP.role}"]`) || roleButtons[0];
  selected.click();
  $('connectButton').addEventListener('click', login);
  $('tokenInput').addEventListener('keydown', e => { if (e.key === 'Enter') login(); });
  configureCommonActions();
}

function login() {
  const token = $('tokenInput').value.trim();
  if (!token) { $('loginError').textContent = 'Enter the access token.'; return; }
  APP.token = token;
  localStorage.setItem(localStoreKey('role'), APP.role);
  localStorage.setItem(localStoreKey(`${APP.role}-token`), token);
  $('loginError').textContent = '';
  $('login').classList.add('hidden');
  if (APP.role === 'viewer') {
    $('viewerApp').classList.remove('hidden');
    initViewer();
  } else {
    $('trackerApp').classList.remove('hidden');
    initTracker();
  }
  connectWebSocket();
}

function connectWebSocket() {
  clearTimeout(APP.reconnectTimer);
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  APP.ws = new WebSocket(`${scheme}//${location.host}/ws?role=${encodeURIComponent(APP.role)}&token=${encodeURIComponent(APP.token)}`);
  APP.ws.addEventListener('open', () => {
    APP.connected = true; APP.reconnectDelay = 1000; updateConnectionUi();
  });
  APP.ws.addEventListener('message', event => {
    try { handleServerMessage(JSON.parse(event.data)); } catch (error) { console.error(error); }
  });
  APP.ws.addEventListener('close', event => {
    APP.connected = false; updateConnectionUi();
    if (event.code === 4401) {
      $('loginError').textContent = 'Access denied. Check the selected interface and token.';
      $('login').classList.remove('hidden'); $('viewerApp').classList.add('hidden'); $('trackerApp').classList.add('hidden');
      return;
    }
    APP.reconnectTimer = setTimeout(connectWebSocket, APP.reconnectDelay);
    APP.reconnectDelay = Math.min(APP.reconnectDelay * 1.7, 15000);
  });
}
function send(payload) {
  if (!APP.ws || APP.ws.readyState !== WebSocket.OPEN) return false;
  APP.ws.send(JSON.stringify(payload)); return true;
}
function updateConnectionUi() {
  if (APP.role === 'viewer') {
    const el=$('viewerConnection'); el.className=`connection-pill ${APP.connected?'online':'offline'}`; el.innerHTML=`<i></i> ${APP.connected?'LIVE':'OFFLINE'}`;
  } else {
    const el=$('trackerConnection'); el.className=`tracker-connection ${APP.connected?'online':'offline'}`; el.innerHTML=`<i></i><strong>${APP.connected?'CONNECTED':'RECONNECTING'}</strong>`;
    $('phoneServer').textContent = APP.connected ? 'CONNECTED' : 'RECONNECTING';
  }
}

function handleServerMessage(message) {
  switch (message.type) {
    case 'snapshot': APP.state = message.state; applySnapshot(); break;
    case 'telemetry':
      if (!APP.state) APP.state={}; APP.state.telemetry=message.telemetry; updateTelemetry(message.telemetry); break;
    case 'connections':
      if (APP.state) APP.state.connections=message.connections; updateConnectionUi(); break;
    case 'crew_message':
      if (APP.role === 'viewer') receiveCrewMessage(message.message, message.incident); break;
    case 'server_receipt':
      if (APP.role === 'tracker') showTrackerReceipt(message); break;
    case 'team_ack':
      receiveTeamAcknowledgement(message.message); break;
    case 'status_request':
      if (APP.state) APP.state.statusRequest=message.request; showStatusRequest(); break;
    case 'status_answered':
      setTimeout(() => { $('statusRequestCard').classList.add('hidden'); $('phoneStatusRequest').classList.add('hidden'); }, message.hideAfterMs || 2000); break;
    case 'service_event':
      if (APP.role === 'viewer') { showToast(message.event?.label || 'SERVICE STATUS CHANGED'); playSound(APP.localSettings.notificationSound, 'notification'); }
      break;
    case 'incident_deleted':
      removeIncidentMarker(message.id); break;
    case 'error': console.warn(message.message); break;
  }
}
function applySnapshot() {
  if (!APP.state) return;
  if (APP.state.settings) APP.localSettings = {...APP.localSettings, ...APP.state.settings};
  if (APP.role === 'viewer') {
    updateMapState(); renderMessages(); renderEvents(); updateVehicleIdentity(); showStatusRequest();
  } else {
    if (APP.state.statusRequest?.active) showStatusRequest();
    restoreTrackerMessage();
    restartSensorsForSettings();
  }
  if (APP.state.telemetry) updateTelemetry(APP.state.telemetry);
}

function initViewer() {
  if (!APP.map && window.L) {
    APP.map = L.map('map', {zoomControl:true, preferCanvas:true}).setView([64.5,26],5);
    const key=APP.config?.maptilerKey;
    if (key) L.tileLayer(`https://api.maptiler.com/maps/streets-v2/{z}/{x}/{y}.png?key=${encodeURIComponent(key)}`, {tileSize:512,zoomOffset:-1,maxZoom:20,attribution:'© MapTiler © OpenStreetMap contributors'}).addTo(APP.map);
    else L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom:19,attribution:'© OpenStreetMap contributors'}).addTo(APP.map);
    APP.routeLine=L.polyline([], {color:'#ed1b24',weight:4,opacity:.78}).addTo(APP.map);
    APP.map.on('click', event => {
      if (!APP.selectingService) return;
      APP.selectingService=false; $('serviceHint').classList.add('hidden');
      send({type:'set_service',lat:event.latlng.lat,lon:event.latlng.lng,diameter:Number($('serviceDiameter').value)||APP.localSettings.serviceDiameter});
    });
  } else if (!window.L) {
    $('map').innerHTML='<div style="display:grid;place-items:center;height:100%;color:#222;font-weight:800">Map library unavailable. GPS and alerts remain active.</div>';
  }
  $('settingsButton').addEventListener('click', openSettings);
  $('requestStatus').addEventListener('click', () => send({type:'request_status'}));
  $('locateVehicle').addEventListener('click', locateVehicle);
  $('setService').addEventListener('click', () => { APP.selectingService=true; $('serviceHint').classList.remove('hidden'); });
  $('alertLocate').addEventListener('click', locateVehicle);
  $('alertAcknowledge').addEventListener('click', () => {
    const id=$('primaryAlert').dataset.messageId; if(id) send({type:'acknowledge',id});
  });
  $('alertMute').addEventListener('click', () => { APP.muted=true; $('primaryAlert').classList.add('hidden'); });
  $('clearSession').addEventListener('click', () => { if(confirm('Start a new session? Route, messages and event history will be cleared.')) send({type:'new_session'}); });
  $('exportCsv').addEventListener('click', exportCsv); $('exportGpx').addEventListener('click', exportGpx);
  $('soundToggle').addEventListener('click', () => { APP.localSettings.soundEnabled=!APP.localSettings.soundEnabled; saveLocalSettings(); $('soundToggle').textContent=APP.localSettings.soundEnabled?'SOUND ON':'SOUND OFF'; });
  APP.freshnessTimer=setInterval(updateFreshness,1000);
}
function updateMapState() {
  if (!APP.state || !APP.map) return;
  const route=APP.state.route||[]; APP.routeLine?.setLatLngs(route.map(p=>[p.lat,p.lon]));
  if (APP.state.telemetry) setVehicleMarker(APP.state.telemetry);
  setServiceLayer(APP.state.service);
  const live=new Set(); (APP.state.incidents||[]).forEach(i=>{live.add(i.id); setIncidentMarker(i);});
  for (const id of APP.incidentMarkers.keys()) if(!live.has(id)) removeIncidentMarker(id);
}
function vehicleIcon(vehicle, heading=0) {
  const initials=escapeHtml(vehicle?.initials||'CAR'), color=vehicle?.color||'#777';
  return L.divIcon({className:'car-div-icon',iconSize:[48,62],iconAnchor:[24,37],html:`<div class="heading-arrow" style="transform:translate(-50%,-32px) rotate(${Number(heading)||0}deg)"></div><div class="car-marker" style="background:${escapeHtml(color)}">${initials}</div>`});
}
function setVehicleMarker(t) {
  if(!APP.map||!window.L)return; const vehicle=APP.state?.vehicle||VEHICLES[0];
  if(!APP.vehicleMarker){APP.vehicleMarker=L.marker([t.lat,t.lon],{icon:vehicleIcon(vehicle,t.heading),zIndexOffset:1000}).addTo(APP.map);APP.map.setView([t.lat,t.lon],15);}
  else{APP.vehicleMarker.setLatLng([t.lat,t.lon]);APP.vehicleMarker.setIcon(vehicleIcon(vehicle,t.heading));}
}
function setServiceLayer(service) {
  if(!APP.map)return; if(APP.serviceCircle){APP.map.removeLayer(APP.serviceCircle);APP.map.removeLayer(APP.serviceLabel);APP.serviceCircle=APP.serviceLabel=null;}
  if(!service)return;
  APP.serviceCircle=L.circle([service.lat,service.lon],{radius:service.diameter/2,color:'#0b9a4b',weight:2,fillColor:'#14b85b',fillOpacity:.18}).addTo(APP.map);
  APP.serviceLabel=L.marker([service.lat,service.lon],{interactive:false,icon:L.divIcon({className:'service-label',html:'SERVICE',iconSize:[70,18],iconAnchor:[35,-12]})}).addTo(APP.map);
}
function setIncidentMarker(incident) {
  if(!APP.map||APP.incidentMarkers.has(incident.id))return;
  const icon=L.divIcon({className:'incident-div-icon',iconSize:[30,30],iconAnchor:[15,28],html:'<div class="incident-pin"><span>!</span></div>'});
  const marker=L.marker([incident.lat,incident.lon],{icon,zIndexOffset:900}).addTo(APP.map);
  marker.bindPopup(`<div class="incident-popup"><strong>${escapeHtml(incident.label)}</strong><p>${formatTime(incident.timestamp)}</p><button data-incident-id="${escapeHtml(incident.id)}">DELETE LOCATION</button></div>`);
  marker.on('popupopen',()=>{const b=document.querySelector(`[data-incident-id="${CSS.escape(incident.id)}"]`);if(b)b.onclick=()=>send({type:'delete_incident',id:incident.id});});
  APP.incidentMarkers.set(incident.id,marker);
}
function removeIncidentMarker(id){const marker=APP.incidentMarkers.get(id);if(marker&&APP.map)APP.map.removeLayer(marker);APP.incidentMarkers.delete(id);}
function locateVehicle(){const t=APP.state?.telemetry;if(t&&APP.map)APP.map.flyTo([t.lat,t.lon],Math.max(APP.map.getZoom(),16));}
function updateVehicleIdentity(){const v=APP.state?.vehicle||VEHICLES[0], b=$('vehicleBadge');b.textContent=v.initials;b.style.background=v.color;if(APP.state?.telemetry)setVehicleMarker(APP.state.telemetry);}

function updateTelemetry(t) {
  if(APP.role==='viewer'){
    const kmh=t.speed==null?null:t.speed*3.6; $('speedValue').textContent=kmh==null?'--':Math.round(kmh); $('headingValue').textContent=compass(t.heading);
    $('gpsValue').textContent=t.accuracy==null?'--':`${Math.round(t.accuracy)} m`; $('noiseValue').textContent=t.noise==null?'--':Math.round(t.noise);
    if(t.battery==null)$('batteryMetric').classList.add('hidden');else{$('batteryMetric').classList.remove('hidden');$('batteryValue').textContent=`${Math.round(t.battery)}%`;}
    setVehicleMarker(t); if(APP.routeLine&&APP.state?.route)APP.routeLine.setLatLngs(APP.state.route.map(p=>[p.lat,p.lon])); updateFreshness();
    evaluateViewerStatus(t);
  }else{
    APP.latestPosition={lat:t.lat,lon:t.lon}; $('phoneFreshness').textContent='NOW';
  }
}
function updateFreshness(){const t=APP.state?.telemetry;if(!t)return;const age=Math.max(0,Math.round((Date.now()-t.timestamp)/1000));if(APP.role==='viewer')$('freshnessValue').textContent=age<2?'NOW':`${age}s`;else $('phoneFreshness').textContent=age<2?'NOW':`${age}s`;}
function evaluateViewerStatus(t){const age=(Date.now()-t.timestamp)/1000, speed=(t.speed||0)*3.6;let text='STOPPED',color='amber';if(age>APP.localSettings.offlineSeconds){text='OFFLINE';color='red';}else if(speed>3){text='MOVING';color='green';}else if(APP.state?.service&&metersBetween(t,APP.state.service)<=APP.state.service.diameter/2){text='IN SERVICE';color='green';}
  $('vehicleStatus').textContent=text;['Green','Amber','Red'].forEach(k=>$(`traffic${k}`).className='');$(`traffic${color[0].toUpperCase()+color.slice(1)}`).className=`on ${color}`;
}

function receiveCrewMessage(message, incident){if(!APP.state)APP.state={};APP.state.pendingMessages=APP.state.pendingMessages||[];if(!APP.state.pendingMessages.some(m=>m.id===message.id))APP.state.pendingMessages.push(message);if(incident){APP.state.incidents=APP.state.incidents||[];APP.state.incidents.push(incident);setIncidentMarker(incident);}renderMessages();showPrimaryAlert();}
function receiveTeamAcknowledgement(message){if(APP.state?.pendingMessages){const current=APP.state.pendingMessages.find(m=>m.id===message.id);if(current)Object.assign(current,message);}if(APP.role==='tracker'){const panel=$('trackerMessage');panel.className='tracker-message acknowledged';panel.innerHTML=`<strong>TEAM ACKNOWLEDGED ${escapeHtml(message.kind)}</strong><span>${formatTime(message.acknowledgedAt)} · Team knows about your message</span>`;playSound('double','notification');setTimeout(()=>panel.classList.remove('acknowledged'),6000);}else{renderMessages();showPrimaryAlert();}}
function showTrackerReceipt(message){const panel=$('trackerMessage'), label=message.kind==='OK'?'CREW OK SENT':'SOS SENT';panel.className=`tracker-message ${message.kind==='SOS'?'alarm':''}`;panel.innerHTML=`<strong>${label}</strong><span>Delivered to server · waiting for Team Acknowledgement</span>`;if(message.kind==='OK')playSound('double','notification');}
function renderMessages(){const list=$('messageList');if(!list||!APP.state)return;const messages=[...(APP.state.pendingMessages||[])].sort((a,b)=>b.timestamp-a.timestamp);if(!messages.length){list.innerHTML='<p class="empty">No crew messages</p>';}
  else list.innerHTML=messages.map(m=>`<article class="message-card ${m.kind.toLowerCase()} ${m.acknowledged?'acknowledged':''}"><header><span>${escapeHtml(m.label)}</span><time>${formatTime(m.timestamp)}</time></header><p>${m.acknowledged?`Team acknowledged ${formatTime(m.acknowledgedAt)}`:'REQUIRES TEAM ACKNOWLEDGEMENT'}</p><div class="message-actions"><button class="ack" data-ack="${escapeHtml(m.id)}">${m.acknowledged?'ACKNOWLEDGED':'TEAM ACKNOWLEDGE'}</button>${m.resolved?'':`<button data-resolve="${escapeHtml(m.id)}">RESOLVE</button>`}</div></article>`).join('');
  list.querySelectorAll('[data-ack]').forEach(b=>b.onclick=()=>send({type:'acknowledge',id:b.dataset.ack}));list.querySelectorAll('[data-resolve]').forEach(b=>b.onclick=()=>send({type:'resolve',id:b.dataset.resolve}));
  const outstanding=messages.filter(m=>!m.acknowledged), count=$('outstandingCount');count.textContent=outstanding.length;count.classList.toggle('urgent',outstanding.some(m=>m.kind==='SOS'||m.kind==='INCIDENT'));showPrimaryAlert();}
function showPrimaryAlert(){if(APP.role!=='viewer'||!APP.state)return;const pending=(APP.state.pendingMessages||[]).filter(m=>!m.acknowledged).sort((a,b)=>{const p=x=>x.kind==='SOS'?3:x.kind==='INCIDENT'?2:1;return p(b)-p(a)||b.timestamp-a.timestamp;});const panel=$('primaryAlert');if(!pending.length||APP.muted){panel.classList.add('hidden');return;}const m=pending[0];panel.dataset.messageId=m.id;panel.className=`primary-alert ${m.kind==='SOS'?'sos':m.kind==='OK'?'ok':''}`;$('alertKind').textContent=m.label;$('alertTime').textContent=formatTime(m.timestamp);panel.classList.remove('hidden');if(APP.lastAlertSound!==m.id){APP.lastAlertSound=m.id;playSound(m.kind==='OK'?APP.localSettings.notificationSound:APP.localSettings.alarmSound,m.kind==='OK'?'notification':'alarm');}}
function renderEvents(){const list=$('eventList');if(!list||!APP.state)return;const events=[...(APP.state.events||[])].reverse().slice(0,80);list.innerHTML=events.length?events.map(e=>`<div class="event-item"><span>${escapeHtml(e.label)}</span><span>${formatTime(e.timestamp)}</span></div>`).join(''):'<p class="empty">No events</p>';}
function showStatusRequest(){const active=APP.state?.statusRequest?.active;$('statusRequestCard').classList.toggle('hidden',!active);$('phoneStatusRequest').classList.toggle('hidden',!active);}
function showToast(label){const host=document.querySelector('.map-wrap');if(!host)return;const toast=document.createElement('div');toast.className='map-toast';toast.textContent=label;host.appendChild(toast);setTimeout(()=>toast.remove(),10000);}
function restoreTrackerMessage(){const messages=[...(APP.state?.pendingMessages||[])].sort((a,b)=>b.timestamp-a.timestamp);if(!messages.length)return;const m=messages[0],panel=$('trackerMessage');if(m.acknowledged){panel.className='tracker-message acknowledged';panel.innerHTML=`<strong>TEAM ACKNOWLEDGED ${escapeHtml(m.kind)}</strong><span>${formatTime(m.acknowledgedAt)} · Team knows about your message</span>`;}else{panel.className=`tracker-message ${m.kind==='SOS'?'alarm':''}`;panel.innerHTML=`<strong>${escapeHtml(m.label)} SENT</strong><span>Delivered to server · waiting for Team Acknowledgement</span>`;}}

function initTracker(){configureHoldButton($('sosButton'),'SOS');configureHoldButton($('okButton'),'OK');$('phoneSettingsButton').addEventListener('click',openSettings);startGps();startBattery();APP.freshnessTimer=setInterval(updateFreshness,1000);}
function configureHoldButton(button,kind){const cancel=()=>{clearTimeout(APP.holdTimers.get(button));APP.holdTimers.delete(button);button.classList.remove('holding');};button.addEventListener('pointerdown',e=>{e.preventDefault();button.setPointerCapture?.(e.pointerId);cancel();button.classList.add('holding');APP.holdTimers.set(button,setTimeout(()=>{cancel();sendCrewMessage(kind);},400));});['pointerup','pointercancel','pointerleave'].forEach(name=>button.addEventListener(name,cancel));}
function sendCrewMessage(kind){const id=crypto.randomUUID?crypto.randomUUID():`${Date.now()}-${Math.random()}`;const t=APP.latestPosition||{};const ok=send({type:'crew_message',id,kind,lat:t.lat,lon:t.lon});const button=kind==='SOS'?$('sosButton'):$('okButton');button.classList.add('sent');setTimeout(()=>button.classList.remove('sent'),450);if(!ok){const panel=$('trackerMessage');panel.className='tracker-message alarm';panel.innerHTML='<strong>NOT SENT</strong><span>No server connection. The page will reconnect.</span>';}}
function startGps(){if(!navigator.geolocation){$('phoneGps').textContent='UNAVAILABLE';$('phoneDiagnostic').textContent='This browser does not expose geolocation.';return;}APP.watchId=navigator.geolocation.watchPosition(position=>{const c=position.coords;APP.latestPosition={lat:c.latitude,lon:c.longitude,accuracy:c.accuracy,speed:c.speed,heading:c.heading};$('phoneGps').textContent=`${Math.round(c.accuracy||0)} m`;sendTelemetry();checkServiceTransition();},error=>{$('phoneGps').textContent='ERROR';$('phoneDiagnostic').textContent=`GPS: ${error.message}. Allow precise location and keep location services on.`;},{enableHighAccuracy:true,maximumAge:1000,timeout:15000});}
function sendTelemetry(){if(!APP.latestPosition)return;const now=Date.now();if(now-APP.lastTelemetrySent<900)return;APP.lastTelemetrySent=now;send({type:'telemetry',...APP.latestPosition,battery:APP.battery,noise:APP.noiseLevel,engineActive:APP.engineActive,motion:APP.motionHandler?'monitoring':'off'});}
async function startBattery(){if(!navigator.getBattery)return;try{const battery=await navigator.getBattery();const update=()=>{APP.battery=Math.round(battery.level*100);};update();battery.addEventListener('levelchange',update);}catch{APP.battery=null;}}
function checkServiceTransition(){const s=APP.state?.service,p=APP.latestPosition;if(!s||!p)return;const radius=s.diameter/2,dist=metersBetween(p,s),h=Number(APP.localSettings.serviceHysteresis||5);let desired=APP.serviceState;if(APP.serviceState===null)desired=dist<=radius;else if(APP.serviceState&&dist>radius+h)desired=false;else if(!APP.serviceState&&dist<Math.max(0,radius-h))desired=true;if(desired===APP.serviceState){APP.serviceCandidateAt=0;return;}if(!APP.serviceCandidateAt){APP.serviceCandidateAt=Date.now();return;}if(Date.now()-APP.serviceCandidateAt>=Number(APP.localSettings.serviceConfirmSeconds||5)*1000){APP.serviceState=desired;APP.serviceCandidateAt=0;send({type:'service_event',inside:desired,lat:p.lat,lon:p.lon});}}

function restartSensorsForSettings(){if(APP.role!=='tracker')return;if(APP.localSettings.microphoneEnabled&&!APP.micStream)startMicrophone();if(!APP.localSettings.microphoneEnabled&&APP.micStream)stopMicrophone();if(APP.localSettings.motionEnabled&&!APP.motionHandler)startMotion();if(!APP.localSettings.motionEnabled&&APP.motionHandler)stopMotion();}
async function startMicrophone(){if(!window.isSecureContext){sensorError('Microphone requires HTTPS.');return;}if(!navigator.mediaDevices?.getUserMedia){sensorError('Microphone API is unavailable in this browser.');return;}try{APP.micStream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});APP.micContext=new (window.AudioContext||window.webkitAudioContext)();const source=APP.micContext.createMediaStreamSource(APP.micStream);APP.micAnalyser=APP.micContext.createAnalyser();APP.micAnalyser.fftSize=1024;source.connect(APP.micAnalyser);const samples=new Uint8Array(APP.micAnalyser.fftSize);APP.micTimer=setInterval(()=>{APP.micAnalyser.getByteTimeDomainData(samples);let sum=0;for(const v of samples){const x=(v-128)/128;sum+=x*x;}const rms=Math.sqrt(sum/samples.length);APP.noiseLevel=Math.min(100,Math.round(rms*420));if(APP.noiseLevel>=Number(APP.localSettings.noiseThreshold)){if(!APP.noiseAboveSince)APP.noiseAboveSince=Date.now();APP.engineActive=Date.now()-APP.noiseAboveSince>=Number(APP.localSettings.noiseSeconds)*1000;}else{APP.noiseAboveSince=0;APP.engineActive=false;}$('phoneMic').textContent=`${APP.engineActive?'ENGINE ACTIVE':'ACTIVE'} ${APP.noiseLevel}`;},250);$('phoneMic').textContent='ACTIVE';sensorDiagnostic('Microphone active. Level is relative and must be tuned in the installed phone position.');}catch(error){APP.localSettings.microphoneEnabled=false;saveLocalSettings();sensorError(`Microphone blocked: ${error.name||'Error'} - ${error.message||'permission or company policy'}`);}}
function stopMicrophone(){clearInterval(APP.micTimer);APP.micTimer=null;APP.micStream?.getTracks().forEach(t=>t.stop());APP.micStream=null;APP.micContext?.close();APP.micContext=null;APP.noiseLevel=null;APP.noiseAboveSince=0;APP.engineActive=false;$('phoneMic').textContent='OFF';}
async function startMotion(){try{if(typeof DeviceMotionEvent==='undefined'){sensorError('Motion sensor API is unavailable.');return;}if(typeof DeviceMotionEvent.requestPermission==='function'){const permission=await DeviceMotionEvent.requestPermission();if(permission!=='granted')throw new Error('motion permission denied');}APP.motionHandler=event=>{const a=event.accelerationIncludingGravity||event.acceleration;if(!a)return;const magnitude=Math.sqrt((a.x||0)**2+(a.y||0)**2+(a.z||0)**2)/9.80665;const delta=Math.abs(magnitude-1);$('phoneMotion').textContent=`${delta.toFixed(1)} g`;const now=Date.now();if(delta>=Number(APP.localSettings.impactThreshold)&&now-APP.motionLastIncident>=Number(APP.localSettings.impactFilterMs)){APP.motionLastIncident=now;const p=APP.latestPosition||{};send({type:'incident',kind:'INCIDENT',lat:p.lat,lon:p.lon,impactG:delta});}};window.addEventListener('devicemotion',APP.motionHandler);$('phoneMotion').textContent='MONITORING';}catch(error){APP.localSettings.motionEnabled=false;saveLocalSettings();sensorError(`Motion monitoring blocked: ${error.message}`);}}
function stopMotion(){if(APP.motionHandler)window.removeEventListener('devicemotion',APP.motionHandler);APP.motionHandler=null;$('phoneMotion').textContent='OFF';}
function sensorError(message){$('phoneDiagnostic').textContent=message;sensorDiagnostic(message);}
function sensorDiagnostic(message){$('sensorDiagnostic').textContent=message;}

function configureCommonActions(){buildVehiclePresets();$('settingsDialog').addEventListener('close',()=>{});$('saveSettings').addEventListener('click',event=>{event.preventDefault();saveSettingsFromDialog();$('settingsDialog').close();});$('testNotification').addEventListener('click',()=>playSound($('notificationSound').value,'notification',true));$('testAlarm').addEventListener('click',()=>playSound($('alarmSound').value,'alarm',true));$('removeService').addEventListener('click',()=>send({type:'clear_service'}));}
function buildVehiclePresets(){const box=$('vehiclePresets');box.innerHTML=VEHICLES.map(v=>`<button type="button" class="preset" data-preset="${v.preset}" data-initials="${v.initials}" data-color="${v.color}" style="background:${v.color}">${v.preset==='CUSTOM'?'+':v.initials}</button>`).join('');box.querySelectorAll('.preset').forEach(button=>button.addEventListener('click',()=>{box.querySelectorAll('.preset').forEach(b=>b.classList.remove('selected'));button.classList.add('selected');box.dataset.preset=button.dataset.preset;box.dataset.initials=button.dataset.initials;box.dataset.color=button.dataset.color;}));}
function openSettings(){const s={...DEFAULTS,...APP.localSettings,...(APP.state?.settings||{})};['serviceDiameter','noiseThreshold','noiseSeconds','impactThreshold'].forEach(id=>$(id).value=s[id]);$('serviceConfirm').value=s.serviceConfirmSeconds;$('impactFilter').value=s.impactFilterMs;$('notificationSound').value=s.notificationSound;$('alarmSound').value=s.alarmSound;$('microphoneEnabled').checked=!!s.microphoneEnabled;$('motionEnabled').checked=!!s.motionEnabled;$('viewerOnlySettings').classList.toggle('hidden',APP.role!=='viewer');const v=APP.state?.vehicle||VEHICLES[0],box=$('vehiclePresets');box.dataset.preset=v.preset;box.dataset.initials=v.initials;box.dataset.color=v.color;box.querySelectorAll('.preset').forEach(b=>b.classList.toggle('selected',b.dataset.preset===v.preset));$('customInitials').value=v.preset==='CUSTOM'?v.initials:'CAR';sensorDiagnostic(`HTTPS: ${window.isSecureContext?'yes':'no'} · Microphone API: ${navigator.mediaDevices?.getUserMedia?'available':'unavailable'} · Motion API: ${typeof DeviceMotionEvent!=='undefined'?'available':'unavailable'}`);$('settingsDialog').showModal();}
function saveSettingsFromDialog(){APP.localSettings={...APP.localSettings,serviceDiameter:Number($('serviceDiameter').value),serviceConfirmSeconds:Number($('serviceConfirm').value),noiseThreshold:Number($('noiseThreshold').value),noiseSeconds:Number($('noiseSeconds').value),impactThreshold:Number($('impactThreshold').value),impactFilterMs:Number($('impactFilter').value),notificationSound:$('notificationSound').value,alarmSound:$('alarmSound').value,microphoneEnabled:$('microphoneEnabled').checked,motionEnabled:$('motionEnabled').checked};saveLocalSettings();send({type:'settings',settings:APP.localSettings});if(APP.role==='viewer'){const box=$('vehiclePresets'),custom=box.dataset.preset==='CUSTOM',initials=custom?($('customInitials').value.replace(/[^a-z0-9]/gi,'').slice(0,3).toUpperCase()||'CAR'):box.dataset.initials;send({type:'vehicle',vehicle:{preset:box.dataset.preset,initials,color:box.dataset.color}});$('soundToggle').textContent=APP.localSettings.soundEnabled?'SOUND ON':'SOUND OFF';}else restartSensorsForSettings();}

function playSound(name,kind='notification',force=false){if(!force&&(!APP.localSettings.soundEnabled||APP.muted))return;try{const Ctx=window.AudioContext||window.webkitAudioContext,ctx=new Ctx(),now=ctx.currentTime;const tone=(start,duration,freq,gain=.13)=>{const osc=ctx.createOscillator(),amp=ctx.createGain();osc.connect(amp);amp.connect(ctx.destination);osc.frequency.setValueAtTime(freq,start);amp.gain.setValueAtTime(0,start);amp.gain.linearRampToValueAtTime(gain,start+.015);amp.gain.exponentialRampToValueAtTime(.001,start+duration);osc.start(start);osc.stop(start+duration);};if(name==='double'){tone(now,.13,660);tone(now+.17,.14,880);}else if(name==='soft'){tone(now,.28,520,.09);tone(now+.13,.3,720,.07);}else if(name==='single'){tone(now,.25,740);}else if(name==='siren'){for(let i=0;i<6;i++)tone(now+i*.22,.2,i%2?520:880,.16);}else if(name==='beacon'){for(let i=0;i<5;i++)tone(now+i*.32,.16,760,.17);}else{for(let i=0;i<7;i++)tone(now+i*.18,.13,i%2?920:680,.18);}setTimeout(()=>ctx.close(),kind==='alarm'?2200:800);}catch(error){console.warn('Audio unavailable',error);}}

function download(name,text,type){const blob=new Blob([text],{type}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function exportCsv(){const route=APP.state?.route||[];const lines=['timestamp,latitude,longitude,speed_mps,heading_deg',...route.map(p=>[new Date(p.timestamp).toISOString(),p.lat,p.lon,p.speed??'',p.heading??''].join(','))];download(`vehicle-route-${Date.now()}.csv`,lines.join('\n'),'text/csv');}
function exportGpx(){const route=APP.state?.route||[];const points=route.map(p=>`<trkpt lat="${p.lat}" lon="${p.lon}"><time>${new Date(p.timestamp).toISOString()}</time></trkpt>`).join('');download(`vehicle-route-${Date.now()}.gpx`,`<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="TGR-WRT Vehicle Status"><trk><name>Vehicle route</name><trkseg>${points}</trkseg></trk></gpx>`,'application/gpx+xml');}

window.addEventListener('keydown',event=>{if(event.key==='Escape'&&APP.selectingService){APP.selectingService=false;$('serviceHint').classList.add('hidden');}});
window.addEventListener('load',boot);
