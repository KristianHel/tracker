'use strict';
const CACHE='tgr-wrt-phone-v4.4.1';
const APP_SHELL=['/track.html','/tracker.js','/styles.css','/tgr-wrt-wordmark.svg','/toyota-mark.svg'];
self.addEventListener('install',event=>{
  event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(APP_SHELL)).then(()=>self.skipWaiting()));
});
self.addEventListener('activate',event=>{
  event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('tgr-wrt-phone-')&&key!==CACHE).map(key=>caches.delete(key)))).then(()=>self.clients.claim()));
});
self.addEventListener('fetch',event=>{
  const request=event.request;
  if(request.method!=='GET')return;
  const url=new URL(request.url);
  if(url.origin!==self.location.origin||!APP_SHELL.includes(url.pathname))return;
  event.respondWith(fetch(request,{cache:'no-store'}).then(response=>{
    const copy=response.clone();
    caches.open(CACHE).then(cache=>cache.put(url.pathname,copy));
    return response;
  }).catch(()=>caches.match(url.pathname)));
});
