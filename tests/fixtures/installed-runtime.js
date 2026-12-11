const assert=require('node:assert/strict'),fixture=require('./runtime-fixture.js');
const folder=process.argv[2];
let f=fixture(folder);f.install();
assert.ok(f.ctx.OpenConnect);assert.equal(f.requests.length,0);
const looked=f.lookups;f.advance(60000);assert.equal(f.lookups,looked,'idle Settings never polls the app');
f.nativeSettings();const owner=f.ctx.OpenConnect,menus=f.ctx.OpenConnectSettings,dialogs=f.ctx.OpenConnectInstaller;
const callback=f.list.properties.selectCallback;
f.usb();assert.equal(f.requests.length,1);assert.match(f.requests[0].url,/:15557/);
assert.equal(f.requests[0].body.split('|')[3],'settings');
f.tap();assert.equal(f.requests.length,2,'Settings read starts while USB metadata remains pending');
assert.match(f.requests[1].url,/:15555/);assert.equal(f.requests[1].body.split('|')[3],'settings');
f.reply(f.requests[1],f.state());assert.equal(f.pages.length,1);f.endAnimations();
assert.equal(f.ctx.OpenConnect,owner);assert.equal(f.ctx.OpenConnectSettings,menus);assert.equal(f.ctx.OpenConnectInstaller,dialogs);
assert.equal(f.list.properties.selectCallback,callback);
f.advance(14000);assert.equal(f.ctx.OpenConnect,owner);assert.equal(f.pages.length,1);
f.reply(f.requests[0],f.metadata());f.advance(0);assert.equal(f.dialog,undefined,'USB does not show a Home popup over Settings');
f.closeUSB();f.advance(1100);assert.equal(f.ctx.OpenConnect,owner);assert.equal(f.list.properties.selectCallback,callback);
assert.equal(f.ctx.OpenConnectMaintenance,null);assert.equal(f.operation('dismiss').length,0,'physical removal is programmatic close');
for(const stage of [0]){
 f=fixture(folder);f.install();f.nativeSettings();const installed=f.ctx.OpenConnect,select=f.list.properties.selectCallback;
 f.usb(stage);f.closeUSB();f.flush();f.advance(0);
 assert.equal(f.ctx.OpenConnect,installed);assert.equal(f.list.properties.selectCallback,select);
 assert.equal(f.requests.length,0,'removed delayed popup does not begin a metadata read');
}
f=fixture(folder,{lateApp:true});f.install();f.nativeSettings();f.tap();f.reply(f.requests[0],f.state());assert.equal(f.pages.length,1);
f=fixture(folder);f.install();f.nativeSettings();f.tap();f.advance(12000);
assert.match(f.dialog.props.title,/Settings unavailable/);assert.equal(f.pages.length,0);
f=fixture(folder);f.install();f.nativeSettings();f.tap();f.homeScreen();f.advance(12000);assert.equal(f.dialog,undefined);
f=fixture(folder);f.install();assert.equal(f.ctx.OpenConnect.openSettings(),true);
assert.equal(f.requests[0].body.split('|')[3],'settings');f.reply(f.requests[0],f.state());f.advance(200);
assert.equal(f.pages.length,1);assert.ok(f.calls.some(c=>c[1]==='SelectSettings'));f.assertNative();
assert.equal([...f.timers.values()].filter(t=>t.repeat===200).length,0);
f=fixture(folder);f.install();f.ctx.OpenConnect.openSettings();f.nativeSettings();f.reply(f.requests[0],f.state());
assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0,'late open intent cannot move a user already elsewhere');
console.log('Installed Settings remains stable and independent through USB loading, slow verification and removal');

// Browser intervals remain registered while invoking their callback, so clearing
// oneself must win over rescheduling. This is also the real fromHome contract.
f=fixture(folder);let ticks=0;
const interval=f.ctx.setInterval(()=>{ticks++;f.ctx.clearInterval(interval);},200);
f.advance(1000);assert.equal(ticks,1);assert.equal(f.timers.has(interval),false);

function select(f,key,params){
 const p=f.pages.at(-1);
 assert.ok(p.list2Ctrl.dataList.items.some(r=>r.appData===key),`row ${String(key)} not present on active page`);
 p.list2Ctrl.selectCallback(p.list2Ctrl,key,params);
 f.endAnimations();
}
function warm(extra={}){
 const x=fixture(folder);x.install();x.nativeSettings();x.tap();x.reply(x.requests[0],x.state(extra));x.endAnimations();return x;
}
function identities(f,send){
 assert.equal(f.host.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.handleControllerEvent,f.oldInput);
 assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);assert.equal(f.fw.sendEventToMmui,send);
}
// A foreign admitted operation still owns input while its progress is suspended.
// A cached Settings tap must not install wrappers beneath resumed progress.
f=warm();f.homeScreen();const nativeSend=f.fw.sendEventToMmui;
f.usb();f.reply(f.requests.at(-1),f.metadata());f.advance(0);f.pick('install');
const write=f.operation('install')[0];assert.ok(write);f.nativeSettings();const count=f.pages.length;
f.tap();assert.equal(f.pages.length,count);assert.equal(f.host.handleControllerEvent,f.oldInput);assert.equal(f.fw.sendEventToMmui,nativeSend);
f.advance(1000);assert.equal(f.dialog,undefined,'USB progress resumes only at idle Home');
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.advance(1000);assert.equal(f.dialog.props.contentStyle,'style27');
f.ctx.OpenConnectMaintenance.close();identities(f,nativeSend);
f.reply(write,f.state({restart:true}));assert.equal(f.operation('restart').length,0,'closed epoch ignores late write reply');

// An unadmitted recovery read remains transparent to an existing custom page.
f=warm();const page=f.pages.at(-1),pageInput=f.host.handleControllerEvent,pageTransition=f.fw.common.getCommonTransitionData,pageSend=f.fw.sendEventToMmui;
f.usb();f.reply(f.requests.at(-1),f.metadata({pending:true}));f.advance(1000);
assert.equal(f.operation('recover').length,0);assert.equal(f.dialog,undefined);assert.equal(page.cleaned,undefined);
assert.equal(f.host.handleControllerEvent,pageInput);assert.equal(f.fw.common.getCommonTransitionData,pageTransition);assert.equal(f.fw.sendEventToMmui,pageSend);
f.homeScreen();f.advance(1000);assert.equal(f.operation('recover').length,1);f.ctx.OpenConnectMaintenance.close();
assert.equal(f.host.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);

// Retain installed preference coalescing across Back/re-entry and reconcile an
// uncertain ACK with a full read. A new desired value uses the reconciled fence.
f=warm();select(f,0);select(f,1);f.advance(250);
const first=f.operation('set')[0];assert.deepEqual(first.body.split('|').slice(1),[f.revision,'set','touch','0','1']);
select(f,0);f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
f.homeScreen();f.nativeSettings();f.tap();f.endAnimations();assert.equal(f.operation('set').length,1);
f.reply(first,null);const readback=f.requests.at(-1);assert.equal(readback.body.split('|')[3],'-');
f.reply(readback,f.state({touch:1,revision:'d'.repeat(64),restart:true}));
const second=f.operation('set')[1];assert.ok(second);assert.deepEqual(second.body.split('|').slice(1),['d'.repeat(64),'set','touch','1','0']);
f.reply(second,f.state({touch:0,revision:'e'.repeat(64),restart:false}));
f.reply(first,f.state({touch:1,revision:'d'.repeat(64),restart:true}));
f.reply(readback,f.state({touch:1,revision:'d'.repeat(64),restart:true}));
f.advance(1000);assert.equal(f.operation('set').length,2);assert.equal(f.operation('restart').length,0);
select(f,0);assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[0].image1,'radio');
f.homeScreen();assert.equal(f.ctx.OpenConnect.protected(),false);

// Keep installed import's unknown-ACK contract in the actual runtime, rather than
// retaining the unreachable duplicate implementation in USB maintenance.
const developer={developer:true,uart:0,ssh:0,uartCurrent:0,sshCurrent:0,key:'-',fingerprint:'-'};
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,1);f.reply(f.operation('import')[0],null);
assert.equal(f.requests.at(-1).body.split('|')[3],'-');
f.reply(f.requests.at(-1),f.state({...developer,key:'d'.repeat(64),fingerprint:Array(16).fill('aa').join(':'),revision:'e'.repeat(64)}));
assert.match(f.dialog.props.title,/Public key imported/);assert.equal(f.operation('import').length,1);assert.equal(f.operation('restart').length,0);f.pick('done');

// Installed maintenance and its dialog helper must yield to native SBN voice,
// resume the same operation and actually capture touch during visible progress.
for(const voice of ['Playing Prompt','Listening','Processing','Playing Terminating Prompt']){
 f=warm();select(f,'uninstall');f.fw.common._cachedVuiState=voice;f.pick('uninstall');
 assert.equal(f.operation('uninstall').length,0,'stale confirm cannot start during voice');
 f.fw.common._cachedVuiState='Idle';select(f,'uninstall');f.pick('uninstall');
 assert.equal(f.operation('uninstall').length,1);
 for(const type of ['mousedown','mouseup','click']){const event=f.touch(type);assert.equal(event.defaultPrevented,true);assert.equal(event.stopped,true);}
 assert.equal(f.calls.filter(c=>c[0]==='touch-target').length,0);
 f.fw.common._cachedVuiState=voice;f.reply(f.operation('uninstall')[0],f.state({installed:false,revision:'-',restart:true}));
 assert.equal(f.operation('restart').length,0);assert.equal(f.dialog,undefined);
 assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
 assert.equal(f.touch('click').stopped,undefined);
 f.fw.common._cachedVuiState='Idle';f.advance(250);assert.equal(f.operation('restart').length,1);
}
console.log('Installed regressions: interval cancellation, suspended ownership, exact restoration, saves/import ACKs, epoch and native touch/voice passed');

// Missing, explicitly refused and malformed acknowledgements each use one full
// read. Only a missing ACK with changed saved values can establish success.
for(const ack of [null,{ok:false,error:'stale_state'},{ok:true}]){
 f=warm();const send=f.oldSend;select(f,0);select(f,1);f.advance(250);
 f.reply(f.operation('set')[0],ack);assert.equal(f.requests.at(-1).body.split('|')[3],'-');
 f.reply(f.requests.at(-1),f.state({touch:1,revision:'d'.repeat(64)}));f.endAnimations();
 assert.equal(f.operation('set').length,1);assert.equal(f.operation('restart').length,0);
 if(ack===null){assert.equal(f.ctx.OpenConnect.protected(),true,'page still owns installed Settings');}
 else if(ack.ok===true)assert.match(f.pages.at(-1).list2Ctrl.title.text1,/Restart Mazda Connect/);
 // The Settings failure callback owns its UI. An extra runtime modal would
 // cover its transition restorer and reinstall a discarded page after Home.
 assert.equal(f.dialog,undefined);f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();identities(f,send);
 assert.equal(f.ctx.OpenConnect.protected(),!!(ack&&ack.ok===true),'malformed ACK retains unresolved claim');
}
f=warm();const failedSend=f.oldSend;select(f,0);select(f,1);f.advance(250);
f.reply(f.operation('set')[0],null);f.reply(f.requests.at(-1),f.state());f.endAnimations();
assert.match(f.pages.at(-1).list2Ctrl.title.text1,/Restart Mazda Connect/);assert.equal(f.dialog,undefined);
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();identities(f,failedSend);assert.equal(f.ctx.OpenConnect.protected(),true);

