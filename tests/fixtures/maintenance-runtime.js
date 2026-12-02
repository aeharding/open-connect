const assert=require('node:assert/strict'),fixture=require('./runtime-fixture.js');
const folder=process.argv[2];
function fresh(options={}){const f=fixture(folder,{installed:false,...options});f.usb();return f;}
function metadata(f,extra={}){f.reply(f.requests.at(-1),f.metadata({installed:false,installedVersion:'-',revision:'-',...extra}));f.advance(0);}
function commit(f,extra={}){return f.state({installed:true,installedVersion:f.version,revision:'d'.repeat(64),notice:'installed',restart:true,...extra});}
let f=fresh();assert.equal(f.ctx.OpenConnect,undefined);assert.equal(f.ctx.OpenConnectSettings,undefined);assert.equal(f.ctx.OpenConnectInstaller,undefined);
assert.deepEqual(f.scripts.map(n=>n.src.split('/').at(-1)),['loader.js','maintenance.js']);
metadata(f);assert.deepEqual(Object.values(f.dialog.props.buttonConfig).map(b=>b.appData),['cancel','install']);
f.pick('cancel');assert.equal(f.requests.at(-1).body.split('|')[3],'usb');f.reply(f.requests.at(-1),{ok:true});
assert.equal(f.ctx.OpenConnectMaintenance,null);assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
f=fresh();metadata(f);f.closeUSB();f.advance(1000);assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);
f=fresh();metadata(f);f.pick('install');
assert.equal(f.dialog.props.contentStyle,'style27');assert.equal(f.operation('install').length,1);
f.reply(f.operation('install')[0],commit(f));assert.equal(f.operation('restart').length,1);
assert.equal(f.dialog.props.contentStyle,'style27');f.closeUSB();f.advance(1000);
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true,'removal retains an admitted operation');
assert.equal(f.operation('restart').length,1);
// Removal winning before backend admission is an explicit, safe refusal.
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],{ok:false,error:'session_closed'});
assert.equal(f.ctx.OpenConnectMaintenance,null);assert.equal(f.operation('restart').length,0);
// Unknown write results reconcile once and never resend the mutation.
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],null);
assert.equal(f.operation('install').length,1);assert.equal(f.requests.at(-1).body.split('|')[2],'status');
f.reply(f.requests.at(-1),commit(f));assert.equal(f.operation('restart').length,1);
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],{ok:false,error:'stale_state'});
f.reply(f.requests.at(-1),commit(f));assert.equal(f.operation('restart').length,0,'definite refusal cannot become inferred success');
// The chooser exception cannot authorize full write reconciliation or completion.
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],f.metadata({restart:true}));
assert.equal(f.requests.at(-1).body.split('|')[3],'-','small write reply requires a full status');
f.reply(f.requests.at(-1),f.metadata({installed:true,notice:'installed',revision:'d'.repeat(64),restart:true}));
assert.equal(f.operation('restart').length,0,'small readback cannot prove the mutation');
assert.match(f.dialog.props.title,/Unable to confirm/);
for(const missing of ['revision','package','boot','installedVersion','notice','completionReady']){
 f=fixture(folder,{notice:'installed'});f.install();
 const proof=f.proof();delete proof[missing];
 f.reply(f.requests[0],proof);f.advance(0);
 assert.equal(f.dialog,undefined,'completion still requires '+missing);assert.equal(f.ctx.OpenConnectCompletion,null);
}
// Full status and a matching version cannot stand in for a selected-boot proof.
for(const extra of [{boot:'87654321-1234-1234-1234-123456789abc'},
 {installedVersion:'0.3.0-other'},{completionReady:false},{notice:'-'},{revision:'-'},{package:'invalid'}]){
 f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof(extra));
 assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
}
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.state({notice:'installed',completionReady:true}));
assert.equal(f.dialog,undefined,'generic status cannot prove completion');
// Pending completion explicitly obtains full state before progress/recovery.
f=fixture(folder,{notice:'installed'});f.install();f.fw.common._vuiHelpDialog={};
f.reply(f.requests[0],{ok:false,error:'operation_pending'});
assert.equal(f.requests.at(-1).body.split('|')[3],'settings');
f.reply(f.requests.at(-1),f.state({pending:true,revision:'e'.repeat(32)}));
assert.equal(f.operation('recover').length,0);
delete f.fw.common._vuiHelpDialog;f.advance(1000);
assert.equal(f.operation('recover').length,1);assert.equal(f.dialog.props.contentStyle,'style27');
// Recovery waits for visible progress and restart reacquires it after VUI.
f=fresh();f.fw.common._vuiHelpDialog={};metadata(f,{pending:true});
assert.equal(f.operation('recover').length,0);assert.equal(f.controls.length,0);
f.advance(2000);assert.equal(f.operation('recover').length,0);
delete f.fw.common._vuiHelpDialog;f.advance(1000);assert.equal(f.operation('recover').length,1);assert.equal(f.dialog.props.contentStyle,'style27');
f.fw.common._vuiHelpDialog={};f.fw.common.handleControllerEvent('help',false);
f.reply(f.operation('recover')[0],commit(f));assert.equal(f.operation('restart').length,0);
delete f.fw.common._vuiHelpDialog;f.advance(1000);assert.equal(f.operation('restart').length,1);assert.equal(f.dialog.props.contentStyle,'style27');
// Completion is installed-package maintenance, not a warm Settings store.
f=fixture(folder,{notice:'installed'});f.install();f.advance(0);
assert.equal(f.requests.length,1);assert.equal(f.requests[0].body.split('|')[3],'completion');
f.reply(f.requests[0],f.proof());f.advance(0);
assert.match(f.dialog.props.title,/installed/);const settings=f.ctx.OpenConnect;
f.pick('settings');assert.equal(f.requests.at(-1).body.split('|')[2],'dismiss');
f.reply(f.requests.at(-1),{ok:true});assert.equal(f.ctx.OpenConnect,settings);
assert.equal(f.requests.at(-1).body.split('|')[3],'settings','Open settings obtains its own cold status');
f.reply(f.requests.at(-1),f.state());f.advance(200);assert.equal(f.pages.length,1);f.assertNative();
// A genuine offer must wait for the completion's explicit Open settings action.
function queuedCompletion(){
 const app={_connectedDevs:{A:{}},_messageTable:{TimedSbn_ConnectionStatus(){return 'Mazda banner';}}};
 const f=fixture(folder,{notice:'installed',usbApp:app,autoMedia:false});f.install();
 f.reply(f.mediaRequests[0],{ok:true,media:null});f.reply(f.requests[0],f.proof());
 assert.equal(app._messageTable.TimedSbn_ConnectionStatus.call(app,
  {params:{payload:{status:'Connected',type:'UMASS',usb:'A'}}}),'Mazda banner');
 f.reply(f.mediaRequests.at(-1),{ok:true,media:{token:f.usbToken,session:'session-ABC123'}});
 f.flush();f.advance(0);f.reply(f.requests.at(-1),f.metadata());f.advance(0);
 assert.match(f.dialog.props.title,/installed/);return f;
}
for(const action of ['settings','done'])for(const delay of [50,1200,11900]){
 f=queuedCompletion();f.pick(action);
 f.reply(f.operation('dismiss').at(-1),{ok:true});
 if(action==='done'){
  f.advance(1000);assert.match(f.dialog.props.title,/Reinstall/);
  assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
 }else{
  const read=f.requests.at(-1);f.advance(delay);
  assert.equal(f.dialog,undefined,'queued USB waits for installed Settings');
  if(delay===1200)f.fw.sendEventToMmui=(id,event)=>f.calls.push([id,event]);
  f.reply(read,f.state());
  if(delay===1200){
   f.advance(1500);assert.equal(f.dialog,undefined,'native handoff keeps priority');
   assert.equal(f.pages.length,0);f.nativeSettings();
  }
  f.advance(200);f.advance(2000);
  assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,1);
  assert.equal(f.pages.length,1);assert.equal(f.dialog,undefined);f.assertNative();
 }
}
for(const interruption of ['navigation','voice','deadline']){
 f=queuedCompletion();f.pick('settings');f.reply(f.operation('dismiss').at(-1),{ok:true});
 const read=f.requests.at(-1);f.advance(500);
 if(interruption==='navigation')f.nativeSettings();
 if(interruption==='voice')f.fw.common._cachedVuiState='Listening';
 f.advance(interruption==='deadline'?11500:1000);f.reply(read,f.state());
 delete f.fw.common._cachedVuiState;f.homeScreen();f.advance(13000);
 assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
 assert.equal(f.pages.length,0,'interrupted intent cannot open a later Settings visit');
 assert.match(f.dialog.props.title,/Reinstall/,'bounded intent eventually releases the chooser');
}
// A manual visit suppresses a pending completion locally, without acknowledging it.
f=fixture(folder,{notice:'installed'});f.install();f.nativeSettings();
f.reply(f.requests[0],f.proof());f.advance(0);
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
// Separate helpers cannot nest their native input wrappers.
f=fixture(folder);f.install();const old=f.ctx.OpenConnectInstaller;
const close=old.message(f.fw,'Installed message','Text',{button1:{label:'OK',appData:'done'}},()=>{});
f.usb();metadata(f);assert.equal(f.controls.filter(d=>!d.destroyed).length,1);
close();f.advance(1000);assert.equal(f.controls.filter(d=>!d.destroyed).length,1);
f.closeUSB();f.advance(1000);assert.equal(f.controls.filter(d=>!d.destroyed).length,0);
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
console.log('Independent maintenance: native dialogs, cancellation, admitted work, recovery and cold completion passed');

