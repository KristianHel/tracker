(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const PRESETS = {EE:'#e30613',OS:'#00a9df',SP:'#6f2da8',TK:'#00a651',OI:'#f5b700',KR:'#111111',CUSTOM:'#6b7280'};
  const state = {
    role:'viewer', token:'', ws:null, reconnectTimer:null, reconnectDelay:1000, intentionalClose:false,
    map:null, tile:null, marker:null, route:null, serviceCircle:null, serviceLabel:null, incidentLayers:new Map(),
    latest:null, history:[], service:null, settings:{serviceDiameter:20,serviceConfirmSeconds:5,serviceHysteresisMeters:5,noiseThreshold:70,noiseDurationSeconds:20,impactThresholdG:3,impactCooldownSeconds:20,notificationSound:'chime',alarmSound:'urgent',soundEnabled:true},
    vehicle:{preset:'EE',initials:'EE',color:'#e30613'}, messages:new Map(), incidents:new Map(), statusRequest:null,
    serviceMode:false, insideService:null, serviceCandidate:null, audio:null, soundUnlocked:false,
    geoWatch:null, lastGeo:null, lastNoise:null, battery:null, mic:null, noiseStarted:0, noiseAlertSent:false,
    motionEnabled:false, lastImpactAt:0, wakeLock:null, pending:new Map(), ackTimer:null,
  };

  function escapeHtml(value){return String(value??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));}
  function fmtTime(value){if(!value)return '—';const d=new Date(value);return Number.isNaN(d.valueOf())?'—':d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});}
  function num(value,digits=0){return Number.isFinite(Number(value))?Number(value).toFixed(digits):'—';}
  function cardinal(deg){if(!Number.isFinite(Number(deg)))return '—';return ['N','NE','E','SE','S','SW','W','NW'][Math.round(((Number(deg)%360)+360)%360/45)%8];}
  function distance(a,b){const R=6371000,p1=a.lat*Math.PI/180,p2=b.lat*Math.PI/180,dp=(b.lat-a.lat)*Math.PI/180,dl=(b.lon-a.lon)*Math.PI/180;const x=Math.sin(dp/2)**2+Math.cos(p1)*Math.cos(p2)*Math.sin(dl/2)**2;return 2*R*Math.atan2(Math.sqrt(x),Math.sqrt(1-x));}
  function send(payload){if(state.ws?.readyState===WebSocket.OPEN){state.ws.send(JSON.stringify(payload));return true;}return false;}
  function setText(id,text){const el=$(id);if(el)el.textContent=text;}
  function setHidden(id,hidden){$(id)?.classList.toggle('hidden',hidden);}
  function notify(text,kind='info'){setText('deliveryBanner',text);$('deliveryBanner')?.classList.toggle('error',kind==='error');}

  async function login(){
    state.role=$('loginRole').value; state.token=$('loginToken').value.trim();
    if(!state.token){setText('loginError','Enter the configured access token.');return;}
    setText('loginError','Connecting…');
    try{
      const res=await fetch(`/api/config?role=${encodeURIComponent(state.role)}&token=${encodeURIComponent(state.token)}`);
      if(!res.ok)throw new Error(res.status===401?'Token rejected':'Server unavailable');
      const config=await res.json();
      setText('versionBadge',`V${config.version}`);
      $('login').classList.add('hidden');$('app').classList.remove('hidden');
      $('viewer').classList.toggle('hidden',state.role!=='viewer');$('tracker').classList.toggle('hidden',state.role!=='tracker');
      if(state.role==='viewer')initMap(config.mapTilerKey);
      else startTracker();
      connectWs();
    }catch(err){setText('loginError',err.message||'Unable to connect.');}
  }

  function connectWs(){
    clearTimeout(state.reconnectTimer);state.intentionalClose=false;
    const protocol=location.protocol==='https:'?'wss':'ws';
    const url=`${protocol}://${location.host}/ws?role=${encodeURIComponent(state.role)}&token=${encodeURIComponent(state.token)}`;
    const ws=new WebSocket(url);state.ws=ws;
    ws.onopen=()=>{state.reconnectDelay=1000;setConnection(true);if(state.role==='tracker'){sendCapabilities();resendPending();}};
    ws.onmessage=e=>{try{handleMessage(JSON.parse(e.data));}catch(err){console.error(err);}};
    ws.onclose=()=>{setConnection(false);if(!state.intentionalClose){state.reconnectTimer=setTimeout(connectWs,state.reconnectDelay);state.reconnectDelay=Math.min(15000,state.reconnectDelay*1.7);}};
    ws.onerror=()=>ws.close();
  }
  function setConnection(online){
    if(state.role==='tracker'){$('phoneConnection').className=`phone-connection ${online?'online':'offline'}`;setText('phoneConnection',online?'●  CONNECTED':'●  RECONNECTING');}
    if(!online&&state.role==='tracker')notify('Connection lost — crew messages remain queued','error');
  }

  function handleMessage(data){
    switch(data.type){
      case 'state': applySnapshot(data); break;
      case 'telemetry': updateTelemetry(data); break;
      case 'crew_message': state.messages.set(data.message.id,data.message);if(data.incident){state.incidents.set(data.incident.id,data.incident);renderIncidents();}renderMessages();triggerIncoming(data.message);break;
      case 'team_ack': state.messages.set(data.message.id,data.message);renderMessages();if(state.role==='tracker')showTeamAck(data.message);break;
      case 'resolved': state.messages.set(data.message.id,data.message);renderMessages();break;
      case 'delivery': handleDelivery(data);break;
      case 'service':state.service=data.service;renderService();break;
      case 'settings':state.settings={...state.settings,...data.settings};fillSettings();break;
      case 'vehicle':state.vehicle=data.vehicle;renderVehicle();fillSettings();break;
      case 'status_request':state.statusRequest=data.request;renderStatusRequest();if(state.role==='tracker')playSound('notification',false);break;
      case 'status_response':setTimeout(()=>{state.statusRequest=null;renderStatusRequest();},Number(data.clearAfterMs)||2000);break;
      case 'status_request_cleared':state.statusRequest=null;renderStatusRequest();break;
      case 'incident_deleted':state.incidents.delete(data.incidentId);renderIncidents();break;
      case 'new_session':applySnapshot(data.state);break;
      case 'connections':if(state.role==='viewer')updateConnectionFromCounts(data);break;
      case 'error':notify(data.message,'error');break;
    }
  }
  function applySnapshot(data){
    state.latest=data.latest||null;state.history=Array.isArray(data.history)?data.history:[];state.service=data.service||null;state.settings={...state.settings,...(data.settings||{})};state.vehicle=data.vehicle||state.vehicle;
    state.messages=new Map((data.messages||[]).map(m=>[m.id,m]));state.incidents=new Map((data.incidents||[]).map(i=>[i.id,i]));state.statusRequest=data.statusRequest||null;
    if(state.role==='viewer'){renderRoute();if(state.latest)updateTelemetry(state.latest);renderService();renderVehicle();renderMessages();renderIncidents();renderStatusRequest();updateConnectionFromCounts(data.connected||{});}
    else renderStatusRequest();fillSettings();
  }
  function updateConnectionFromCounts(counts){if(!state.latest)return;const online=Number(counts.trackers)>0;$('mainLight').className=`traffic-light ${online?'online':'offline'}`;if(!online)setText('vehicleState','OFFLINE');}

  function initMap(key){
    if(state.map)return;
    state.map=L.map('map',{zoomControl:true,preferCanvas:true}).setView([46.5,2.5],6);
    const url=key?`https://api.maptiler.com/maps/streets-v2/{z}/{x}/{y}.png?key=${encodeURIComponent(key)}`:'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
    const attribution=key?'© MapTiler © OpenStreetMap contributors':'© OpenStreetMap contributors';
    state.tile=L.tileLayer(url,{maxZoom:20,attribution}).addTo(state.map);
    state.route=L.polyline([],{color:'#e30613',weight:3,opacity:.78}).addTo(state.map);
    state.map.on('click',e=>{if(state.serviceMode){send({type:'service_set',lat:e.latlng.lat,lon:e.latlng.lng,diameter:Number($('serviceDiameter').value)||state.settings.serviceDiameter});state.serviceMode=false;setHidden('serviceHint',true);}});
  }
  function renderRoute(){if(!state.route)return;state.route.setLatLngs(state.history.map(p=>[p.lat,p.lon]));if(state.history.length>1)state.map.fitBounds(state.route.getBounds(),{padding:[50,50],maxZoom:16});}
  function markerHtml(){const h=Number(state.latest?.heading)||0;return `<div class="vehicle-wrap"><div class="vehicle-arrow" style="transform:rotate(${h}deg)"></div><div class="vehicle-marker" style="background:${escapeHtml(state.vehicle.color)}">${escapeHtml(state.vehicle.initials)}</div></div>`;}
  function renderVehicle(){if(!state.map||!state.latest)return;const icon=L.divIcon({className:'',html:markerHtml(),iconSize:[46,58],iconAnchor:[23,39]});if(!state.marker)state.marker=L.marker([state.latest.lat,state.latest.lon],{icon,zIndexOffset:1000}).addTo(state.map);else state.marker.setLatLng([state.latest.lat,state.latest.lon]).setIcon(icon);}
  function updateTelemetry(t){
    state.latest={...(state.latest||{}),...t};if(t.lat!=null){state.history.push(state.latest);if(state.history.length>10000)state.history.shift();}
    if(state.role==='viewer'){
      if(state.route&&t.lat!=null)state.route.addLatLng([t.lat,t.lon]);renderVehicle();
      setText('speedValue',Number.isFinite(t.speed)?`${Math.max(0,t.speed*3.6).toFixed(0)} km/h`:'—');setText('headingValue',Number.isFinite(t.heading)?`${cardinal(t.heading)} · ${t.heading.toFixed(0)}°`:'—');setText('accuracyValue',Number.isFinite(t.accuracy)?`${t.accuracy.toFixed(0)} m`:'—');setText('noiseValue',Number.isFinite(t.noise)?`${t.noise.toFixed(0)}%`:'—');
      if(Number.isFinite(t.battery)){setHidden('batteryMetric',false);setText('batteryValue',`${t.battery.toFixed(0)}%`);}checkService(t);updateViewerState();
    }
  }
  function updateViewerState(){
    if(!state.latest)return;const age=(Date.now()-new Date(state.latest.timestamp).valueOf())/1000;setText('freshnessValue',age<0?'now':age<60?`${Math.round(age)} s`:`${Math.round(age/60)} min`);
    const urgent=[...state.messages.values()].some(m=>!m.resolved&&(m.category==='SOS'||m.category==='POSSIBLE_INCIDENT'));
    let label='STOPPED',cls='warning';if(age>45){label='STALE / OFFLINE';cls='offline';}else if(urgent){label='ALARM';cls='alarm';}else if(state.insideService){label='IN SERVICE';cls='online';}else if((state.latest.speed||0)>1.4){label='ON THE MOVE';cls='online';}
    setText('vehicleState',label);$('mainLight').className=`traffic-light ${cls}`;
  }
  setInterval(()=>{if(state.role==='viewer')updateViewerState();},1000);

  function renderService(){
    if(!state.map)return;if(state.serviceCircle){state.map.removeLayer(state.serviceCircle);state.serviceCircle=null;}if(state.serviceLabel){state.map.removeLayer(state.serviceLabel);state.serviceLabel=null;}
    if(!state.service)return;const center=[state.service.lat,state.service.lon];state.serviceCircle=L.circle(center,{radius:state.service.diameter/2,color:'#1b8f47',weight:2,fillColor:'#37c768',fillOpacity:.18}).addTo(state.map);
    const labelIcon=L.divIcon({className:'',html:'<span class="service-label">SERVICE</span>',iconSize:[65,18],iconAnchor:[32,-8]});state.serviceLabel=L.marker(center,{icon:labelIcon,interactive:false}).addTo(state.map);
  }
  function checkService(t){
    if(!state.service||!Number.isFinite(t.lat))return;const d=distance({lat:t.lat,lon:t.lon},state.service);const radius=state.service.diameter/2;const target=state.insideService===true?d<=radius+state.settings.serviceHysteresisMeters:d<=radius;
    if(state.insideService===null){state.insideService=target;return;}if(target===state.insideService){state.serviceCandidate=null;return;}
    if(!state.serviceCandidate||state.serviceCandidate.value!==target)state.serviceCandidate={value:target,since:Date.now()};
    if(Date.now()-state.serviceCandidate.since>=state.settings.serviceConfirmSeconds*1000){state.insideService=target;state.serviceCandidate=null;greenNotice(target?'ARRIVED AT SERVICE':'LEFT SERVICE');}
  }
  function greenNotice(text){const box=document.createElement('div');box.className='message-card ok';box.innerHTML=`<strong>${escapeHtml(text)}</strong><p>${fmtTime(new Date())}</p>`;$('alertStack').append(box);playSound('notification',false);setTimeout(()=>box.remove(),10000);}

  function renderMessages(){
    const list=[...state.messages.values()].sort((a,b)=>String(b.timestamp).localeCompare(String(a.timestamp)));const root=$('messageList');if(!root)return;
    root.innerHTML=list.length?'':'<p class="empty">No crew messages</p>';
    let outstanding=0;for(const m of list){if(m.requiresAcknowledgement&&!m.acknowledged)outstanding++;const card=document.createElement('article');const cls=m.category==='SOS'?'sos':m.category==='CREW_OK'?'ok':'auto';card.className=`message-card ${cls} ${m.acknowledged?'acknowledged':''}`;
      card.innerHTML=`<header><strong>${escapeHtml(m.category.replaceAll('_',' '))}</strong><time>${fmtTime(m.timestamp)}</time></header><p>${escapeHtml(m.text)}</p><div class="message-actions">${!m.acknowledged?`<button class="primary" data-ack="${escapeHtml(m.id)}">Team acknowledge</button>`:''}${!m.resolved?`<button class="dark" data-resolve="${escapeHtml(m.id)}">Resolve</button>`:''}${m.location?`<button class="dark" data-locate="${m.location.lat},${m.location.lon}">Locate</button>`:''}</div>`;root.append(card);
    }setText('outstandingCount',String(outstanding));
    root.querySelectorAll('[data-ack]').forEach(b=>b.onclick=()=>send({type:'team_ack',messageId:b.dataset.ack}));root.querySelectorAll('[data-resolve]').forEach(b=>b.onclick=()=>send({type:'resolve',messageId:b.dataset.resolve}));root.querySelectorAll('[data-locate]').forEach(b=>b.onclick=()=>{const [lat,lon]=b.dataset.locate.split(',').map(Number);state.map.setView([lat,lon],17);});
    renderAlerts();updateViewerState();
  }
  function renderAlerts(){const root=$('alertStack');if(!root)return;root.querySelectorAll('.alert-card').forEach(e=>e.remove());const alarms=[...state.messages.values()].filter(m=>!m.resolved&&(m.category==='SOS'||m.category==='POSSIBLE_INCIDENT')).sort((a,b)=>String(b.timestamp).localeCompare(String(a.timestamp))).slice(0,2);for(const m of alarms){const card=document.createElement('article');card.className=`alert-card ${m.category==='SOS'?'crew':''}`;card.innerHTML=`<header><strong>${m.category==='SOS'?'CREW SOS':'POSSIBLE INCIDENT'}</strong><time>${fmtTime(m.timestamp)}</time></header><p>${escapeHtml(m.text)}</p>${!m.acknowledged?`<button class="primary" data-ack="${m.id}">TEAM ACKNOWLEDGE</button>`:''}<button class="dark" data-locate>LOCATE</button>`;card.querySelector('[data-ack]')?.addEventListener('click',()=>send({type:'team_ack',messageId:m.id}));card.querySelector('[data-locate]')?.addEventListener('click',()=>{if(m.location)state.map.setView([m.location.lat,m.location.lon],18);});root.prepend(card);}}
  function triggerIncoming(m){if(state.role!=='viewer')return;if(m.category==='SOS'||m.category==='POSSIBLE_INCIDENT')playSound('alarm',true);else playSound('notification',false);}

  function renderIncidents(){const root=$('incidentList');if(!root)return;for(const [id,layer] of state.incidentLayers){state.map?.removeLayer(layer);state.incidentLayers.delete(id);}const items=[...state.incidents.values()].sort((a,b)=>String(b.timestamp).localeCompare(String(a.timestamp)));root.innerHTML=items.length?'':'<p class="empty">No incident locations</p>';for(const i of items){if(state.map){const layer=L.circleMarker([i.lat,i.lon],{radius:9,color:'#fff',weight:2,fillColor:'#e30613',fillOpacity:.9}).addTo(state.map).bindTooltip(`${i.category.replaceAll('_',' ')} · ${fmtTime(i.timestamp)}`);state.incidentLayers.set(i.id,layer);}const row=document.createElement('div');row.className='incident-row';row.innerHTML=`<div><strong>${escapeHtml(i.category.replaceAll('_',' '))}</strong><br><time>${fmtTime(i.timestamp)}</time></div><div><button class="dark" data-go>Locate</button> <button class="dark" data-delete>Delete</button></div>`;row.querySelector('[data-go]').onclick=()=>state.map.setView([i.lat,i.lon],18);row.querySelector('[data-delete]').onclick=()=>send({type:'delete_incident',incidentId:i.id});root.append(row);}setText('incidentCount',String(items.length));}
  function renderStatusRequest(){setHidden('statusRequest',!state.statusRequest);setHidden('phoneStatusRequest',!state.statusRequest);}

  function startTracker(){
    if(!navigator.geolocation){setText('phoneGps','Unavailable');setText('sensorNotice','This browser does not expose GPS.');return;}
    state.geoWatch=navigator.geolocation.watchPosition(pos=>{const c=pos.coords;state.lastGeo={lat:c.latitude,lon:c.longitude,accuracy:c.accuracy,speed:c.speed,heading:c.heading,clientTimestamp:new Date(pos.timestamp).toISOString()};sendTelemetry();setText('phoneGps','Active');setText('phoneAccuracy',`${num(c.accuracy)} m`);setText('phoneSpeed',Number.isFinite(c.speed)?`${Math.max(0,c.speed*3.6).toFixed(0)} km/h`:'—');setText('phoneHeading',Number.isFinite(c.heading)?`${cardinal(c.heading)} · ${c.heading.toFixed(0)}°`:'—');setText('phoneLastUpdate',new Date().toLocaleTimeString());},err=>{setText('phoneGps','Blocked');setText('sensorNotice',`GPS: ${err.message}`);},{enableHighAccuracy:true,maximumAge:1000,timeout:15000});
    if(navigator.getBattery)navigator.getBattery().then(b=>{state.battery=b;const update=()=>{setHidden('phoneBatteryRow',false);setText('phoneBattery',`${Math.round(b.level*100)}%${b.charging?' ⚡':''}`);};b.addEventListener('levelchange',update);b.addEventListener('chargingchange',update);update();}).catch(()=>{});
  }
  function sendTelemetry(){if(!state.lastGeo)return;const payload={type:'telemetry',...state.lastGeo};if(state.battery)payload.battery=state.battery.level*100;if(Number.isFinite(state.lastNoise))payload.noise=state.lastNoise;send(payload);}
  setInterval(()=>{if(state.role==='tracker')sendTelemetry();},5000);
  function sendCapabilities(){send({type:'capabilities',capabilities:{gps:'geolocation'in navigator,microphone:!!navigator.mediaDevices?.getUserMedia,motion:'DeviceMotionEvent'in window,battery:!!navigator.getBattery,wakeLock:!!navigator.wakeLock,secureContext:window.isSecureContext}});}

  function queueCrew(category,text){const clientMessageId=`${Date.now()}-${crypto.getRandomValues(new Uint32Array(1))[0].toString(16)}`;const item={type:'crew_message',category,text,clientMessageId,createdAt:Date.now()};state.pending.set(clientMessageId,item);savePending();send(item);notify(`${category.replaceAll('_',' ')} sending…`);if(category==='CREW_OK')playConfirmation();}
  function savePending(){localStorage.setItem('tgrPending',JSON.stringify([...state.pending.values()]));}
  function loadPending(){try{for(const p of JSON.parse(localStorage.getItem('tgrPending')||'[]'))state.pending.set(p.clientMessageId,p);}catch{} }
  function resendPending(){for(const item of state.pending.values())send(item);}
  function handleDelivery(data){notify(`${data.kind.replaceAll('_',' ')} received by server · ${fmtTime(data.timestamp)}`);if(data.clientMessageId)state.pending.delete(data.clientMessageId);else if(data.kind!=='telemetry'){const first=state.pending.keys().next().value;if(first)state.pending.delete(first);}savePending();}
  function showTeamAck(message){clearTimeout(state.ackTimer);setHidden('teamAckBanner',false);setText('teamAckBanner',`TEAM ACKNOWLEDGED · ${fmtTime(message.acknowledgedAt)}`);state.ackTimer=setTimeout(()=>setHidden('teamAckBanner',true),15000);}

  async function enableMic(){
    if(!window.isSecureContext){setText('sensorNotice','Microphone requires HTTPS.');return;}if(!navigator.mediaDevices?.getUserMedia){setText('sensorNotice','Microphone API is not available in this browser or company policy.');return;}
    try{const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});const audio=audioContext();const source=audio.createMediaStreamSource(stream),analyser=audio.createAnalyser();analyser.fftSize=1024;source.connect(analyser);const data=new Uint8Array(analyser.fftSize);state.mic={stream,analyser,data};setText('phoneMic','Active');setText('sensorNotice','Microphone active. Level is relative, not calibrated dBA.');sampleNoise();}catch(err){setText('phoneMic','Blocked');setText('sensorNotice',`Microphone blocked: ${err.name||'Error'} — ${err.message||'check browser/company policy'}`);}
  }
  function sampleNoise(){if(!state.mic)return;state.mic.analyser.getByteTimeDomainData(state.mic.data);let sum=0;for(const v of state.mic.data){const x=(v-128)/128;sum+=x*x;}const rms=Math.sqrt(sum/state.mic.data.length);state.lastNoise=Math.min(100,Math.max(0,rms*260));setText('phoneMic',`${state.lastNoise.toFixed(0)}%`);if(state.lastNoise>=state.settings.noiseThreshold){if(!state.noiseStarted)state.noiseStarted=Date.now();if(!state.noiseAlertSent&&Date.now()-state.noiseStarted>=state.settings.noiseDurationSeconds*1000){send({type:'incident',category:'NOISE_WARNING',text:`Sustained noise activity ${state.lastNoise.toFixed(0)}%`});state.noiseAlertSent=true;}}else{state.noiseStarted=0;state.noiseAlertSent=false;}requestAnimationFrame(sampleNoise);}

  async function enableMotion(){
    try{if(typeof DeviceMotionEvent?.requestPermission==='function'){const result=await DeviceMotionEvent.requestPermission();if(result!=='granted')throw new Error('permission denied');}window.addEventListener('devicemotion',motionHandler);state.motionEnabled=true;setText('phoneMotion','Active');}catch(err){setText('phoneMotion','Blocked');setText('sensorNotice',`Motion sensor blocked: ${err.message}`);}
  }
  function motionHandler(e){const a=e.accelerationIncludingGravity;if(!a)return;const g=Math.sqrt((a.x||0)**2+(a.y||0)**2+(a.z||0)**2)/9.80665;setText('phoneMotion',`${g.toFixed(1)} g`);if(g>=state.settings.impactThresholdG&&Date.now()-state.lastImpactAt>=state.settings.impactCooldownSeconds*1000){state.lastImpactAt=Date.now();send({type:'incident',category:'POSSIBLE_INCIDENT',text:`Impact threshold exceeded: ${g.toFixed(1)} g`});notify('Possible incident sent to team');}}
  async function toggleWakeLock(){try{if(state.wakeLock){await state.wakeLock.release();state.wakeLock=null;setText('wakeLockButton','Keep awake');}else{state.wakeLock=await navigator.wakeLock.request('screen');setText('wakeLockButton','Screen awake');state.wakeLock.addEventListener('release',()=>{state.wakeLock=null;setText('wakeLockButton','Keep awake');});}}catch(err){setText('sensorNotice',`Wake lock unavailable: ${err.message}`);}}

  function audioContext(){if(!state.audio)state.audio=new (window.AudioContext||window.webkitAudioContext)();if(state.audio.state==='suspended')state.audio.resume();state.soundUnlocked=true;return state.audio;}
  function tone(freq,start,duration,gain=.08,type='sine'){const a=audioContext(),o=a.createOscillator(),g=a.createGain();o.type=type;o.frequency.setValueAtTime(freq,a.currentTime+start);g.gain.setValueAtTime(0,a.currentTime+start);g.gain.linearRampToValueAtTime(gain,a.currentTime+start+.015);g.gain.exponentialRampToValueAtTime(.001,a.currentTime+start+duration);o.connect(g).connect(a.destination);o.start(a.currentTime+start);o.stop(a.currentTime+start+duration+.02);}
  function soundPattern(name){const patterns={chime:[[660,0,.12],[880,.14,.18]],soft:[[520,0,.11],[650,.12,.16]],radio:[[880,0,.07],[880,.11,.07]],urgent:[[440,0,.18],[660,.2,.18],[440,.4,.18]],siren:[[520,0,.28],[820,.29,.28],[520,.58,.28]],pulse:[[740,0,.12],[740,.18,.12],[740,.36,.12]]};return patterns[name]||patterns.chime;}
  function playNamed(name,loud=false){for(const [f,s,d] of soundPattern(name))tone(f,s,d,loud?.14:.07,loud?'square':'sine');}
  function playSound(kind,loud){if(!state.settings.soundEnabled||!state.soundUnlocked)return;playNamed(kind==='alarm'?state.settings.alarmSound:state.settings.notificationSound,loud);}
  function playConfirmation(){if(!state.soundUnlocked)return;tone(587,0,.1,.07);tone(784,.11,.16,.07);}

  function fillSettings(){const s=state.settings;[['serviceDiameter','serviceDiameter'],['serviceConfirm','serviceConfirmSeconds'],['serviceHysteresis','serviceHysteresisMeters'],['noiseThreshold','noiseThreshold'],['noiseDuration','noiseDurationSeconds'],['impactThreshold','impactThresholdG'],['impactCooldown','impactCooldownSeconds'],['notificationSound','notificationSound'],['alarmSound','alarmSound']].forEach(([id,key])=>{if($(id))$(id).value=s[key];});$('soundEnabled').checked=!!s.soundEnabled;$('vehiclePreset').value=state.vehicle.preset in PRESETS?state.vehicle.preset:'CUSTOM';$('customInitials').value=state.vehicle.preset==='CUSTOM'?state.vehicle.initials:'';setHidden('customInitialsLabel',$('vehiclePreset').value!=='CUSTOM');}
  function openSettings(){fillSettings();$('settingsDialog').showModal();}
  function saveSettings(e){e.preventDefault();const settings={serviceDiameter:+$('serviceDiameter').value,serviceConfirmSeconds:+$('serviceConfirm').value,serviceHysteresisMeters:+$('serviceHysteresis').value,noiseThreshold:+$('noiseThreshold').value,noiseDurationSeconds:+$('noiseDuration').value,impactThresholdG:+$('impactThreshold').value,impactCooldownSeconds:+$('impactCooldown').value,notificationSound:$('notificationSound').value,alarmSound:$('alarmSound').value,soundEnabled:$('soundEnabled').checked};state.settings={...state.settings,...settings};send({type:'settings_update',settings});const preset=$('vehiclePreset').value;send({type:'vehicle_update',preset,initials:preset==='CUSTOM'?$('customInitials').value:preset,color:PRESETS[preset]});$('settingsDialog').close();}

  function exportData(type){if(!state.history.length){alert('No route points to export.');return;}let text,name,mime;if(type==='csv'){text='timestamp,latitude,longitude,speed_mps,heading_deg,accuracy_m\n'+state.history.map(p=>[p.timestamp,p.lat,p.lon,p.speed??'',p.heading??'',p.accuracy??''].join(',')).join('\n');name='tgr-wrt-route.csv';mime='text/csv';}else{text=`<?xml version="1.0"?><gpx version="1.1" creator="TGR-WRT Vehicle Status" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>TGR-WRT route</name><trkseg>${state.history.map(p=>`<trkpt lat="${p.lat}" lon="${p.lon}"><time>${p.timestamp}</time></trkpt>`).join('')}</trkseg></trk></gpx>`;name='tgr-wrt-route.gpx';mime='application/gpx+xml';}const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:mime}));a.download=name;a.click();URL.revokeObjectURL(a.href);}
  function holdButton(el,action){let timer=null;const start=e=>{e.preventDefault();audioContext();el.classList.add('holding');timer=setTimeout(()=>{timer=null;el.classList.remove('holding');action();},400);};const cancel=()=>{if(timer)clearTimeout(timer);timer=null;el.classList.remove('holding');};el.addEventListener('pointerdown',start);['pointerup','pointerleave','pointercancel'].forEach(name=>el.addEventListener(name,cancel));}

  function bind(){
    const q=new URLSearchParams(location.search);if(q.get('role'))$('loginRole').value=q.get('role')==='tracker'?'tracker':'viewer';
    $('connectButton').onclick=login;$('loginToken').addEventListener('keydown',e=>{if(e.key==='Enter')login();});$('logoutButton').onclick=()=>{state.intentionalClose=true;state.ws?.close();location.reload();};
    $('settingsButton').onclick=openSettings;$('phoneSettingsButton').onclick=openSettings;$('saveSettingsButton').onclick=saveSettings;$('vehiclePreset').onchange=()=>setHidden('customInitialsLabel',$('vehiclePreset').value!=='CUSTOM');
    $('testNotificationButton').onclick=()=>{audioContext();playNamed($('notificationSound').value,false);};$('testAlarmButton').onclick=()=>{audioContext();playNamed($('alarmSound').value,true);};
    $('soundEnableButton').onclick=()=>{audioContext();setText('soundEnableButton','Sound enabled');playNamed($('notificationSound').value,false);};
    $('setServiceButton').onclick=()=>{state.serviceMode=true;setHidden('serviceHint',false);};$('removeServiceButton').onclick=()=>send({type:'service_remove'});$('locateButton').onclick=()=>{if(state.latest)state.map.setView([state.latest.lat,state.latest.lon],17);};
    $('requestStatusButton').onclick=()=>send({type:'request_status'});$('newSessionButton').onclick=()=>{if(confirm('Start a new session? Route, messages and incident markers will be cleared. Service and settings remain.'))send({type:'new_session'});};
    $('exportCsvButton').onclick=()=>exportData('csv');$('exportGpxButton').onclick=()=>exportData('gpx');$('enableMicButton').onclick=enableMic;$('enableMotionButton').onclick=enableMotion;$('wakeLockButton').onclick=toggleWakeLock;
    holdButton($('sosButton'),()=>queueCrew('SOS','Crew pressed SOS'));
    holdButton($('okButton'),()=>queueCrew('CREW_OK','Crew reports OK'));
    document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'&&state.wakeLock===null&&state.role==='tracker'){} });
    loadPending();
  }
  bind();
})();