// Preserve the carplay-autoshow wire alias and its real uncertain-save readback.
f=warm();select(f,'carplay');select(f,2);select(f,1);f.pick('apply');f.advance(250);
assert.deepEqual(f.operation('set')[0].body.split('|').slice(2),['set','carplay-autoshow','0','1']);
f.reply(f.operation('set')[0],null);f.reply(f.requests.at(-1),f.state({carplayAutoshow:1,revision:'d'.repeat(64)}));
assert.equal(f.operation('set').length,1);f.homeScreen();assert.equal(f.ctx.OpenConnect.protected(),false);

// Installed admission precedes teardown, but no write may cross an ineligible
// progress surface. Here native voice starts as the owner's page is cleaned up.
f=warm();const ownerPage=f.pages.at(-1),cleanup=ownerPage.cleanUp;
ownerPage.cleanUp=function(){assert.ok(f.fw.common._openConnectOperation,'claim precedes page cleanup');cleanup.call(this);f.fw.common._cachedVuiState='Listening';};
select(f,'uninstall');f.pick('uninstall');assert.equal(ownerPage.cleaned,true);assert.equal(f.operation('uninstall').length,0);
assert.ok(f.fw.common._openConnectOperation);assert.equal(f.dialog,undefined);
f.advance(1000);assert.equal(f.operation('uninstall').length,0);f.fw.common._cachedVuiState='Idle';f.advance(250);
assert.equal(f.operation('uninstall').length,1);assert.equal(f.dialog.props.contentStyle,'style27');

// One shared restart/readback deadline bounds uncertainty; a late restart ACK
// cannot release the unresolved claim or send a second restart.
f=warm({restart:true});select(f,'restart');f.pick('restart');const reboot=f.operation('restart')[0];
f.reply(reboot,null);assert.equal(f.requests.at(-1).body.split('|')[3],'-');f.advance(12000);
assert.match(f.dialog.props.title,/Unable to confirm/);assert.equal(f.ctx.OpenConnect.protected(),true);
f.reply(reboot,f.state({restart:true}));f.advance(1000);assert.equal(f.operation('restart').length,1);
console.log('Retained installed contracts: refused/malformed ACKs, failure UI ownership, CarPlay wire alias, admission and shared restart deadline passed');

// Capture the store at the actual attach boundary without replacing its methods.
// A write invalidates an older in-flight refresh before that refresh can change
// cache or notify its queued subscribers, even if it replies after the write ACK.
f=fixture(folder);f.install(1);
const settingsScript=f.scripts.find(n=>n.src.endsWith('/settings.js'));f.deliver(settingsScript,false);
let store;const attach=f.ctx.OpenConnectSettings.attach;
f.ctx.OpenConnectSettings.attach=function(fw,app,actual){store=actual;return attach.apply(this,arguments);};settingsScript.onload();
store.refresh(()=>{});f.reply(f.requests[0],f.state());let obsolete=0;
store.refresh(()=>obsolete++);const staleRead=f.requests.at(-1);let written=0;
store.write('touch',0,1,actual=>{assert.equal(actual.touch,1);written++;});
f.reply(f.operation('set')[0],f.state({touch:1,revision:'d'.repeat(64)}));
f.reply(staleRead,f.state({touch:0,revision:f.revision}));
assert.equal(written,1);assert.equal(obsolete,0);assert.equal(store.read().touch,1);assert.equal(store.read().revision,'d'.repeat(64));
// A fresh read's first subscriber can itself start a new epoch. Later subscribers
// to the invalidated read must not install a page or use its admission state.
store.refresh(()=>store.write('touch',1,0,()=>{}));store.refresh(()=>obsolete++);
f.reply(f.requests.at(-1),f.state({touch:1,revision:'d'.repeat(64)}));assert.equal(obsolete,0);assert.equal(f.operation('set').length,2);

// The stock SelectSettings event may fail to produce a Tab. Its bounded page
// waiter must cancel itself on exhaustion as well as on successful entry.
f=fixture(folder);f.install();f.fw.sendEventToMmui=(id,event)=>f.calls.push([id,event]);
f.ctx.OpenConnect.openSettings();f.reply(f.requests[0],f.state());f.advance(8000);
assert.equal(f.pages.length,0);assert.equal([...f.timers.values()].filter(t=>t.repeat===200).length,0);
console.log('Epoch regressions: stale refresh cache/subscribers are fenced; exhausted Home entry cancels its interval');

// A normal saved service reply unlocks Apply. A queued choice back to the
// applied value uses the first revision, then no longer needs a restart.
for(const queued of [false,true]){
 const row={id:'pandora',label:'Pandora',saved:1,current:1,enable:'Enable Pandora',disable:'Disable Pandora'};
 f=warm({services:[row]});select(f,'sources');
 select(f,'pandora',{additionalData:2});f.pick('apply');f.advance(250);
 const first=f.operation('set')[0];
 assert.deepEqual(first.body.split('|').slice(1),[f.revision,'set','pandora','1','0']);
 if(queued){select(f,'pandora',{additionalData:1});f.pick('apply');f.advance(250);}
 assert.equal(f.operation('set').length,1);
 f.reply(first,f.state({services:[{...row,saved:0}],revision:'d'.repeat(64),restart:true}));
 if(queued){
  const next=f.operation('set')[1];assert.ok(next);
  assert.deepEqual(next.body.split('|').slice(1),['d'.repeat(64),'set','pandora','0','1']);
  f.reply(next,f.state({services:[row]}));
 }
 const service=f.pages.at(-1).list2Ctrl.dataList.items.find(r=>r.appData==='pandora');
 assert.equal(/restart needed/.test(service.text1),!queued);
 f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
 const apply=f.pages.at(-1).list2Ctrl.dataList.items.find(r=>r.appData==='restart');
 assert.equal(apply.disabled,queued);
 assert.equal(f.operation('status').length,1,'confirmed saves do not fetch another view');
 assert.equal(f.operation('restart').length,0);
}

// Admission time and the backend's bounded reboot handoff have separate budgets.
// Exercise the real Settings owner with the current cohort's narrow ACK.
for(const delay of [0,11000]){
 f=warm({restart:true});select(f,'restart');f.pick('restart');
 const request=f.operation('restart')[0];f.advance(delay);
 f.reply(request,{ok:true,restarting:true});
 f.advance(1000);assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 f.advance(10999);assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 f.advance(1);assert.match(f.dialog.props.title,/Unable to confirm/);
 assert.equal(f.ctx.OpenConnect.protected(),true);assert.equal(f.operation('restart').length,1);
 f.reply(request,{ok:true,restarting:true});f.advance(1000);
 assert.equal(f.operation('restart').length,1);assert.match(f.dialog.props.title,/Unable to confirm/);
}
for(const answer of [null,{ok:false,error:'state_changed'},{ok:true,restarting:false},{ok:true},'legacy']){
 f=warm({restart:true});select(f,'restart');f.pick('restart');
 const request=f.operation('restart')[0];f.advance(11000);f.reply(request,answer==='legacy'?f.state({restart:true}):answer);
 assert.equal(f.requests.at(-1).body.split('|')[3],'-','restart uncertainty reads full physical state');
 f.advance(1000);assert.match(f.dialog.props.title,/Unable to confirm/);
 assert.equal(f.operation('restart').length,1);assert.equal(f.ctx.OpenConnect.protected(),true);
 f.reply(request,{ok:true,restarting:true});f.advance(15000);assert.equal(f.operation('restart').length,1);
}
console.log('Settings restart: late narrow ACK gets full handoff; negative/lost/malformed stays bounded without replay');
f=warm({restart:true});select(f,'restart');f.pick('restart');
const silentRestart=f.operation('restart')[0];f.advance(12000);
assert.equal(silentRestart.aborted,true);assert.match(f.dialog.props.title,/Unable to confirm/);
f.reply(silentRestart,{ok:true,restarting:true});f.advance(15000);
assert.equal(f.operation('restart').length,1);assert.equal(f.ctx.OpenConnect.protected(),true);

// Uninstall proof can arrive at the end of its readback window. Restart gets
// its own admission window when progress can actually send, even after VUI.
for(const pause of [0,15000]){
 f=warm();select(f,'uninstall');f.pick('uninstall');
 f.reply(f.operation('uninstall')[0],null);const proof=f.requests.at(-1);
 assert.equal(proof.body.split('|')[3],'-');f.advance(11000);
 if(pause)f.fw.common._cachedVuiState='Listening';
 f.reply(proof,f.state({installed:false,retained:false,revision:'-',restart:true}));
 if(pause){
  assert.equal(f.operation('restart').length,0);f.advance(pause);
  f.fw.common._cachedVuiState='Idle';f.advance(1000);
 }
 const request=f.operation('restart')[0];assert.ok(request);
 f.advance(11000);assert.equal(request.aborted,undefined);
 f.reply(request,{ok:true,restarting:true});f.advance(1000);
 assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 assert.equal(f.operation('uninstall').length,1);assert.equal(f.operation('restart').length,1);
}
// Full readback can prove Uninstall, never the restart that follows it.
for(const answer of [null,{ok:false,error:'state_changed'},{ok:true}]){
 f=warm();select(f,'uninstall');f.pick('uninstall');
 const removed=f.state({installed:false,retained:false,revision:'-',restart:true});
 f.reply(f.operation('uninstall')[0],removed);const restart=f.operation('restart')[0];
 f.advance(1000);f.reply(restart,answer);const readback=f.requests.at(-1);
 assert.equal(readback.body.split('|')[3],'-');f.reply(readback,removed);
 assert.match(f.dialog.props.title,answer&&answer.ok===false?/Unable to finish/:/Unable to confirm/);
 const feedback=f.dialog;f.reply(restart,{ok:true,restarting:true});f.reply(readback,removed);f.advance(15000);
 assert.equal(f.dialog,feedback);assert.equal(f.operation('restart').length,1);
 assert.equal(f.ctx.OpenConnect.protected(),!(answer&&answer.ok===false));
}
console.log('Settings restart owns a fresh send deadline after late write proof/VUI; completed readback cannot prove reboot');