// Actual module delivery can interleave independently requested scripts. Neither
// script may infer its endpoint from the other loader's document-wide ID.
f=fixture(folder,{notice:'installed'});f.install(0);f.usb(0);
const passive=f.scripts.filter(n=>n.src.endsWith('maintenance.js'));
for(const node of passive)f.deliver(node,false);
f.advance(0);assert.equal(f.requests.length,0,'executing either asset without its captured onload is passive');
for(const node of passive)node.onload();f.advance(0);
assert.deepEqual(f.requests.map(r=>r.body.split('|')[3]),['completion','settings']);
const untouched=f.ctx.OpenConnectCompletion;
assert.equal(f.ctx.OpenConnectMaintenanceStart({token:'invalid',port:15555,role:'completion',current:()=>true}),null);
assert.equal(f.ctx.OpenConnectMaintenanceStart({token:f.token,port:15557,role:'completion',current:()=>true}),null);
assert.equal(f.ctx.OpenConnectCompletion,untouched,'invalid request cannot close an existing owner');
for(const first of ['completion','usb']){
 f=fixture(folder,{notice:'installed'});f.install(0);f.usb(0);
 const completion=f.scripts.find(n=>n.src.includes('/feature/maintenance.js'));
 const popup=f.scripts.find(n=>n.src.includes('/sessions/')&&n.src.endsWith('maintenance.js'));
 f.deliver(first==='completion'?completion:popup);f.advance(0);
 assert.match(f.requests[0].url,first==='completion'? /:15555/ : /:15557/);
 assert.equal(f.requests[0].body.split('|')[3],first==='completion'?'completion':'settings');
 f.deliver(first==='completion'?popup:completion);f.advance(0);
 const proof=f.requests.find(r=>r.url.includes(':15555'));
 const metadata=f.requests.find(r=>r.url.includes(':15557'));
 f.reply(metadata,f.metadata());f.advance(0);assert.equal(f.dialog,undefined,'USB waits for completion proof');
 f.reply(proof,f.proof());
 const owner=f.ctx.OpenConnectCompletion,shown=f.dialog;
 assert.match(shown.props.title,/installed/);f.advance(2000);
 assert.equal(f.ctx.OpenConnectCompletion,owner);assert.equal(f.dialog,shown,'USB cannot destroy completion');
 // New USB generation supersedes only the queued USB owner.
 const stale=f.ctx.OpenConnectMaintenance;f.usb(Infinity,'e'.repeat(32));
 f.reply(f.requests.at(-1),f.metadata());f.advance(0);
 assert.notEqual(f.ctx.OpenConnectMaintenance,stale);assert.equal(f.dialog,shown);
 f.pick('done');f.reply(f.operation('dismiss').at(-1),{ok:true});f.advance(1000);
 assert.equal(f.ctx.OpenConnectCompletion,null);assert.equal(f.ctx.OpenConnectMaintenance.token,'e'.repeat(32));
 assert.match(f.dialog.props.title,/Reinstall/);f.closeUSB();f.advance(1000);
 assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
}
// A timed-out USB delivery has no autonomous effects on a dismissed notice boot.
f=fixture(folder,{notice:'installed'});f.install();
f.reply(f.requests[0],f.proof());f.pick('done');
f.reply(f.operation('dismiss')[0],{ok:true});f.usb(0);const late=f.scripts.find(n=>!n.executed&&n.src.endsWith('maintenance.js'));
f.advance(65000);const beforeLate=f.allRequests.length;f.deliver(late);f.advance(0);
assert.equal(f.allRequests.length,beforeLate);assert.equal(f.ctx.OpenConnectCompletion,null);assert.equal(f.ctx.OpenConnectMaintenance,undefined);

// Open settings retains one bounded intent while the actual Settings module is
// cold. Its own lightweight read and stock selection happen exactly once.
for(const interrupted of [false,true,'modal','timeout']){
 f=fixture(folder,{notice:'installed'});f.install(0);
 f.deliver(f.scripts.find(n=>n.src.endsWith('maintenance.js')));
 f.reply(f.requests[0],f.proof());f.pick('settings');
 f.reply(f.operation('dismiss')[0],{ok:true});assert.equal(f.requests.length,2);
 assert.equal(f.ctx.OpenConnect.openSettings(),true,'repeated click shares the existing intent');
 if(interrupted===true)f.nativeSettings();
 if(interrupted==='modal')f.fw.common._vuiHelpDialog={};
 if(interrupted==='timeout')f.advance(12000);
 f.flush();f.advance(250);
 const reads=f.operation('status').filter(r=>r.body.split('|')[3]==='settings');
 if(interrupted){
  assert.equal(reads.length,0);assert.equal(f.pages.length,0);assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
 }else{
  assert.equal(reads.length,1);f.reply(reads[0],f.state());f.advance(200);f.advance(2000);
  assert.equal(f.pages.length,1);assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,1);
  assert.equal([...f.timers.values()].filter(t=>t.repeat===200).length,0,'successful OpenSettings cancels its interval');
 }
}

// A lost durable dismiss ACK reconciles with the narrow selected-boot proof. Late ACKs and a shared deadline never replay the mutation.
for(const outcome of ['cleared','unchanged','deadline']){
 f=fixture(folder,{notice:'installed'});f.install();
 f.reply(f.requests[0],f.proof());f.pick('settings');
 const dismiss=f.operation('dismiss')[0];f.advance(6000);assert.equal(dismiss.aborted,true);
 const readback=f.requests.at(-1);assert.equal(readback.body.split('|')[3],'completion');
 if(outcome==='deadline')f.advance(6000);
 else f.reply(readback,f.proof({notice:outcome==='cleared'?'-':'installed',completionReady:false}));
 f.reply(dismiss,{ok:true});f.advance(200);
 assert.equal(f.operation('dismiss').length,1,'unknown ACK is never resent');
 const selections=f.calls.filter(c=>c[1]==='SelectSettings');
 if(outcome==='cleared'){
  assert.equal(f.requests.at(-1).body.split('|')[3],'settings');f.reply(f.requests.at(-1),f.state());f.advance(200);
  assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,1);
 }else{assert.equal(selections.length,0);assert.equal(f.pages.length,0);}
}

// Lost ACK readback is bound to the captured selection, package and boot.
for(const changed of [{revision:'e'.repeat(64)},{package:'e'.repeat(64)},
 {boot:'87654321-1234-1234-1234-123456789abc'},{installedVersion:'0.3.0-other'}]){
 f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());f.pick('settings');
 const ack=f.operation('dismiss')[0];f.advance(6000);
 f.reply(f.requests.at(-1),f.proof({notice:'-',completionReady:false,...changed}));
 f.reply(ack,{ok:true});f.advance(200);
 assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
 assert.equal(f.operation('dismiss').length,1);
}
// A definite stale refusal cannot be upgraded by a later notice readback.
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());f.pick('settings');
const beforeRefusal=f.requests.length;f.reply(f.operation('dismiss')[0],{ok:false,error:'stale_state'});
assert.equal(f.requests.length,beforeRefusal);assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
assert.match(f.dialog.props.title,/Unable to confirm/);
// Terminal ACK feedback owns its real dialog until OK, then cannot block
// either an already queued or a later eligible USB chooser.
for(const outcome of ['stale','mismatch'])for(const arrival of ['queued','later']){
 f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());f.pick('settings');
 const ack=f.operation('dismiss')[0];
 if(outcome==='stale')f.reply(ack,{ok:false,error:'stale_state'});
 else{f.advance(6000);f.reply(f.requests.at(-1),f.proof({notice:'-',completionReady:false,package:'e'.repeat(64)}));}
 const owner=f.ctx.OpenConnectCompletion;
 assert.ok(owner);assert.equal(owner.protected(),true);assert.match(f.dialog.props.title,/Unable to confirm/);
 if(arrival==='queued'){f.usb();metadata(f,{installed:true,installedVersion:f.version,revision:'b'.repeat(64)});f.advance(1000);assert.match(f.dialog.props.title,/Unable to confirm/);}
 f.pick('done');assert.equal(f.ctx.OpenConnectCompletion,null,'feedback OK closes terminal completion');
 if(arrival==='later'){f.usb();metadata(f,{installed:true,installedVersion:f.version,revision:'b'.repeat(64)});}
 f.advance(1000);assert.match(f.dialog.props.title,/Reinstall/);
 assert.equal(f.operation('dismiss').length,1);assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
}
// A malformed busy response is not a definite refusal and cannot resend ACK.
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());f.pick('settings');
f.reply(f.operation('dismiss')[0],{error:'busy'});f.advance(500);
assert.equal(f.operation('dismiss').length,1);assert.equal(f.requests.at(-1).body.split('|')[3],'completion');
f.reply(f.requests.at(-1),f.proof({notice:'-',completionReady:true}));
assert.match(f.dialog.props.title,/Unable to confirm/);f.pick('done');
assert.equal(f.ctx.OpenConnectCompletion,null);assert.equal(f.calls.filter(c=>c[1]==='SelectSettings').length,0);
// Busy is a definite refusal: retry within the original deadline with the same proof.
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());f.pick('done');
const ackBody=f.operation('dismiss')[0].body;f.reply(f.operation('dismiss')[0],{ok:false,error:'busy'});f.advance(500);
assert.equal(f.operation('dismiss')[1].body,ackBody);f.reply(f.operation('dismiss')[1],{ok:true});
assert.equal(f.ctx.OpenConnectCompletion,null);
// Proof may arrive before Home is idle. Show promptly on eligibility, never early.
f=fixture(folder,{notice:'installed'});f.fw._frameworkState=2;f.install();f.reply(f.requests[0],f.proof());
f.advance(4000);assert.equal(f.dialog,undefined);f.fw._frameworkState=f.fw._FWK_STATE_IDLE;
f.advance(1000);assert.match(f.dialog.props.title,/installed/);