// Uncertain saves belong to the Settings page, with the same restart guidance
// on re-entry. Drive the real mutation, readback deadline and native callbacks.
for(const op of ['set','import'])for(const leave of [false,true]){
 f=warm(developer);const send=f.oldSend;
 if(op==='set'){select(f,0);select(f,1);f.advance(250);}
 else{select(f,'developer');select(f,'import');f.pick('import');}
 const mutation=f.operation(op)[0],lostAt=f.now;
 f.reply(mutation,null);const read=f.requests.at(-1);
 if(leave){f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();}
 f.advance(11999);
 if(op==='import'&&!leave)assert.equal(f.dialog.props.text1,'Importing public key');
 else assert.equal(f.dialog,undefined);
 if(!leave)assert.doesNotMatch(f.pages.at(-1).list2Ctrl.title.text1,/Restart Mazda Connect/);
 f.advance(1);f.endAnimations();assert.equal(f.now-lostAt,12000);
 assert.equal(f.dialog,undefined,'page feedback never gets an extra runtime modal');
 assert.equal(f.operation(op).length,1);assert.equal(read.aborted,true);
 if(!leave){
  assert.match(f.pages.at(-1).list2Ctrl.title.text1,/Restart Mazda Connect/);
  f.tap();assert.equal(f.dialog,undefined,'an active failure page owns its feedback');
  select(f,0);assert.equal(f.fw.common._openConnectPage,undefined);
 }
 f.homeScreen();identities(f,send);f.nativeSettings();const count=f.requests.length,start=f.now;
 f.tap();assert.equal(f.now-start,0);assert.equal(f.requests.length,count);
 assert.match(f.dialog.props.text1,/Restart Mazda Connect before making more changes/);
 const guidance=f.dialog;f.tap();assert.equal(f.dialog,guidance,'repeat taps share one modal');
 f.reply(mutation,f.state({touch:1,key:'d'.repeat(64),revision:'e'.repeat(64)}));
 f.reply(read,f.state({touch:1,key:'d'.repeat(64),revision:'e'.repeat(64)}));
 f.advance(60000);assert.equal(f.dialog,guidance);assert.equal(f.requests.length,count);
 f.fw.common.getCommonTransitionData();assert.equal(guidance.destroyed,true);identities(f,send);
 guidance.props.defaultSelectCallback(guidance,'done');assert.equal(f.dialog,undefined);
 f.tap();assert.match(f.dialog.props.text1,/Restart Mazda Connect before making more changes/);
 f.pick('done');assert.equal(f.ctx.OpenConnect.protected(),true);assert.equal(f.operation(op).length,1);
}
// Import failure belongs to the live preference session, including a different
// page opened before the reply was lost. Queued values must not replace it.
for(const navigation of ['back','reenter','queued']){
 f=warm(developer);select(f,'developer');
 if(navigation==='queued'){
  select(f,'uart',{additionalData:1});f.pick('enable');
  select(f,'import');f.pick('import');
  const setOp=f.operation('set')[0];
  f.reply(setOp,f.state({...developer,uart:1,restart:true}));
  const mutation=f.operation('import')[0];
  f.reply(mutation,null);const read=f.requests.at(-1);
  f.advance(12000);f.endAnimations();
  assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect',navigation);
  assert.equal(f.operation('import').length,1);assert.equal(f.operation('set').length,1);
  assert.equal(f.ctx.OpenConnect.protected(),true);assert.equal(f.dialog,undefined);
  f.reply(mutation,f.state({...developer,uart:1,key:'d'.repeat(64),revision:'e'.repeat(64)}));
  f.reply(read,f.state({...developer,uart:1,key:'d'.repeat(64),revision:'e'.repeat(64)}));
  f.advance(1000);assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect');
  assert.equal(f.operation('set').length,1);assert.equal(f.operation('restart').length,0);
  continue;
 }
 select(f,'import');f.pick('import');
 const mutation=f.operation('import')[0];
 if(navigation==='back'){
  f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
 }else{
  f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
  f.nativeSettings();f.tap();f.endAnimations();
 }
 f.reply(mutation,null);const read=f.requests.at(-1);
 f.advance(12000);f.endAnimations();
 assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect',navigation);
 assert.equal(f.operation('import').length,1);assert.equal(f.operation('set').length,0);
 assert.equal(f.ctx.OpenConnect.protected(),true);assert.equal(f.dialog,undefined);
 f.reply(mutation,f.state({...developer,key:'d'.repeat(64),revision:'e'.repeat(64)}));
 f.reply(read,f.state({...developer,key:'d'.repeat(64),revision:'e'.repeat(64)}));
 f.advance(1000);assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect');
 assert.equal(f.operation('set').length,0);assert.equal(f.operation('restart').length,0);
}
// Definite input refusal retains key-specific help and permits another action.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
f.reply(f.operation('import')[0],{ok:false,error:'invalid_public_key'});f.reply(f.requests.at(-1),f.state(developer));
assert.equal(f.dialog.props.title,'Key could not be imported');assert.match(f.dialog.props.text1,/open-connect.pub/);
f.pick('done');select(f,'import');f.pick('import');assert.equal(f.operation('import').length,2);
// A selected old client can receive a definite restart-required refusal after
// Update. Give restart guidance while retaining a usable Apply action.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
f.reply(f.operation('import')[0],{ok:false,error:'restart_required'});
f.reply(f.requests.at(-1),f.state({...developer,restart:true}));f.endAnimations();
assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect');
assert.equal(f.dialog,undefined);
assert.equal(f.operation('import').length,1);assert.equal(f.operation('set').length,0);
select(f,0);assert.equal(f.ctx.OpenConnect.protected(),false);f.tap();f.endAnimations();select(f,'restart');
assert.equal(f.dialog.props.title,'Apply changes?');f.pick('restart');
assert.equal(f.operation('restart').length,1);assert.equal(f.operation('import').length,1);
// An unavailable first read remains a normal retry, with no mutation fence.
f=fixture(folder);f.install();f.nativeSettings();f.tap();f.advance(12000);
assert.match(f.dialog.props.text1,/could not be reached. Try again/);f.pick('done');
const retry=f.requests.length;f.tap();assert.equal(f.requests.length,retry+1);f.reply(f.requests.at(-1),f.state());
assert.ok(f.fw.common._openConnectPage);assert.equal(f.dialog,undefined);assert.equal(f.operation('set').length,0);
// Stale save refusal while Uninstall is queued must cancel Uninstall rather than remove a newer revision.
f=warm({touch:1,touchCurrent:1,warning:1,warningCurrent:1,restart:false});
select(f,0);select(f,0);assert.equal(f.operation('set').length,1);
f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
select(f,'uninstall');f.pick('uninstall');
assert.equal(f.dialog.props.text1,'Removing Open Connect');assert.equal(f.operation('uninstall').length,0);
f.reply(f.operation('set')[0],{ok:false,error:'stale_state'});
f.reply(f.requests.at(-1),f.state({touch:1,touchCurrent:1,warning:1,warningCurrent:1,revision:'b'.repeat(64)}));
f.endAnimations();
assert.equal(f.operation('uninstall').length,0,'stale refusal must never authorize uninstall of a newer revision');
assert.equal(f.dialog,undefined);
assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Change could not be confirmed');
// Declined native progress control must prevent key import and queued Apply changes from sending.
f=warm(developer);select(f,'developer');
const origCreate=f.fw.instantiateControl;
f.fw.instantiateControl=function(a,c,k,p){
 if(k==='Dialog3Ctrl'&&p&&p.text1==='Importing public key')return null;
 return origCreate.apply(this,arguments);
};
select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,0,'declined progress dialog must block import');
assert.equal(f.dialog,undefined);
// Refused key import after leaving and re-entering Settings must cancel queued Uninstall.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,1);
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
select(f,'uninstall');f.pick('uninstall');
assert.equal(f.dialog.props.text1,'Removing Open Connect');assert.equal(f.operation('uninstall').length,0);
f.reply(f.operation('import')[0],{ok:false,error:'stale_state'});
f.reply(f.requests.at(-1),f.state({...developer,revision:'c'.repeat(64)}));
f.endAnimations();
assert.equal(f.operation('uninstall').length,0,'refused import must never release queued uninstall against a newer revision');
assert.equal(f.dialog,undefined);
// Lost Set ACK reconciled via readback with unrelated changes preserves preference reconciliation
// while cancelling queued Uninstall so the user must freshly confirm against the new revision.
f=warm({touch:1,touchCurrent:1,warning:1,warningCurrent:1,restart:false});
select(f,0);select(f,0);assert.equal(f.operation('set').length,1);
f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
select(f,'uninstall');f.pick('uninstall');
assert.equal(f.dialog.props.text1,'Removing Open Connect');assert.equal(f.operation('uninstall').length,0);
f.reply(f.operation('set')[0],null);
f.reply(f.requests.at(-1),f.state({touch:0,touchCurrent:1,warning:0,warningCurrent:1,restart:true,revision:'d'.repeat(64)}));
f.endAnimations();
assert.equal(f.operation('uninstall').length,0,'unacknowledged readback must never transfer uninstall confirmation to an unrelated revision');
assert.equal(f.dialog,undefined);
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Show','preference reconciliation stays intact');
// An open Uninstall prompt opened BEFORE lost-ACK Set readback must be invalidated and page refreshed.
f=warm({touch:1,touchCurrent:1,warning:1,warningCurrent:1,restart:false});
select(f,0);select(f,0);assert.equal(f.operation('set').length,1);
f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
select(f,'uninstall');const openPrompt=f.dialog;assert.equal(openPrompt.props.buttonConfig.button2.appData,'uninstall');
f.reply(f.operation('set')[0],null);
f.reply(f.requests.at(-1),f.state({touch:0,touchCurrent:1,warning:0,warningCurrent:1,restart:true,revision:'e'.repeat(64)}));
f.endAnimations();
assert.equal(openPrompt.destroyed,true,'reconciliation must invalidate an open Uninstall prompt');
assert.equal(f.dialog,undefined);
assert.equal(f.operation('uninstall').length,0);
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Show','root page refreshes to reconciled values');
// An open Uninstall prompt opened BEFORE lost-ACK Import readback (after Home+re-entry) must also be invalidated.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,1);
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
select(f,'uninstall');const importPrompt=f.dialog;assert.equal(importPrompt.props.buttonConfig.button2.appData,'uninstall');
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,key:'f'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),warning:0,revision:'f'.repeat(64)}));
f.endAnimations();
assert.equal(importPrompt.destroyed,true,'reconciled import must invalidate an open Uninstall prompt');
assert.equal(f.dialog,undefined);
assert.equal(f.operation('uninstall').length,0);
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Show');
// A refused Import while an unsent touch draft is displayed on Root must immediately revert the visible label.
f=warm({...developer,touch:1,touchCurrent:1});select(f,'developer');select(f,'import');f.pick('import');
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
select(f,0);select(f,0);f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[0].label1,'Factory behavior');
f.reply(f.operation('import')[0],{ok:false,error:'invalid_public_key'});
f.reply(f.requests.at(-1),f.state({...developer,touch:1,touchCurrent:1}));
f.endAnimations();
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[0].label1,'Always enabled','discarded draft must revert visibly immediately');
// Already-confirmed Uninstall followed by lost Import ACK readback must cancel Uninstall and refresh Root.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,1);
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
select(f,'uninstall');f.pick('uninstall');
assert.equal(f.dialog.props.text1,'Removing Open Connect');assert.equal(f.operation('uninstall').length,0);
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,key:'f'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),warning:0,revision:'f'.repeat(64)}));
f.endAnimations();
assert.equal(f.operation('uninstall').length,0,'reconciled import must cancel already-confirmed uninstall');
assert.equal(f.dialog,undefined);
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Show');
// Queued Apply behind lost Import ACK whose readback clears restart must refresh Root to the reconciled values.
f=warm({...developer,warning:1,warningCurrent:0,restart:true});select(f,'developer');select(f,'import');f.pick('import');
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Skip');
select(f,'restart');f.pick('restart');assert.equal(f.dialog.props.text1,'Applying changes');
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),warning:0,warningCurrent:0,restart:false,revision:'e'.repeat(64)}));
f.endAnimations();
assert.equal(f.operation('restart').length,0);assert.equal(f.dialog,undefined);
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[1].label1,'Show','root must refresh after queued Apply closes');
// Reconciled Set/Import or refused Import arriving during native voice retires stale page rather than leaving stale labels.
for(const mode of ['set-rec','import-rec','import-refuse']){
 f=warm({...developer,touch:1,touchCurrent:1,warning:1,warningCurrent:1});
 if(mode==='set-rec'){
  select(f,0);select(f,0);f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
 }else{
  select(f,'developer');select(f,'import');f.pick('import');
  f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
  f.nativeSettings();f.tap();f.endAnimations();
  if(mode==='import-refuse'){select(f,0);select(f,0);f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();}
 }
 f.fw.common._cachedVuiState='Listening';
 const op=mode==='set-rec'?f.operation('set')[0]:f.operation('import')[0];
 f.reply(op,mode==='import-refuse'?{ok:false,error:'invalid_public_key'}:null);
 f.reply(f.requests.at(-1),f.state(mode==='import-refuse'?{...developer,touch:1,touchCurrent:1,warning:1,warningCurrent:1}:
  {...developer,touch:0,touchCurrent:1,warning:0,warningCurrent:1,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 f.fw.common._cachedVuiState='Idle';
 assert.equal(f.fw.common._openConnectPage,undefined,mode+' must retire stale page when voice owns screen');
}
// Deferred sync behind Apply when native voice starts AFTER readback and BEFORE the queued Set ACK must still retire stale page.
f=warm({...developer,touch:1,touchCurrent:1,warning:1,warningCurrent:1,restart:false});
select(f,'developer');select(f,'import');f.pick('import');
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();
select(f,0);select(f,0);f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
select(f,'restart');f.pick('restart');assert.equal(f.dialog.props.text1,'Applying changes');
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,touch:1,touchCurrent:1,warning:0,warningCurrent:1,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
const queuedSet=f.operation('set')[0];assert.ok(queuedSet);
f.fw.common._cachedVuiState='Listening';
f.reply(queuedSet,f.state({...developer,touch:0,touchCurrent:1,warning:0,warningCurrent:1,restart:true,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'f'.repeat(64)}));
f.fw.common._cachedVuiState='Idle';
assert.equal(f.fw.common._openConnectPage,undefined,'deferred sync must retire stale page when voice starts before queued Set ACK');
// Reconciled Import while staying on Developer options must rebuild Developer options only once, focused on Import.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
const pagesBefore=f.pages.length;
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
assert.equal(f.pages.length,pagesBefore+1,'reconciled Import on Developer page must render once, not twice');
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[f.pages.at(-1).list2Ctrl.focussedItem].appData,'import');
// Touch-cancelling Import progress during voice, then Back -> Apply or Uninstall in the SAME session:
// successful Import ACK must not close the newer progress dialog or cancel the queued action.
for(const action of ['restart','uninstall']){
 f=warm({...developer,warning:1,warningCurrent:0,restart:true});select(f,'developer');select(f,'import');f.pick('import');
 f.fw.common._cachedVuiState='Listening';
 f.touch('mousedown');
 f.fw.common._cachedVuiState='Idle';
 assert.equal(f.dialog,undefined);
 f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
 select(f,action);f.pick(action);
 assert.equal(f.operation(action).length,0);
 f.reply(f.operation('import')[0],f.state({...developer,warning:1,warningCurrent:0,restart:true,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 assert.equal(f.operation(action).length,1,'same-session '+action+' must proceed after touch-cancelled Import ACK');
}
// Reconciled Import after touch-cancelling progress during Listening -> Idle must still render Developer page only once, focused on Import.
f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
f.fw.common._cachedVuiState='Listening';
f.touch('mousedown');
f.fw.common._cachedVuiState='Idle';
const pagesAfterCancel=f.pages.length;
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
assert.equal(f.pages.length,pagesAfterCancel+1,'reconciled Import after progress dismissal must render Developer page once');
assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[f.pages.at(-1).list2Ctrl.focussedItem].appData,'import');
// An open second Developer confirmation must be retired before presenting Import result,
// keeping late selection inert and restoring Home transition callbacks cleanly.
for(const kind of ['ack','reconcile','refuse']){
 f=warm(developer);
 select(f,'developer');select(f,'import');f.pick('import');
 f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
 select(f,'import');const staleConfirm=f.dialog;assert.equal(staleConfirm.props.title,'Import public key?');
 const op=f.operation('import')[0];
 const okState=f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)});
 if(kind==='ack'){f.reply(op,okState);}
 else if(kind==='reconcile'){f.reply(op,null);f.reply(f.requests.at(-1),okState);}
 else{f.reply(op,{ok:false,error:'invalid_public_key'});f.reply(f.requests.at(-1),f.state(developer));}
 assert.equal(staleConfirm.destroyed,true,kind+' must retire stale confirmation before presenting result');
 assert.equal(f.dialog.props.title,kind==='refuse'?'Key could not be imported':'Public key imported');
 staleConfirm.props.defaultSelectCallback(staleConfirm,'import');
 assert.equal(f.operation('import').length,1,'late selection on retired confirmation must stay inert');
 f.fw.sendEventToMmui('common','Global.IntentHome');
 assert.equal(f.dialog,undefined);
 assert.equal(f.fw.common.getCommonTransitionData.name,'oldTransition','Home must restore original transition callback');
}
// Direct Import ACK after Home/re-entry OR while voice resumes must invalidate a stale second Import prompt.
for(const path of ['reenter','voice']){
 f=warm(developer);select(f,'developer');select(f,'import');f.pick('import');
 if(path==='reenter'){
  f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
  f.nativeSettings();f.tap();f.endAnimations();select(f,'developer');
 }else{
  f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
 }
 select(f,'import');const secondPrompt=f.dialog;assert.equal(secondPrompt.props.title,'Import public key?');
 if(path==='voice')f.fw.common._cachedVuiState='Listening';
 f.reply(f.operation('import')[0],f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 if(path==='voice')f.fw.common._cachedVuiState='Idle';
 assert.equal(secondPrompt.destroyed,true,path+' direct Import ACK must retire stale confirmation');
 secondPrompt.props.defaultSelectCallback(secondPrompt,'import');
 assert.equal(f.operation('import').length,1,path+' retired prompt must not send a second Import');
}
// Retiring an open Enable UART? or Enable SSH? prompt on Import completion builds Developer options only once.
for(const toggleItem of ['uart','ssh']){
 const baseState=toggleItem==='ssh'?{...developer,key:'a'.repeat(64),fingerprint:Array(16).fill('cd').join(':')}:developer;
 for(const kind of ['ack','reconcile','refuse']){
  f=warm(baseState);select(f,'developer');select(f,'import');f.pick('import');
  f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
  select(f,toggleItem,{additionalData:1});assert.match(f.dialog.props.title,new RegExp('Enable '+toggleItem.toUpperCase()+'\\?'));
  const beforePages=f.pages.length;
  const op=f.operation('import')[0];
  const okState=f.state({...baseState,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)});
  if(kind==='ack'){f.reply(op,okState);}
  else if(kind==='reconcile'){f.reply(op,null);f.reply(f.requests.at(-1),okState);}
  else{f.reply(op,{ok:false,error:'invalid_public_key'});f.reply(f.requests.at(-1),f.state(baseState));}
  assert.equal(f.pages.length,beforePages+1,toggleItem+'/'+kind+' must build Developer options once');
  assert.equal(f.pages.at(-1).list2Ctrl.dataList.items[f.pages.at(-1).list2Ctrl.focussedItem].appData,'import');
 }
}
// Late direct Import ACK while viewing Touchscreen (Always disabled) preserves focus on Always disabled;
// selecting the focused row sends zero writes.
f=warm({...developer,touch:2,touchCurrent:2});select(f,'developer');select(f,'import');f.pick('import');
f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
f.nativeSettings();f.tap();f.endAnimations();select(f,0);
assert.equal(f.pages.at(-1).list2Ctrl.focussedItem,2);
f.reply(f.operation('import')[0],f.state({...developer,touch:2,touchCurrent:2,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
const touchPage=f.pages.at(-1).list2Ctrl;
assert.equal(touchPage.focussedItem,2,'sync refresh must preserve focused Touchscreen choice');
select(f,touchPage.dataList.items[touchPage.focussedItem].appData);
assert.equal(f.operation('set').length,0,'selecting already-active focused choice must send zero writes');
// Retiring an open Wireless CarPlay or CarPlay Autoshow prompt on late Import ACK builds the page only once.
for(const cp of ['wireless','autoshow']){
 f=warm({...developer,wireless:0,wirelessCurrent:0,wirelessFactory:false,carplayAutoshow:0,carplayAutoshowCurrent:0});
 select(f,'developer');select(f,'import');f.pick('import');
 f.fw.sendEventToMmui('common','Global.IntentHome');f.homeScreen();
 f.nativeSettings();f.tap();f.endAnimations();select(f,'carplay');
 if(cp==='wireless'){select(f,'wireless',{additionalData:1});assert.equal(f.dialog.props.title,'Enable Wireless CarPlay?');}
 else{select(f,2);select(f,1);assert.equal(f.dialog.props.title,'Automatically show CarPlay?');}
 const beforeCp=f.pages.length;
 f.reply(f.operation('import')[0],f.state({...developer,wireless:0,wirelessCurrent:0,wirelessFactory:false,carplayAutoshow:0,carplayAutoshowCurrent:0,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 assert.equal(f.pages.length,beforeCp+1,cp+' prompt retirement on sync must render once');
 assert.equal(f.dialog,undefined);
}
// Touch-cancelling Import #1 and queuing Import #2 on Developer options keeps Import #2's progress active
// by identity with zero page builds when Import #1 finishes, sends Import #2, and presents Import #2's result cleanly.
f=warm({...developer});select(f,'developer');select(f,'import');f.pick('import');
assert.equal(f.operation('import').length,1);
f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
assert.equal(f.dialog,undefined);
select(f,'import');f.pick('import');
const secondWait=f.dialog,beforeFirstReply=f.pages.length;
assert.equal(secondWait.props.text1,'Importing public key');
assert.equal(f.operation('import').length,1);
f.reply(f.operation('import')[0],f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
assert.equal(f.dialog,secondWait,'queued Import #2 progress must keep exact dialog identity when Import #1 finishes');
assert.equal(f.pages.length,beforeFirstReply,'Import #1 handoff must build zero templates behind Import #2 progress');
assert.equal(f.operation('import').length,2,'queued Import #2 must start after Import #1 finishes');
f.reply(f.operation('import')[1],f.state({...developer,key:'f'.repeat(64),fingerprint:Array(16).fill('cd').join(':'),revision:'f'.repeat(64)}));
assert.equal(f.dialog.props.title,'Public key imported');
assert.ok(f.dialog.props.text1.includes('cd:cd:cd'));
// If queued Import #2 fails via restart_required or 12 s readback timeout, Settings must build
// exactly one Restart Mazda Connect guidance template and retain its incoming slide animation.
for(const mode of ['restart_required','timeout']){
 f=warm({...developer});
 f.fw._offscreenTemplateParent={appendChild(n){n.parentNode=this;},removeChild(n){n.parentNode=null;}};
 select(f,'developer');select(f,'import');f.pick('import');
 f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
 select(f,'import');f.pick('import');
 const w2=f.dialog,pagesAtHandoff=f.pages.length;
 f.reply(f.operation('import')[0],f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 assert.equal(f.dialog,w2);assert.equal(f.pages.length,pagesAtHandoff);
 assert.equal(f.operation('import').length,2);
 if(mode==='restart_required'){
  f.reply(f.operation('import')[1],{ok:false,error:'restart_required'});
  f.reply(f.requests.at(-1),f.state({...developer,key:'e'.repeat(64),fingerprint:Array(16).fill('ab').join(':'),revision:'e'.repeat(64)}));
 }else{
  f.reply(f.operation('import')[1],null);
  f.advance(12000);
 }
 assert.equal(f.pages.length,pagesAtHandoff+1,mode+': failure must build Restart Mazda Connect exactly once');
 const guidance=f.pages.at(-1);
 assert.equal(guidance.cleaned,undefined);
 assert.equal(guidance.list2Ctrl.title.text1,'Restart Mazda Connect');
 assert.ok(guidance.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),mode+': incoming slide class must remain active');
 f.endAnimations();
 assert.equal(guidance.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),false);
}
// A second preference save failing behind queued Apply changes or Import public key after the first
// save reconciles must build Restart Mazda Connect once, retain and complete its slide, and send zero queued actions.
for(const action of ['restart','import']){
 for(const mode of ['restart_required','timeout']){
  f=warm({...developer,touch:0,touchCurrent:0,uart:0,uartCurrent:0});
  f.fw._offscreenTemplateParent={appendChild(n){n.parentNode=this;},removeChild(n){n.parentNode=null;}};
  if(action==='restart'){
   select(f,0);select(f,1);select(f,2);
   f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
   select(f,'restart');f.pick('restart');
  }else{
   select(f,'developer');select(f,'uart',{additionalData:1});f.pick('enable');
   select(f,'uart',{additionalData:2});
   select(f,'import');f.pick('import');
  }
  const waitDlg=f.dialog,pagesBefore=f.pages.length;
  assert.equal(f.operation('set').length,1);
  f.reply(f.operation('set')[0],null);
  const mid=action==='restart'
   ?f.state({...developer,touch:1,touchCurrent:0,restart:true,revision:'d'.repeat(64)})
   :f.state({...developer,uart:1,uartCurrent:0,restart:true,revision:'d'.repeat(64)});
  f.reply(f.requests.at(-1),mid);
  assert.equal(f.dialog,waitDlg,action+'/'+mode+': progress dialog stays open across reconciled save #1');
  assert.equal(f.pages.length,pagesBefore,action+'/'+mode+': reconciled save #1 builds zero pages behind progress');
  assert.equal(f.operation('set').length,2);
  if(mode==='restart_required'){
   f.reply(f.operation('set')[1],{ok:false,error:'restart_required'});
   f.reply(f.requests.at(-1),mid);
  }else{
   f.reply(f.operation('set')[1],null);
   f.advance(12000);
  }
  assert.equal(f.pages.length,pagesBefore+1,action+'/'+mode+': failed save #2 must build guidance once');
  const g=f.pages.at(-1);
  assert.equal(g.cleaned,undefined);
  assert.equal(g.list2Ctrl.title.text1,'Restart Mazda Connect');
  assert.ok(g.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),action+'/'+mode+': incoming slide must remain active');
  f.endAnimations();
  assert.equal(g.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),false);
  assert.equal(f.operation(action).length,0,action+'/'+mode+': failed save #2 must send zero queued actions');
 }
}
// A refused Import whose full status read confirms conflict:true while Apply changes or Uninstall is queued
// must build Change could not be confirmed once, retain and complete its slide, and send zero maintenance requests.
for(const action of ['restart','uninstall']){
 f=warm({...developer,touch:1,touchCurrent:0,restart:true});
 f.fw._offscreenTemplateParent={appendChild(n){n.parentNode=this;},removeChild(n){n.parentNode=null;}};
 select(f,'developer');select(f,'import');f.pick('import');
 assert.equal(f.operation('import').length,1);
 f.fw.common._cachedVuiState='Listening';f.touch('mousedown');f.fw.common._cachedVuiState='Idle';
 f.fw.sendEventToMmui('common','Global.GoBack');f.endAnimations();
 select(f,action);f.pick(action);
 const pagesBefore=f.pages.length;
 f.reply(f.operation('import')[0],{ok:false,error:'state_changed'});
 f.reply(f.requests.at(-1),f.state({...developer,conflict:true,installedVersion:'-',restart:true}));
 assert.equal(f.dialog,undefined);
 assert.equal(f.pages.length,pagesBefore+1,action+': conflict readback must build guidance once');
 const g=f.pages.at(-1);
 assert.equal(g.cleaned,undefined);
 assert.equal(g.list2Ctrl.title.text1,'Change could not be confirmed');
 assert.ok(g.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),action+': incoming slide must remain active');
 f.endAnimations();
 assert.equal(g.divElt.classes.has('Transitions_slideInRightTmpltWithStatusLeftBtn_0_400'),false);
 assert.equal(f.operation(action).length,0,action+': conflict readback must send zero maintenance requests');
}
// Same conflict readback while staying on Developer options must show Change could not be confirmed without
// layering the unrelated invalid-key help dialog on top.
f=warm({...developer,touch:1,touchCurrent:0,restart:true});
f.fw._offscreenTemplateParent={appendChild(n){n.parentNode=this;},removeChild(n){n.parentNode=null;}};
select(f,'developer');select(f,'import');f.pick('import');
const devPages=f.pages.length;
f.reply(f.operation('import')[0],{ok:false,error:'state_changed'});
f.reply(f.requests.at(-1),f.state({...developer,conflict:true,installedVersion:'-',restart:true}));
assert.equal(f.pages.length,devPages+1);
assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Change could not be confirmed');
assert.equal(f.dialog,undefined,'conflict guidance on Developer options must not show invalid-key dialog');
f.endAnimations();

// Issue #130: exportPrefs and importPrefs wire framing and lost-ACK reconciliation.
f=warm({...developer,touch:1,touchCurrent:1,restart:false});
select(f,'backup');select(f,'exportPrefs');f.pick('export');
assert.equal(f.operation('export')[0].body,`${f.token}|${'b'.repeat(64)}|export|prefs|-|-`);
// Lost ACK on export never falsely reconciles as success.
f.reply(f.operation('export')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,touch:1,touchCurrent:1,restart:false}));
assert.equal(f.pages.at(-1).list2Ctrl.title.text1,'Restart Mazda Connect');
// Developer options -> Export diagnostic log wire framing.
f=warm({...developer,touch:1,touchCurrent:1,restart:false});
select(f,'developer');select(f,'exportDiag');f.pick('export');
assert.equal(f.operation('export')[0].body,`${f.token}|${'b'.repeat(64)}|export|diag|-|-`);
f.reply(f.operation('export')[0],f.state({...developer,touch:1,touchCurrent:1,restart:false}));
assert.equal(f.dialog.props.title,'Diagnostic log exported');
f.pick('ok');
f=warm({...developer,touch:1,touchCurrent:1,restart:false});
select(f,'backup');select(f,'importPrefs');f.pick('import');
assert.equal(f.operation('import')[0].body,`${f.token}|${'b'.repeat(64)}|import|prefs|-|-`);
// Lost ACK on import|prefs reconciles when revision changes.
const nextRev='d'.repeat(64);
f.reply(f.operation('import')[0],null);
f.reply(f.requests.at(-1),f.state({...developer,revision:nextRev,touch:2,touchCurrent:1,restart:true}));
assert.equal(f.dialog.props.title,'Preferences imported');
console.log('Unconfirmed preference/import saves show restart guidance at 12 s and immediately on re-entry; late replies stay inert');

// openSettings() must return false cleanly when _currTmpltInstance is null.
f=fixture(folder);f.install();
f.fw._currTmpltInstance=null;
assert.equal(f.ctx.OpenConnect.openSettings(),false);
assert.equal(f.ctx.OpenConnect.autoshowState(),0);

// Navigating away during openSettings() cold refresh must clear openIntent immediately
// (not latch autoshowState()===2 for 12 s or make a later openSettings() a silent no-op).
f=fixture(folder);f.install();
assert.equal(f.ctx.OpenConnect.openSettings(),true);
assert.equal(f.ctx.OpenConnect.autoshowState(),2);
f.nativeSettings();
f.reply(f.requests.at(-1),f.state());
assert.equal(f.ctx.OpenConnect.autoshowState(),0,'away-from-Home refresh clears openIntent immediately');
assert.equal(f.pages.length,0);
f.homeScreen();
assert.equal(f.ctx.OpenConnect.openSettings(),true,'subsequent openSettings() works cleanly');
f.advance(200);
assert.equal(f.pages.length,1);

// Boot completion IIFE ignores missing or malformed token/version/data-boot meta tags without throwing.
for(const bad of [null,{token:'bad',version:'0.3.0',boot:'12345678-1234-1234-1234-123456789abc'},
 {token:'a'.repeat(32),version:'bad!',boot:'12345678-1234-1234-1234-123456789abc'},
 {token:'a'.repeat(32),version:'0.3.0',boot:'not-a-uuid'}]){
 f=fixture(folder,{installed:false,notice:'installed'});
 f.ctx.document.querySelector=q=>{
  if(q.includes('open-connect-notice'))return {getAttribute:()=>'installed'};
  if(!bad)return null;
  if(q.includes('open-connect-token'))return {getAttribute:k=>k==='data-boot'?bad.boot:bad.token};
  if(q.includes('open-connect-version'))return {getAttribute:()=>bad.version};
  return null;
 };
 f.evaluate('runtime.js');
 assert.equal(f.ctx.__ocCompletionLoading,undefined);
}

// ocCarPlay Disclaimer bridge tolerates missing _currTmpltInstance, contextInfo, divElt, and _contextTable.
f=fixture(folder);
const cpHooks=[];
f.ctx.ocCarPlay={loaded:0,holding:false,early:[],signal(){},wrap(o,k,pre,post){cpHooks.push([o,k,pre,post]);},user(){},pump(){}};
f.fw._appInstances.system={};
f.install();
f.fw._currTmpltInstance={};
assert.equal(f.ctx.ocCarPlay.agree({type:'mousedown',target:{}}),false);
f.fw._currTmpltInstance={contextInfo:{uiaId:'system',ctxtId:'Disclaimer'},dialog3Ctrl:{buttonCtrl_0:{_isEnabled:true}}};
assert.equal(f.ctx.ocCarPlay.agree({type:'mousedown',target:{}}),false);
f.fw._currTmpltInstance=null;
assert.equal(f.ctx.ocCarPlay.agree('select'),false);

// openSettings() reaching its 12 s refresh timeout shows Settings unavailable instead of failing silently,
// even when Opera timer jitter fires the XHR timeout slightly past intent.until.
f=fixture(folder);f.install();
assert.equal(f.ctx.OpenConnect.openSettings(),true);
f.advance(12000);
assert.match(f.dialog.props.title,/Settings unavailable/);
assert.equal(f.ctx.OpenConnect.autoshowState(),2);
f.pick('done');assert.equal(f.ctx.OpenConnect.autoshowState(),0);
{
 f=fixture(folder);
 const origSetTimeout=f.ctx.setTimeout;
 f.ctx.setTimeout=(fn,ms)=>origSetTimeout(fn,ms===12000?12015:ms);
 f.install();
 assert.equal(f.ctx.OpenConnect.openSettings(),true);
 f.advance(12015);
 assert.match(f.dialog.props.title,/Settings unavailable/,'timer jitter past intent.until still surfaces Settings unavailable');
}

// XHR1 INVALID_STATE_ERR on reading xhr.status before readyState >= 2 must not break timeout/send-error cleanup.
f=fixture(folder);
const OrigXHR=f.ctx.XMLHttpRequest;
f.ctx.XMLHttpRequest=function(){
 const x=new OrigXHR();
 let st=0;
 Object.defineProperty(x,'status',{
  get(){if((x.readyState||0)<2)throw Error('INVALID_STATE_ERR');return st;},
  set(v){st=v;}
 });
 return x;
};
f.install();f.nativeSettings();f.tap();f.advance(12000);
assert.match(f.dialog.props.title,/Settings unavailable/);
f.pick('done');
f.homeScreen();f.usb();f.advance(65000);
assert.match(f.dialog.props.title,/Unable to finish/);

// Direct coverage of runtime.js aaDevices / aaConnect / aaDisconnect transport (B1/M4):
// verifies ctrl(body, done, ms) wiring, strict integer ID check, error/timeout handling, and abort handle.
{
 const x3=fixture(folder,{lateApp:true});x3.install();
 x3.fw._ocAaWireless=1;
 let capturedStore=null;
 const origAttach=x3.ctx.OpenConnectSettings.attach;
 x3.ctx.OpenConnectSettings.attach=function(fw,app,st){capturedStore=st;return origAttach.call(this,fw,app,st);};
 x3.nativeSettings();
 assert.ok(capturedStore && typeof capturedStore.aaDevices==='function');

 // 1) aaDevices happy path + wire format + timeout (10 s) + abort handle.
 let res=undefined;
 const abortDev=capturedStore.aaDevices(r=>{res=r;});
 assert.equal(typeof abortDev,'function');
 const devReq=x3.requests.at(-1);
 assert.equal(devReq.body,`${x3.token}|-|aa|devices|-|-`);
 x3.reply(devReq,{ok:true,aaActive:false,carplayActive:false,hfpDeviceId:0,devices:[{id:3,name:'Pixel 7a',mac:'74:74:46:B0:ED:51',wcp:false,connected:false}]});
 assert.equal(res && res.ok,true);
 assert.equal(res.devices.length,1);

 // 2) aaDevices non-200/null error & abort.
 res=undefined;
 const abortDev2=capturedStore.aaDevices(r=>{res=r;});
 abortDev2();
 assert.equal(res,null);

 // 3) aaConnect strict integer validation rejects string/float/out-of-range without XHR.
 const beforeBad=x3.requests.length;
 for(const bad of ['3abc','3',0,100,3.5,null,NaN]){
  let got='unset';
  assert.equal(capturedStore.aaConnect(bad,r=>{got=r;}),null);
  assert.equal(got,null);
  got='unset';
  assert.equal(capturedStore.aaDisconnect(bad,r=>{got=r;}),null);
  assert.equal(got,null);
 }
 assert.equal(x3.requests.length,beforeBad);

 // 4) aaConnect valid ID waits > 20 s (28 s budget) without premature timeout and succeeds.
 res=undefined;
 const abortConn=capturedStore.aaConnect(3,r=>{res=r;});
 assert.equal(typeof abortConn,'function');
 const connReq=x3.requests.at(-1);
 assert.equal(connReq.body,`${x3.token}|-|aa|connect|3|-`);
 x3.advance(20000);
 assert.equal(res,undefined,'aaConnect must not time out at 12-20 s during CarPlay -> AA switch');
 x3.reply(connReq,{ok:true,id:3,switched:true});
 assert.equal(JSON.stringify(res),JSON.stringify({ok:true,id:3,switched:true}));

 // 5) aaConnect timeout at 28 s returns null.
 res=undefined;
 capturedStore.aaConnect(3,r=>{res=r;});
 x3.advance(28000);
 assert.equal(res,null);

 // 6) aaDisconnect valid ID and backend ok:false error -> null.
 res=undefined;
 capturedStore.aaDisconnect(3,r=>{res=r;});
 const discReq=x3.requests.at(-1);
 assert.equal(discReq.body,`${x3.token}|-|aa|disconnect|3|-`);
 x3.reply(discReq,{ok:false,error:'disconnect_failed'});
 assert.equal(res,null);

 res=undefined;
 capturedStore.aaDisconnect(3,r=>{res=r;});
 x3.reply(x3.requests.at(-1),{ok:true,id:3});
 assert.equal(JSON.stringify(res),JSON.stringify({ok:true,id:3}));
}

// Native CarPlay / Android Auto SBN transport differentiation (#392).
{
 const ICON_USB='apps/carplay/images/IcnSbnUSB.png';
 const ICON_APPS='common/images/icons/IcnSbnApps.png';
 const ICON_CP='common/images/icons/CarPlay.png';
 const ICON_AA='common/images/icons/Android.png';

 function makeDomNode(tag){
  const node={
   tagName:tag.toUpperCase(),className:'',src:'',alt:'',style:{},parentNode:null,children:[],
   appendChild(c){
    if(c.parentNode&&c.parentNode!==this&&c.parentNode.removeChild)c.parentNode.removeChild(c);
    c.parentNode=this;
    if(!this.children.includes(c))this.children.push(c);
    return c;
   },
   removeChild(c){
    const idx=this.children.indexOf(c);
    if(idx!==-1)this.children.splice(idx,1);
    c.parentNode=null;
    return c;
   }
  };
  node.childNodes=node.children;
  return node;
 }

 function assertWirelessDom(ctrl,iconPath){
  assert.ok(ctrl&&ctrl.imagePath1,'displayed SbnCtrl exists');
  assert.equal(ctrl.imagePath1.style.backgroundImage,`url(${iconPath})`);
  if(iconPath===ICON_AA){
   assert.equal(ctrl.imagePath1.style.backgroundPosition,'-9px 0px');
   assert.equal(ctrl.imagePath1.style.backgroundSize,'64px 64px');
  }else{
   assert.equal(ctrl.imagePath1.style.backgroundPosition,'5px 14px');
   assert.equal(ctrl.imagePath1.style.backgroundSize,'35px 35px');
  }
  const mods=ctrl.imagePath1.children.filter(c=>c.className==='oc-sbn-wifi-mod');
  assert.equal(mods.length,1,'exactly one wireless modifier badge child');
  const mod=mods[0];
  assert.equal(mod.tagName,'IMG');
  assert.ok(mod.src.startsWith('data:image/png;base64,'),'embedded PNG data URI');
  assert.equal(mod.style.position,'absolute');
  assert.equal(mod.style.top,'1px');
  assert.equal(mod.style.right,'1px');
  assert.equal(mod.style.width,'24px');
  assert.equal(mod.style.height,'24px');
  assert.equal(mod.style.display,'block');
 }

 function assertCleanDom(ctrl,iconPath){
  assert.ok(ctrl&&ctrl.imagePath1,'displayed SbnCtrl exists');
  assert.equal(ctrl.imagePath1.style.backgroundImage,`url(${iconPath})`);
  assert.equal(ctrl.imagePath1.style.backgroundPosition,'');
  assert.equal(ctrl.imagePath1.style.backgroundSize,'');
  assert.equal(ctrl.imagePath1.children.filter(c=>c.className==='oc-sbn-wifi-mod').length,0,'no wireless modifier badge');
 }

 function makeToastEnv(opts={}){
  const x=fixture(folder,opts.noToken?{installed:false}:{});
  const sbns=[];
  const cancels=[];
  let queueNext=false;
  let locCalls=0;
  const origCreate=x.ctx.document.createElement;
  x.ctx.document.createElement=function(tag){
   if(tag==='div'||tag==='img')return makeDomNode(tag);
   return origCreate.apply(this,arguments);
  };
  x.fw.localize={
   _currentLang:opts.lang||'en_US',
   getCurrentLanguage(){return this._currentLang;},
   getLocStr(){locCalls++;throw Error('Style 1 must never mutate or pre-localize SBN text');}
  };
  function MockSbnCtrl(uiaId,parentDiv,controlId,properties){
   this.uiaId=uiaId;
   this.controlId=controlId;
   this.parentDiv=parentDiv;
   this.iconPath='common/images/icons/';
   this.properties={sbnStyle:'Style01',imagePath1:null,text1:null,text1Id:null};
   for(const k in properties)this.properties[k]=properties[k];
   this.divElt=x.ctx.document.createElement('div');
   this.imagePath1=x.ctx.document.createElement('div');
   this.divElt.appendChild(this.imagePath1);
   this._updateSbn();
  }
  MockSbnCtrl.prototype._updateSbn=function(){
   if(this.properties.sbnStyle!=='Style01'&&this.properties.sbnStyle!=='Style06'){
    this._setImage1();
   }
  };
  MockSbnCtrl.prototype._setImage1=function(){
   this.imagePath1.style.width='56px';
   if(this.properties.imagePath1){
    const iconPath=(/\/|\\/).test(this.properties.imagePath1)?'':this.iconPath;
    this.imagePath1.style.backgroundImage='url('+iconPath+this.properties.imagePath1+')';
   }
  };
  MockSbnCtrl.prototype.setSbnConfig=function(sbnConfig){
   for(const key in sbnConfig){
    if(sbnConfig[key]!=null&&key!=='sbnStyle'){
     this.properties[key]=sbnConfig[key];
    }
   }
   this._updateSbn();
  };
  x.fw.registerCtrlLoaded=function(){};
  if(!opts.lateSbnCtrl){
   x.ctx.SbnCtrl=MockSbnCtrl;
  }
  function attachCommonSbn(common){
   common._knownSbns={};
   common._displayedSbnId=null;
   common._displayedSbn=null;
   common._sbnQueue=[];
   common._displaySbn=function(uniqueId){
    const entry=this._knownSbns[uniqueId];
    if(!entry)return;
    this._displayedSbnId=uniqueId;
    this._displayedSbn=x.ctx.SbnCtrl
     ?new x.ctx.SbnCtrl(entry.uiaId,x.ctx.document.body,'SbnCtrl',entry.properties)
     :null;
   };
   common._displaySbnFromQueue=function(){
    if(!this._sbnQueue.length){
     this._displayedSbnId=null;
     this._displayedSbn=null;
     return null;
    }
    const nextId=this._sbnQueue.shift();
    this._displaySbn(nextId);
    return nextId;
   };
   common.startTimedSbn=function(u,id,t,p){
    const uniqueId=u+id;
    sbns.push({u,id,t,p});
    this._knownSbns[uniqueId]={uiaId:u,type:t,properties:p};
    if(this._displayedSbnId===uniqueId&&this._displayedSbn){
     this._displayedSbn.setSbnConfig(p);
    }else if(this._sbnQueue.indexOf(uniqueId)!==-1){
     // Queued SBN updated in place inside _knownSbns; rendered on dequeue.
    }else if(queueNext){
     queueNext=false;
     this._sbnQueue.push(uniqueId);
    }else{
     this._displaySbn(uniqueId);
    }
    return 'sbn-ok';
   };
   common.cancelTimedSbn=function(u,id){
    const uniqueId=u+id;
    if(this._displayedSbnId===uniqueId){
     this._displayedSbnId=null;
     this._displayedSbn=null;
    }
    const idx=this._sbnQueue.indexOf(uniqueId);
    if(idx!==-1)this._sbnQueue.splice(idx,1);
    cancels.push({u,id});
    return 'cancel-ok';
   };
  }
  if(!opts.lateCommon){
   attachCommonSbn(x.fw.common);
  }else{
   x.fw._commonFinishedLoading=function(){attachCommonSbn(this.common);};
  }
  const sysApp={
   _messageTable:{
    StatusMenuCarPlayWifi(){return 'w';},
    StatusMenuVisibleCarPlay(){return 'v';},
    StatusUpdateAudioSource(){return 'a';},
    StatusMenuVisibleAndroidAuto(){return 'aa';}
   }
  };
  let deferring=false;
  const cpApp={
   uiaId:'carplay',
   _TimedSbn_CarplayConnectedMsgHandler(msg){
    if(deferring){
     deferring=false;
     x.ctx.setTimeout(this._TimedSbn_CarplayConnectedMsgHandler.bind(this,msg),100);
     return;
    }
    x.fw.common.startTimedSbn(this.uiaId,'CarPlay_ConnectionStatus_Sbn','deviceConnected',{
     sbnStyle:'Style02',imagePath1:ICON_CP,text1Id:'AppleCarPlayConnected'
    });
   },
   _messageTable:{SendCPSessionState(){return 's';}}
  };
  cpApp._messageTable.TimedSbn_CarplayConnected=cpApp._TimedSbn_CarplayConnectedMsgHandler.bind(cpApp);
  const origInit=x.fw._initApp;
  x.fw._initApp=function(id){
   if(id==='system'){this._appInstances.system=sysApp;return sysApp;}
   if(id==='carplay'){this._appInstances.carplay=cpApp;return cpApp;}
   return origInit.apply(this,arguments);
  };
  if(opts.preInit){
   x.fw._appInstances.system=sysApp;
   x.fw._appInstances.carplay=cpApp;
  }
  if(opts.aaWireless)x.fw._ocAaWireless=1;
  x.install();
  if(!opts.preInit){
   x.fw._initApp('system');
   x.fw._initApp('carplay');
  }
  return {
   x,sbns,cancels,sysApp,cpApp,
   setDefer(v){deferring=v;},
   queueNextSbn(){queueNext=true;},
   displayFromQueue(){return x.fw.common._displaySbnFromQueue();},
   loadSbnCtrl(){x.ctx.SbnCtrl=MockSbnCtrl;x.fw.registerCtrlLoaded('SbnCtrl');},
   get locCalls(){return locCalls;}
  };
 }

 // 1) CarPlay Wired (type=0), Wireless (type=1), ConnectionLost after disconnect (SendCPSessionState & StatusMenu* expiry),
 //    untouched stock text, non-mutation, idle invariant, ConnectingDevice defer, and unrelated SBN cleanup.
 {
  const t=makeToastEnv();
  const looked=t.x.lookups;
  assert.equal(t.x.requests.length,0);
  t.x.advance(60000);
  assert.equal(t.x.lookups,looked);
  assert.equal(t.x.requests.length,0);

  // Wired via payload.type = 0: clean CarPlay.png, zero badge, untouched text1Id.
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:0}}});
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_CP);
  assert.equal(t.sbns[0].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_CP);

  // Wireless via payload.type = 1: CarPlay.png + Style 1 wireless badge + nudge, untouched text1Id.
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:1}}});
  assert.equal(t.sbns.length,2);
  assert.equal(t.sbns[1].p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns[1].p.text1,undefined);
  assert.equal(t.sbns[1].p.imagePath1,ICON_CP);
  assert.equal(t.sbns[1].p.ocTransport,'wireless');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);

  // SendCPSessionState(false) clears active cpTransport but preserves lastCpTransport for 10 s ConnectionLost (upgrades to CarPlay.png + wireless badge).
  t.cpApp._messageTable.SendCPSessionState({params:{payload:{state:false}}});
  const lostCallerProps={sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ConnectionLost'};
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assert.equal(lostCallerProps.text1Id,'ConnectionLost','caller props must not be mutated');
  assert.equal(lostCallerProps.imagePath1,ICON_APPS,'caller imagePath1 must not be mutated');
  assert.equal(lostCallerProps.ocTransport,undefined);
  assert.equal(t.sbns.length,3);
  assert.equal(t.sbns[2].p.text1Id,'ConnectionLost');
  assert.equal(t.sbns[2].p.text1,undefined);
  assert.equal(t.sbns[2].p.imagePath1,ICON_CP);
  assert.equal(t.sbns[2].p.ocTransport,'wireless');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);

  // After >10 s since disconnect, stale lastCpTransport expires so unrelated later failures stay stock (and clear badge!).
  t.x.advance(11000);
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assert.equal(t.sbns.length,4);
  assert.equal(t.sbns[3].p.text1Id,'ConnectionLost');
  assert.equal(t.sbns[3].p.text1,undefined);
  assert.equal(t.sbns[3].p.imagePath1,ICON_APPS);
  assert.equal(t.sbns[3].p.ocTransport,undefined);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);

  // StatusMenuCarPlayWifi(NotAvailable) starts 10 s lastCpDisconnectedAt window too (t47 fix).
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'Available'}}});
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'NotAvailable'}}});
  t.x.advance(5000);
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);
  t.x.advance(6000);
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_APPS);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);

  // StatusMenuVisibleCarPlay(Hidden) starts 10 s lastCpDisconnectedAt window too (t47 fix).
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Visible'}}});
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Hidden'}}});
  t.x.advance(5000);
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_CP);
  assert.equal(t.sbns.at(-1).p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_CP);
  t.x.advance(6000);
  t.x.fw.common.startTimedSbn('carplay','Carplay_NotResponding_Sbn','errorNotification',lostCallerProps);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_APPS);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);

  // ConnectingDevice 100 ms defer retry preserves payload.type across setTimeout bind.
  t.setDefer(true);
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:1}}});
  const countBeforeDefer=t.sbns.length;
  t.x.advance(100);
  assert.equal(t.sbns.length,countBeforeDefer+1);
  assert.equal(t.sbns.at(-1).p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns.at(-1).p.text1,undefined);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_CP);
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);

  // Non-target SBN passes through completely untouched AND has clean DOM with zero badge.
  const otherProps={sbnStyle:'Style02',imagePath1:ICON_USB,text1Id:'USBError'};
  assert.equal(t.x.fw.common.startTimedSbn('carplay','CarPlay_SessionFailure_Sbn','errorNotification',otherProps),'sbn-ok');
  assert.equal(t.sbns.at(-1).p,otherProps);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_USB);

  // Live in-place setSbnConfig transition from Wireless -> Wired and Wireless -> non-wireless clears badge + resets styles on SAME SbnCtrl instance!
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:1}}});
  const liveCtrl=t.x.fw.common._displayedSbn;
  assertWirelessDom(liveCtrl,ICON_CP);
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:0}}});
  assert.equal(t.x.fw.common._displayedSbn,liveCtrl,'updated live in place on same SbnCtrl');
  assertCleanDom(liveCtrl,ICON_CP);
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:1}}});
  assertWirelessDom(liveCtrl,ICON_CP);
  liveCtrl.setSbnConfig({imagePath1:ICON_USB,text1Id:'USBError'});
  assertCleanDom(liveCtrl,ICON_USB);

  assert.equal(t.locCalls,0,'Style 1 never calls framework.localize.getLocStr');
 }

 // 2) Out-of-order TimedSbn_CarplayConnected (no payload.type) -> live in-place setSbnConfig update, _sbnQueue queued update + dequeue rendering, & expiry/cancel guards.
 {
  const t=makeToastEnv({preInit:true});
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{}}});
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_CP);
  assert.equal(t.x.fw.common._displayedSbnId,'carplayCarPlay_ConnectionStatus_Sbn');
  const firstCtrl=t.x.fw.common._displayedSbn;
  assertCleanDom(firstCtrl,ICON_CP);

  // Ambiguous StatusUpdateAudioSource "CarPlay" must NOT falsely classify as wired!
  t.sysApp._messageTable.StatusUpdateAudioSource({params:{payload:{statusAudio:{audioSource:'CarPlay',audioActive:'Play'}}}});
  assert.equal(t.sbns.length,1,'ambiguous audioSource CarPlay must not trigger wired update');
  assertCleanDom(firstCtrl,ICON_CP);

  // StatusMenuCarPlayWifi arrives within 5 s -> updates displayed SBN live in place via setSbnConfig, adding wireless badge cleanly!
  t.x.advance(200);
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'Available'}}});
  assert.equal(t.sbns.length,2);
  assert.equal(t.sbns[1].p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns[1].p.text1,undefined);
  assert.equal(t.sbns[1].p.imagePath1,ICON_CP);
  assert.equal(t.sbns[1].p.ocTransport,'wireless');
  assert.equal(t.x.fw.common._displayedSbn,firstCtrl,'live in-place update reuses displayed SbnCtrl');
  assertWirelessDom(firstCtrl,ICON_CP);

  // Queued _sbnQueue SBN: unknown SBN enters queue while another SBN is displayed -> StatusMenuCarPlayWifi updates queued entry -> dequeue renders wireless badge!
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'NotAvailable'}}});
  t.x.fw.common.startTimedSbn('common','TimedSbn_Volume','volumeStatus',{sbnStyle:'Style02',imagePath1:'IcnSbnMuteOn.png',text1Id:'common.muteOn'});
  assertCleanDom(t.x.fw.common._displayedSbn,'common/images/icons/IcnSbnMuteOn.png');
  t.queueNextSbn();
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{}}});
  assert.equal(t.x.fw.common._displayedSbnId,'commonTimedSbn_Volume');
  assert.ok(t.x.fw.common._sbnQueue.includes('carplayCarPlay_ConnectionStatus_Sbn'));
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'Available'}}});
  assert.equal(t.x.fw.common._displayedSbnId,'commonTimedSbn_Volume','queued update does not preempt current SBN');
  assert.equal(t.displayFromQueue(),'carplayCarPlay_ConnectionStatus_Sbn');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);

  // Queued _sbnQueue SBN updated to Wired dequeues cleanly with no wireless badge.
  t.sysApp._messageTable.StatusMenuCarPlayWifi({params:{payload:{appName:'carplay',appStatus:'NotAvailable'}}});
  t.x.fw.common.startTimedSbn('common','TimedSbn_Volume','volumeStatus',{sbnStyle:'Style02',imagePath1:'IcnSbnMuteOff.png',text1Id:'common.muteOff'});
  t.queueNextSbn();
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{}}});
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Visible'}}});
  assert.equal(t.displayFromQueue(),'carplayCarPlay_ConnectionStatus_Sbn');
  assert.equal(t.sbns.at(-1).p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_CP);

  // After disconnect + another unknown SBN, cancelling prevents late StatusMenu from firing a ghost update.
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Hidden'}}});
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{}}});
  const beforeCancel=t.sbns.length;
  t.x.fw.common.cancelTimedSbn('carplay','CarPlay_ConnectionStatus_Sbn');
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Visible'}}});
  assert.equal(t.sbns.length,beforeCancel,'cancelled SBN must not re-fire on trailing StatusMenu');

  // Stale (>5 s) unknown SBN does not live-update either.
  t.sysApp._messageTable.StatusMenuVisibleCarPlay({params:{payload:{appName:'carplay',state:'Hidden'}}});
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{}}});
  const beforeExpire=t.sbns.length;
  t.x.advance(5500);
  t.sysApp._messageTable.StatusUpdateAudioSource({params:{payload:{statusAudio:{audioSource:'CarPlayWifi',audioActive:'Play'}}}});
  assert.equal(t.sbns.length,beforeExpire,'expired SBN must not re-fire after 5 s');
  assert.equal(t.locCalls,0);
 }

 // 3) Android Auto with aa-wireless=0 -> synchronous Wired with official Android.png, clean DOM, zero XHRs, untouched stock text.
 {
  const t=makeToastEnv({aaWireless:false});
  const aaProps={sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'};
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',aaProps);
  assert.equal(t.x.requests.length,0);
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[0].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);
  assert.equal(aaProps.text1Id,'ADAutoConnect');
  assert.equal(aaProps.imagePath1,ICON_APPS);

  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  assert.equal(t.x.requests.length,0);
  assert.equal(t.sbns.length,2);
  assert.equal(t.sbns[1].p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns[1].p.text1,undefined);
  assert.equal(t.sbns[1].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[1].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);
  assert.equal(t.locCalls,0);
 }

 // 4) Android Auto with aa-wireless=1 -> async aa|transport XHR, Wireless/Wired badge & nudge, switch, timeout, error, cancel, supersede, fail-open badge clear.
 {
  const t=makeToastEnv({aaWireless:true});

  // 4a. Wireless connect reply -> untouched text1Id + Android.png + wireless badge & Android-scaled nudge.
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  assert.equal(t.sbns.length,0);
  assert.equal(t.x.requests.length,1);
  assert.equal(t.x.requests[0].body,`${t.x.token}|-|aa|transport|-|-`);
  t.x.reply(t.x.requests[0],{ok:true,transport:'wireless',active:true,gen:1});
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[0].p.ocTransport,'wireless');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_AA);

  // 4b. Subsequent NotResponding queries authoritative aa|transport so transport switches
  //     (e.g. Wireless session 1 -> Wired session 2 failing before AndroidAutoConnected) are accurate!
  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  assert.equal(t.x.requests.length,2);
  t.x.reply(t.x.requests[1],{ok:true,transport:'wired',active:true,gen:2});
  assert.equal(t.sbns.length,2);
  assert.equal(t.sbns[1].p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns[1].p.text1,undefined);
  assert.equal(t.sbns[1].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[1].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);

  // 4b2. NotResponding falls back to lastAaTransport ONLY on XHR timeout/error (not ok+unknown).
  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  t.x.advance(250);
  assert.equal(t.sbns.length,3);
  assert.equal(t.sbns[2].p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns[2].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[2].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);

  // 4b3. Cross-SBN race: NotResponding arriving while AndroidAutoConnected XHR is in flight
  //      aborts the older AndroidAutoConnected XHR so it can never clobber NotResponding.
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  const reqConn=t.x.requests.at(-1);
  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  const reqNotRes=t.x.requests.at(-1);
  assert.equal(reqConn.aborted,true,'newer NotResponding must abort in-flight AndroidAutoConnected XHR');
  t.x.reply(reqNotRes,{ok:true,transport:'wireless',active:false,gen:3});
  assert.equal(t.sbns.length,4);
  assert.equal(t.sbns[3].id,'NotResponding');
  assert.equal(t.sbns[3].p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns[3].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[3].p.ocTransport,'wireless');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_AA);

  // 4c. Superseded connect race (e.g., wired USB preempts wireless): first XHR aborted with no ghost fallback!
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  const req1=t.x.requests.at(-1);
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  const req2=t.x.requests.at(-1);
  assert.equal(req1.aborted,true);
  assert.equal(t.sbns.length,4,'aborting superseded XHR must not fire stock fallback');
  t.x.reply(req2,{ok:true,transport:'wired',active:true,gen:4});
  assert.equal(t.sbns.length,5);
  assert.equal(t.sbns[4].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[4].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[4].p.ocTransport,'wired');
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);

  // 4d. cancelTimedSbn while XHR in flight aborts XHR and suppresses toast completely.
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  const reqCancel=t.x.requests.at(-1);
  assert.equal(t.x.fw.common.cancelTimedSbn('androidauto','AndroidAutoConnected'),'cancel-ok');
  assert.equal(reqCancel.aborted,true);
  t.x.advance(300);
  assert.equal(t.sbns.length,5,'cancelled AA toast must never fire stock fallback');

  // 4e. 250 ms timeout -> fails open to untouched stock props (even when updating a live Wireless AA SBN in place!).
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  t.x.reply(t.x.requests.at(-1),{ok:true,transport:'wireless',active:true,gen:5});
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_AA);
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  t.x.advance(250);
  assert.equal(t.sbns.at(-1).p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns.at(-1).p.text1,undefined);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_APPS);
  assert.equal(t.sbns.at(-1).p.ocTransport,undefined);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);

  // 4f. HTTP error / unknown transport -> fails open to untouched stock props, and ok+unknown clears stale cache.
  for(const badResp of [null,{ok:false,error:'invalid_request'},{ok:true,transport:'unknown',active:false,gen:0}]){
   const before=t.sbns.length;
   t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
    sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
   });
   t.x.reply(t.x.requests.at(-1),badResp);
   assert.equal(t.sbns.length,before+1);
   assert.equal(t.sbns.at(-1).p.text1Id,'ADAutoConnect');
   assert.equal(t.sbns.at(-1).p.imagePath1,ICON_APPS);
   assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);
  }
  // Because ok+unknown cleared lastAaTransport, subsequent NotResponding timeout falls back to stock (not stale Wireless).
  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  t.x.advance(250);
  assert.equal(t.sbns.at(-1).p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns.at(-1).p.text1,undefined);
  assert.equal(t.sbns.at(-1).p.imagePath1,ICON_APPS);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);
  assert.equal(t.locCalls,0);
 }

 // 5) Cold Opera reload NotResponding queries aa|transport even when active=false -> Android.png + wireless badge.
 {
  const t=makeToastEnv({aaWireless:true});
  t.x.fw.common.startTimedSbn('androidauto','NotResponding','errorNotification',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoNotRes'
  });
  assert.equal(t.x.requests.length,1);
  t.x.reply(t.x.requests[0],{ok:true,transport:'wireless',active:false,gen:3});
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'ADAutoNotRes');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_AA);
  assert.equal(t.sbns[0].p.ocTransport,'wireless');
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_AA);
 }

 // 6) Non-English locale + late _commonFinishedLoading + late registerCtrlLoaded('SbnCtrl') all attach cleanly with zero text mutation.
 {
  const t=makeToastEnv({lang:'ja_JP',lateCommon:true,lateSbnCtrl:true});
  t.loadSbnCtrl();
  t.x.fw._commonFinishedLoading();
  t.cpApp._messageTable.TimedSbn_CarplayConnected({params:{payload:{type:1}}});
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'AppleCarPlayConnected');
  assert.equal(t.sbns[0].p.text1,undefined);
  assert.equal(t.sbns[0].p.imagePath1,ICON_CP);
  assertWirelessDom(t.x.fw.common._displayedSbn,ICON_CP);
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  assert.equal(t.sbns.length,2);
  assert.equal(t.sbns[1].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[1].p.text1,undefined);
  assert.equal(t.sbns[1].p.imagePath1,ICON_AA);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_AA);
  assert.equal(t.locCalls,0);
 }

 // 7) Missing/invalid token (!hasToken) and synchronous xhr.send() throw both fail open to untouched stock props.
 {
  const t=makeToastEnv({aaWireless:true,noToken:true});
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  assert.equal(t.x.requests.length,0);
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[0].p.imagePath1,ICON_APPS);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);
 }
 {
  const t=makeToastEnv({aaWireless:true});
  const OrigXHR=t.x.ctx.XMLHttpRequest;
  t.x.ctx.XMLHttpRequest=function(){
   const r=new OrigXHR();
   r.send=function(){throw Error('sync send boom');};
   return r;
  };
  t.x.fw.common.startTimedSbn('androidauto','AndroidAutoConnected','deviceConnected',{
   sbnStyle:'Style02',imagePath1:ICON_APPS,text1Id:'ADAutoConnect'
  });
  assert.equal(t.sbns.length,1);
  assert.equal(t.sbns[0].p.text1Id,'ADAutoConnect');
  assert.equal(t.sbns[0].p.imagePath1,ICON_APPS);
  assertCleanDom(t.x.fw.common._displayedSbn,ICON_APPS);
 }
 console.log('CarPlay / Android Auto SBN Style 1 transport differentiation (#392) passed');
}