// Unsent recovery may be superseded. Delayed old callbacks cannot revive it or
// close the new generation, even while both wait for native voice to finish.
f=fresh();f.fw.common._vuiHelpDialog={};metadata(f,{pending:true});
const waiting=f.ctx.OpenConnectMaintenance;assert.equal(waiting.protected(),false);assert.equal(f.operation('recover').length,0);
f.usb(Infinity,'e'.repeat(32));assert.notEqual(f.ctx.OpenConnectMaintenance,waiting);
metadata(f,{pending:true});delete f.fw.common._vuiHelpDialog;f.advance(1000);
assert.equal(f.operation('recover').length,1);assert.equal(f.operation('recover')[0].body.split('|')[0],'e'.repeat(32));
// Repeated delivery of the same token still belongs to the new captured loader.
f=fresh();metadata(f);const sameToken=f.ctx.OpenConnectMaintenance;f.usb();metadata(f);
assert.notEqual(f.ctx.OpenConnectMaintenance,sameToken);assert.ok(f.dialog);f.advance(1000);assert.ok(f.dialog);
// A new published generation can recover OC1 after an older write has finished
// bounded reconciliation in an unresolved state. Removal alone cannot release
// that uncertainty; replacement must not replay the old Install either.
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],null);metadata(f,{pending:true});
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);f.closeUSB();f.advance(1000);
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);
f.usb(Infinity,'e'.repeat(32));metadata(f,{pending:true});f.advance(1000);
assert.equal(f.operation('install').length,1);assert.equal(f.operation('recover').length,1);
assert.equal(f.operation('recover')[0].body.split('|')[0],'e'.repeat(32));

// Native Listening uses an SBN, with neither Help nor Examples present. Check
// every active stock voice state both before Recover and just before Restart.
for(const voice of ['Playing Prompt','Listening','Processing','Playing Terminating Prompt']){
 f=fresh();f.fw.common._cachedVuiState=voice;metadata(f,{pending:true});f.advance(1000);
 assert.equal(f.operation('recover').length,0);assert.equal(f.dialog,undefined);
 f.fw.common._cachedVuiState='Idle';f.advance(1000);assert.equal(f.operation('recover').length,1);
 f.fw.common._cachedVuiState=voice;f.reply(f.operation('recover')[0],commit(f));
 assert.equal(f.operation('restart').length,0);assert.equal(f.dialog,undefined);
 assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
 f.fw.common._cachedVuiState='Idle';f.advance(1000);assert.equal(f.operation('restart').length,1);
}

// Real registered capture listeners must suppress touch before it reaches the
// native target during progress, and disappear on a native interruption.
f=fresh();metadata(f);f.pick('install');
for(const type of ['mousedown','mouseup','click']){
 const event=f.touch(type);assert.equal(event.defaultPrevented,true);assert.equal(event.stopped,true);
}
assert.equal(f.calls.filter(c=>c[0]==='touch-target').length,0);
f.fw.common._cachedVuiState='Listening';f.touch('mousedown');
assert.equal(f.dialog,undefined);assert.equal(f.touch('click').stopped,undefined);
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);

// Full uncertain-write reconciliation is bounded and never replays a write.
f=fresh();metadata(f);f.pick('install');const uncertain=f.operation('install')[0];f.advance(185000);
assert.equal(uncertain.aborted,true);assert.equal(f.requests.at(-1).body.split('|')[3],'-');
f.advance(12000);f.reply(uncertain,commit(f));f.advance(1000);
assert.equal(f.operation('install').length,1);assert.equal(f.operation('restart').length,0);
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);assert.match(f.dialog.props.title,/Unable to confirm/);
console.log('Maintenance regressions: staged roles, completion priority, cold intent, ACK deadlines, replacement, native VUI and touch capture passed');
for(const event of ['Global.StartHelp','Global.StartExamples']){
 f=fresh();metadata(f);const home=f.armHome();f.pick('install');
 assert.equal(home.button._holdTimeoutId,null);assert.equal(home.button._isEnabled,false);f.advance(600);assert.deepEqual(home.fired,[]);
 for(const key of ['select','selectStart','goBack','cw','ccw','left','right','up','down'])assert.equal(f.fw.common.handleControllerEvent(key,false),undefined);
 assert.equal(f.fw.common._messageTable[event](),'native voice');assert.equal(f.dialog,undefined);
 assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
 for(const key of Object.keys(home.original))assert.equal(home.button.properties[key],home.original[key]);
 for(const key of Object.keys(home.messages))assert.equal(f.fw.common._messageTable[key],home.messages[key]);
 assert.equal(f.touch('click').stopped,undefined);assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);
 f.ctx.OpenConnectMaintenance.close();assert.equal(f.fw.common._openConnectOperation,undefined);
}

// The USB popup consumes an operation ACK without inventing Settings state.
for(const delay of [0,11000]){
 f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],commit(f));
 const request=f.operation('restart')[0];f.advance(delay);
 f.reply(request,{ok:true,restarting:true});
 f.advance(1000);assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 f.advance(10999);assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 f.advance(1);assert.match(f.dialog.props.title,/Unable to confirm/);
 assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);assert.equal(f.operation('restart').length,1);
 f.reply(request,{ok:true,restarting:true});f.advance(1000);
 assert.equal(f.operation('restart').length,1);assert.match(f.dialog.props.title,/Unable to confirm/);
}
for(const answer of [null,{ok:false,error:'state_changed'},{ok:true,restarting:false},{ok:true},'legacy']){
 f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],commit(f));
 const request=f.operation('restart')[0];f.advance(11000);f.reply(request,answer==='legacy'?f.state({restart:true}):answer);
 assert.equal(f.requests.at(-1).body.split('|')[3],'-','restart uncertainty reads full physical state');
 f.advance(1000);assert.match(f.dialog.props.title,/Unable to confirm/);
 assert.equal(f.operation('restart').length,1);assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);
 f.reply(request,{ok:true,restarting:true});f.advance(15000);assert.equal(f.operation('restart').length,1);
}
console.log('USB restart: late narrow ACK gets full handoff; negative/lost/malformed stays bounded without replay');
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],commit(f));
const silentRestart=f.operation('restart')[0];f.advance(12000);
assert.equal(silentRestart.aborted,true);assert.match(f.dialog.props.title,/Unable to confirm/);
f.reply(silentRestart,{ok:true,restarting:true});f.advance(15000);
assert.equal(f.operation('restart').length,1);assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);

// A late Install proof and native voice cannot consume restart admission time.
for(const pause of [0,15000]){
 f=fresh();metadata(f);f.pick('install');
 f.reply(f.operation('install')[0],null);const proof=f.requests.at(-1);
 assert.equal(proof.body.split('|')[3],'-');f.advance(11000);
 if(pause)f.fw.common._cachedVuiState='Listening';
 f.reply(proof,commit(f));
 if(pause){
  assert.equal(f.operation('restart').length,0);f.advance(pause);
  f.fw.common._cachedVuiState='Idle';f.advance(1000);
 }
 const request=f.operation('restart')[0];assert.ok(request);
 f.advance(11000);assert.equal(request.aborted,undefined);
 f.reply(request,{ok:true,restarting:true});f.advance(1000);
 assert.match(f.dialog.props.text1,/Restarting Mazda Connect/);
 assert.equal(f.operation('install').length,1);assert.equal(f.operation('restart').length,1);
}
// A settled Install readback cannot acknowledge its lost/negative restart.
for(const answer of [null,{ok:false,error:'state_changed'},{ok:true}]){
 f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],commit(f));
 const restart=f.operation('restart')[0];f.advance(1000);f.reply(restart,answer);
 const readback=f.requests.at(-1);assert.equal(readback.body.split('|')[3],'-');f.reply(readback,commit(f));
 assert.match(f.dialog.props.title,answer&&answer.ok===false?/Unable to finish/:/Unable to confirm/);
 const feedback=f.dialog;f.reply(restart,{ok:true,restarting:true});f.reply(readback,commit(f));f.advance(15000);
 assert.equal(f.dialog,feedback);assert.equal(f.operation('restart').length,1);
 assert.equal(f.ctx.OpenConnectMaintenance.protected(),!(answer&&answer.ok===false));
}
console.log('USB restart owns a fresh send deadline after late write proof/VUI; completed readback cannot prove reboot');

// Protected owner refuses replacement without clobbering window[slot].
f=fresh();metadata(f);f.pick('install');
const activeInstall=f.ctx.OpenConnectMaintenance;
assert.equal(activeInstall.protected(),true);
assert.equal(f.ctx.OpenConnectMaintenanceStart({token:'e'.repeat(32),port:15557,role:'usb',current:()=>true}),null);
assert.equal(f.ctx.OpenConnectMaintenance,activeInstall);
assert.equal(f.dialog.props.contentStyle,'style27');

// Mid-probe advance() resets probing so subsequent USB removal still closes cleanly.
f=fresh({autoSession:false});
f.reply(f.allRequests.at(-1),{ok:true,closed:false});
f.reply(f.requests.at(-1),f.metadata({installed:false,installedVersion:'-',revision:'-'}));
f.reply(f.allRequests.at(-1),{ok:true,closed:false});
const midProbe=f.allRequests.at(-1);
assert.equal(midProbe.body.split('|')[3],'session','wake() started periodic session probe');
f.pick('install');
const afterAdvanceProbe=f.allRequests.findLast(r=>r.body.split('|')[3]==='session');
assert.notEqual(afterAdvanceProbe,midProbe,'advance() cleared stale probing latch');
f.reply(f.operation('install')[0],{ok:false,error:'stale_state'});
f.reply(f.requests.at(-1),f.state({installed:false,installedVersion:'-',revision:'-'}));
assert.equal(f.ctx.OpenConnectMaintenance.protected(),false);
f.reply(afterAdvanceProbe,{ok:true,closed:true});
assert.equal(f.ctx.OpenConnectMaintenance,null,'USB removal still probed and closed after mid-probe advance');

// Boot completion recovery settling with restart:false closes cleanly instead of idling forever.
f=fixture(folder,{notice:'installed'});f.install();
f.reply(f.requests[0],{ok:false,error:'operation_pending'});
f.reply(f.requests.at(-1),f.state({pending:true,revision:'e'.repeat(32)}));
assert.equal(f.operation('recover').length,1);
f.reply(f.operation('recover')[0],f.state({pending:false,restart:false,notice:'-'}));
assert.equal(f.ctx.OpenConnectCompletion,null);
const reqsAfterRecover=f.requests.length;f.advance(5000);
assert.equal(f.requests.length,reqsAfterRecover);

// Rejected USB replacement via loader.js during an active write must not clobber
// __ocMaintenanceGeneration or kill the active owner's error/unresolved modal.
for(const unresolved of [true,false]){
 f=fresh();metadata(f);f.pick('install');
 const ownerA=f.ctx.OpenConnectMaintenance,genA=f.ctx.__ocMaintenanceGeneration;
 const writeA=f.operation('install')[0];
 f.usb(Infinity,'e'.repeat(32));
 assert.equal(f.ctx.OpenConnectMaintenance,ownerA);
 assert.equal(f.ctx.__ocMaintenanceGeneration,genA,'rejected USB must not clobber active generation');
 if(unresolved){
  f.reply(writeA,null);f.advance(12000);
  assert.equal(f.ctx.OpenConnectMaintenance,ownerA);
  assert.equal(ownerA.protected(),true);
  assert.equal(ownerA.busy(),false,'unresolved write permits later USB recovery replacement');
  assert.match(f.dialog.props.title,/Unable to confirm/);
 }else{
  f.reply(writeA,{ok:false,error:'stale_state'});
  f.reply(f.requests.at(-1),f.state({installed:false,installedVersion:'-',revision:'-'}));
  assert.equal(f.ctx.OpenConnectMaintenance,ownerA);
  assert.match(f.dialog.props.title,/Unable to finish/);
 }
}

// Definite refusal during boot-completion recovery closes OpenConnectCompletion on OK
// and unblocks subsequent USB maintenance.
f=fixture(folder,{notice:'installed'});f.install();
f.reply(f.requests[0],{ok:false,error:'operation_pending'});
f.reply(f.requests.at(-1),f.state({pending:true,revision:'e'.repeat(32)}));
f.reply(f.operation('recover')[0],{ok:false,error:'stale_state'});
f.reply(f.requests.at(-1),f.state({pending:false,restart:false,notice:'-'}));
assert.match(f.dialog.props.title,/Unable to finish/);
f.pick('done');
assert.equal(f.ctx.OpenConnectCompletion,null);
assert.equal(f.timers.size,0);
f.usb();metadata(f);assert.match(f.dialog.props.title,/Install/);

// Boot-completion recovery hitting unresolved state stops idle 1s polling once modal is dismissed.
f=fixture(folder,{notice:'installed'});f.install();
f.reply(f.requests[0],{ok:false,error:'operation_pending'});
f.reply(f.requests.at(-1),f.state({pending:true,revision:'e'.repeat(32)}));
f.reply(f.operation('recover')[0],null);f.advance(12000);
assert.match(f.dialog.props.title,/Unable to confirm/);
f.pick('done');assert.equal(f.timers.size,0);

// Dismissing USB "Unable to finish" via Commander goBack closes the USB session cleanly.
f=fresh();f.advance(65000);
assert.match(f.dialog.props.title,/Unable to finish/);
f.fw.common.handleControllerEvent('goBack',false);
assert.equal(f.operation('dismiss').length,1);
f.reply(f.operation('dismiss')[0],{ok:true});
assert.equal(f.ctx.OpenConnectMaintenance,null);

// Commander *Hold events during USB progress are swallowed without cancelling progress.
f=fresh();metadata(f);f.pick('install');
for(const key of ['selectHold','leftHold','rightHold','upHold','downHold','goBackHold']){
 assert.equal(f.fw.common.handleControllerEvent(key,false),undefined,key+' swallowed during progress');
}
assert.equal(f.dialog.props.contentStyle,'style27');
assert.equal(f.fw.common.handleControllerEvent('home',false),'Mazda input');
assert.equal(f.dialog,undefined);

// USB unresolved state stops status|session polling while queued and stops the 1s wake timer once dismissed.
f=fresh();metadata(f);f.pick('install');
f.fw.common._cachedVuiState='Listening';
f.reply(f.operation('install')[0],null);f.advance(65000);
const sentWhileQueued=f.allRequests.length;
f.advance(5000);
assert.equal(f.allRequests.length,sentWhileQueued,'USB unresolved with queued modal sends no status|session XHRs');
f.fw.common._cachedVuiState='Idle';f.advance(1000);
assert.match(f.dialog.props.title,/Unable to confirm/);
f.pick('done');
const sentAfterUnresolved=f.allRequests.length;
assert.equal(f.timers.size,0,'USB unresolved dismiss leaves zero idle timers');
f.advance(5000);
assert.equal(f.allRequests.length,sentAfterUnresolved,'USB unresolved dismiss sends no further status|session XHRs');

// Completion dismiss() busy-retry caps delay to stay within the 6s write budget (leaving 6s for readback).
f=fixture(folder,{notice:'installed'});f.install();
f.reply(f.requests[0],f.proof());
f.pick('done');
assert.equal(f.operation('dismiss').length,1);
f.advance(5900);
f.reply(f.operation('dismiss')[0],{ok:false,error:'busy'});
f.advance(100);
assert.equal(f.operation('dismiss').length,1,'capped retry fires at 6000ms and stops without extra send');
assert.equal(f.dialog.props.title,'Open Connect installed','capped retry finishes at 6000ms without overshooting into readback window');

// Preempting the USB chooser (e.g. CarPlay or Settings taking over HomeScreen) suspends
// without sending dismiss|usb and re-shows automatically on return to HomeScreen (#283).
f=fresh();metadata(f);
assert.match(f.dialog.props.title,/Install/);
f.nativeSettings();
assert.equal(f.dialog,undefined,'transition tears down chooser without synchronous reopen');
assert.equal(f.operation('dismiss').length,0,'preemption must not dismiss USB session');
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);
assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
assert.equal(f.ctx.OpenConnectMaintenance.autoshowState(),2,'re-queued chooser holds autoshow priority');
f.advance(2000);
assert.equal(f.dialog,undefined,'chooser stays hidden while away from HomeScreen');
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/Install/,'returning to HomeScreen re-shows the chooser');
f.pick('install');
assert.equal(f.operation('install').length,1,'re-shown chooser executes install cleanly');

// Removing the USB drive while suspended closes the session cleanly without showing on return.
f=fresh();metadata(f);f.nativeSettings();
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
f.closeUSB();f.advance(1000);
assert.equal(f.ctx.OpenConnectMaintenance,null,'USB removal while suspended closes session');
f.homeScreen();f.advance(2000);
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);

// Explicit Commander goBack still permanently dismisses the USB chooser.
f=fresh();metadata(f);
assert.equal(f.fw.common.handleControllerEvent('goBack',false),undefined);
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,1);
assert.equal(f.operation('dismiss')[0].body.split('|')[3],'usb');
f.reply(f.operation('dismiss')[0],{ok:true});
assert.equal(f.ctx.OpenConnectMaintenance,null);
f.advance(2000);assert.equal(f.dialog,undefined);

// Hardware key or VUI preemption suspends the chooser and re-shows once HomeScreen is eligible again.
f=fresh();metadata(f);
f.fw.common._cachedVuiState='Listening';
assert.equal(f.fw.common.handleControllerEvent('cw',false),'Mazda input');
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
f.advance(2000);assert.equal(f.dialog,undefined);
f.fw.common._cachedVuiState='Idle';f.advance(1000);
assert.match(f.dialog.props.title,/Install/);
assert.equal(f.fw.common.handleControllerEvent('nav',false),'Mazda input');
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
f.advance(1000);assert.match(f.dialog.props.title,/Install/);

// Preempting an unresolved USB error modal re-queues it so returning to HomeScreen re-displays it,
// sends zero status|session probes while suspended, stays protected on USB removal, and allows replacement.
f=fresh();metadata(f);f.pick('install');f.reply(f.operation('install')[0],null);f.advance(12000);
assert.match(f.dialog.props.title,/Unable to confirm/);
f.nativeSettings();
assert.equal(f.dialog,undefined);
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true);
assert.equal(f.ctx.OpenConnectMaintenance.busy(),false);
const reqsBeforeSuspend=f.allRequests.length;
f.closeUSB();f.advance(2000);
assert.equal(f.allRequests.length,reqsBeforeSuspend,'unresolved suspended modal sends zero status|session probes');
assert.equal(f.ctx.OpenConnectMaintenance.protected(),true,'USB removal while suspended keeps unresolved owner protected');
assert.equal(f.dialog,undefined);
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/Unable to confirm/);
f.pick('done');assert.equal(f.timers.size,0);

// A new USB generation cleanly replaces a suspended USB chooser.
f=fresh();metadata(f);f.nativeSettings();
assert.equal(f.dialog,undefined);
const oldSuspended=f.ctx.OpenConnectMaintenance;
f.usb(Infinity,'e'.repeat(32));metadata(f);
assert.notEqual(f.ctx.OpenConnectMaintenance,oldSuspended);
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/Install/);

// defaultSelectCallback while ineligible suspends without dismissing USB or launching install.
f=fresh();metadata(f);
f.fw.common._cachedVuiState='Listening';
f.pick('install');
assert.equal(f.dialog,undefined);
assert.equal(f.operation('install').length,0);
assert.equal(f.operation('dismiss').length,0);
assert.equal(f.ctx.OpenConnectMaintenance.autoshowState(),2);
f.fw.common._cachedVuiState='Idle';f.advance(1000);
assert.match(f.dialog.props.title,/Install/);

// message() preemption for USB job=null ("Unable to finish") re-shows on HomeScreen and closes on USB removal.
f=fresh();f.advance(65000);
assert.match(f.dialog.props.title,/Unable to finish/);
f.nativeSettings();
assert.equal(f.dialog,undefined);assert.equal(f.operation('dismiss').length,0);
assert.equal(f.ctx.OpenConnectMaintenance.autoshowState(),2);
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/Unable to finish/);
f.nativeSettings();f.closeUSB();f.advance(1000);
assert.equal(f.ctx.OpenConnectMaintenance,null);

// message() preemption for hold=true ("Unable to confirm" on ACK failure) retains protected/autoshowState across Settings
// and programmatic close() does not re-queue or leave timers.
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());
f.pick('settings');f.reply(f.operation('dismiss')[0],{ok:false,error:'stale_state'});
assert.match(f.dialog.props.title,/Unable to confirm/);
f.nativeSettings();
assert.equal(f.dialog,undefined);
assert.equal(f.ctx.OpenConnectCompletion.protected(),true);
assert.equal(f.ctx.OpenConnectCompletion.autoshowState(),2);
f.advance(1000);
assert.ok(f.ctx.OpenConnectCompletion,'held feedback survives Settings visit');
assert.equal(f.dialog,undefined);
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/Unable to confirm/);
f.ctx.OpenConnectCompletion.close();
assert.equal(f.ctx.OpenConnectCompletion,null);assert.equal(f.timers.size,0);

// Preempting the boot completion modal tears down cleanly, preserves autoshowState()===2 continuously,
// re-shows on HomeScreen, and suppresses locally without dismiss if user navigates into Settings.
f=fixture(folder,{notice:'installed'});f.install();f.reply(f.requests[0],f.proof());
assert.match(f.dialog.props.title,/installed/);
f.fw._currTmpltInstance={divElt:f.dialog.divElt.parentNode};
f.fw.common.getCommonTransitionData();
assert.equal(f.dialog,undefined,'completion dialog does not synchronously reopen during transition');
assert.equal(f.ctx.OpenConnectCompletion.autoshowState(),2,'completion keeps autoshowState===2 across suspension');
f.advance(500);
assert.equal(f.ctx.OpenConnectCompletion.autoshowState(),2,'completion keeps autoshowState===2 mid-deferral');
f.homeScreen();f.advance(1000);
assert.match(f.dialog.props.title,/installed/);
f.fw.common.handleControllerEvent('goBack',false);
assert.equal(f.dialog,undefined);
assert.equal(f.ctx.OpenConnectCompletion.autoshowState(),2,'completion keeps autoshowState===2 after goBack');
f.advance(1000);assert.match(f.dialog.props.title,/installed/);
f.nativeSettings();assert.equal(f.dialog,undefined);
f.advance(1000);
assert.equal(f.ctx.OpenConnectCompletion,null,'visiting Settings suppresses completion locally');
assert.equal(f.operation('dismiss').length,0);

// Native CarPlay taking over screen (CarPlayUI + _browserShown=false) while an active USB upgrade
// is running must be reclaimed via Global.IntentHome (throttled) so progress repaints and restart runs (#378).
f=fresh();metadata(f,{installed:true,installedVersion:'0.3.0-dev.34',revision:'b'.repeat(64)});
f.pick('install');
assert.equal(f.operation('install').length,1);
const callsBeforeCp=f.calls.length;
f.fw._browserShown=false;
f.fw._focusStack=[{id:'carplay'}];
f.fw.getCurrentApp=()=>'carplay';
f.fw.getCurrCtxtId=()=>'CarPlayUI';
f.fw.common.getCommonTransitionData();
assert.equal(f.dialog,undefined,'transition tears down progress overlay');
f.advance(250);
const homeCalls=f.calls.slice(callsBeforeCp).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome');
assert.equal(homeCalls.length,1,'active upgrade sends Global.IntentHome to reclaim screen from CarPlayUI');
f.advance(250);
const homeCallsThrottled=f.calls.slice(callsBeforeCp).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome');
assert.equal(homeCallsThrottled.length,1,'Global.IntentHome reclaim is rate-limited');
// Simulate MMUI returning HomeScreen -> progress repaints and completed install proceeds to restart.
f.fw._browserShown=true;
f.fw._focusStack=[{id:'system'}];
f.fw.getCurrentApp=()=>'system';
f.fw.getCurrCtxtId=()=>'HomeScreen';
f.advance(300);
assert.equal(f.dialog.props.contentStyle,'style27','progress overlay repaints on HomeScreen');
f.reply(f.operation('install')[0],commit(f));
assert.equal(f.operation('restart').length,1,'reclaimed upgrade proceeds cleanly to restart');

// Safety: reverse camera (backupparking), phone call, mobile911, and mixed carplay+backupparking
// during active upgrade must NEVER trigger Global.IntentHome.
for (const [label, curApp, topApp] of [
  ['reverse camera', 'backupparking', 'backupparking'],
  ['phone call', 'phone', 'phone'],
  ['mobile911', 'mobile911', 'mobile911'],
  ['carplay behind backupparking', 'carplay', 'backupparking'],
  ['carplay behind mobile911', 'carplay', 'mobile911'],
]) {
  f=fresh();metadata(f,{installed:true,installedVersion:'0.3.0-dev.34',revision:'b'.repeat(64)});
  f.pick('install');
  const before=f.calls.length;
  f.fw._focusStack=[{id:topApp}];
  f.fw.getCurrentApp=()=>curApp;
  f.fw.getCurrCtxtId=()=>'Active';
  f.fw.common.getCommonTransitionData();
  f.advance(1500);
  assert.equal(
    f.calls.slice(before).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,
    0,
    `${label} must never be interrupted during upgrade`
  );
}

// Android Auto overlay is also reclaimed, second reclaim fires after the 1000 ms throttle window,
// and an exception from getCurrentApp/sendEventToMmui does not kill the wake retry loop.
f=fresh();metadata(f,{installed:true,installedVersion:'0.3.0-dev.34',revision:'b'.repeat(64)});
f.pick('install');
const callsBeforeAa=f.calls.length;
f.fw._browserShown=false;
f.fw._focusStack=[{id:'androidauto'}];
let throwOnce=true;
f.fw.getCurrentApp=()=>{if(throwOnce){throwOnce=false;throw new Error('transient');}return 'androidauto';};
f.fw.getCurrCtxtId=()=>'AndroidAutoUI';
f.fw.common.getCommonTransitionData();
f.advance(50);
assert.equal(f.calls.slice(callsBeforeAa).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,0,'first wake survived throw');
f.advance(250);
assert.equal(f.calls.slice(callsBeforeAa).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,1,'androidauto reclaimed after wake retry');
f.advance(1000);
assert.equal(f.calls.slice(callsBeforeAa).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,2,'second reclaim fires after 1000 ms throttle');

// Non-interference: unresolved phase and OpenConnectCompletion must NOT reclaim CarPlay.
f=fresh();metadata(f,{installed:true,installedVersion:'0.3.0-dev.34',revision:'b'.repeat(64)});
f.pick('install');
f.reply(f.operation('install')[0],null);
assert.equal(f.operation('install').length,1);
f.advance(25000);
assert.match(f.dialog.props.title,/Unable to confirm/);
const callsBeforeUnres=f.calls.length;
f.fw._browserShown=false;
f.fw._focusStack=[{id:'carplay'}];
f.fw.getCurrentApp=()=>'carplay';
f.fw.getCurrCtxtId=()=>'CarPlayUI';
f.fw.common.getCommonTransitionData();
f.advance(2000);
assert.equal(
  f.calls.slice(callsBeforeUnres).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,
  0,
  'unresolved phase must not reclaim CarPlay'
);

f=fresh();metadata(f,{installed:true,installedVersion:'0.3.0-dev.34',revision:'b'.repeat(64),
  completion:{action:'install',version:'0.3.0-dev.34',revision:'b'.repeat(64)}});
const callsBeforeComp=f.calls.length;
f.fw._browserShown=false;
f.fw._focusStack=[{id:'carplay'}];
f.fw.getCurrentApp=()=>'carplay';
f.fw.getCurrCtxtId=()=>'CarPlayUI';
f.fw.common.getCommonTransitionData();
f.advance(2000);
assert.equal(
  f.calls.slice(callsBeforeComp).filter(c=>c[0]==='common'&&c[1]==='Global.IntentHome').length,
  0,
  'OpenConnectCompletion must not reclaim CarPlay'
);

console.log('Preemption recovery: USB chooser, unresolved modal, feedback and completion suspend/re-queue passed');
