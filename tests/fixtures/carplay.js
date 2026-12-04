const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
const folder = process.argv[2], boot = '12345678-1234-1234-1234-123456789abc';
function fixture(shared = {}, load = true, bootToken = boot, sources = {}) {
  const calls = [], events = {}, timers = [], pendingContexts = [];
  let deferContext=false, background=false, contextHandler, contextCompare, nativeContext, nativeFocus, loading, callEnd;
  let now = 0, clock = 0;
  const state = {name: '', storage: new Map(), ...shared};
  const ctx = {log: {error() {}, addSrcFile() {}, debug() {}, info() {}, warn() {}}, Date: {now: () => now},
    setTimeout(fn, ms = 0) {const t = {fn, at: now + ms, live: true};timers.push(t);return t;},
    clearTimeout(t) {if(t)t.live=false;}, setInterval() {}, clearInterval() {}};
  ctx.window = new Proxy(ctx, {});
  Object.defineProperty(ctx, 'name', {get: () => {if(state.failNameRead)throw Error('name read');return state.name;}, set: v => {
    if(state.failName && v.endsWith(':C'))throw Error('name write');state.name=v;
  }});
  ctx.sessionStorage = {getItem: k => {if(state.failRead)throw Error('storage read');return state.storage.get(k) || null;},
    setItem(k,v) {if(state.failStorage)throw Error('storage write');state.storage.set(k,v);}};
  ctx.document = {body: {}, querySelector(selector) {
    return selector.includes('open-connect-token') ? {getAttribute: key => key === 'data-boot' ? bootToken : 'a'.repeat(32)} : null;
  },getElementById() {return null;}, addEventListener(key, fn) {(events[key] ||= []).push(fn);},removeEventListener() {}};
  ctx.XMLHttpRequest=function(){this.open=()=>{};this.setRequestHeader=()=>{};this.abort=()=>{};
    this.send=()=>{this.readyState=4;this.status=200;this.responseText='{"ok":true,"media":null}';this.onreadystatechange();};};
  const apps = {system: {_currentContext: {uiaId:'system',ctxtId:'HomeScreen',contextSeq:1}, _contextTable: {Disclaimer: {controlProperties: {Dialog3Ctrl: {
    defaultSelectCallback(control, action) {if(action==='Global.Yes')fw.sendEventToMmui('common',action);}
  }}}}}};
  const fw = ctx.framework = {_browserShown: true, _frameworkState: 1, _FWK_STATE_IDLE: 1,
    _focusStack: [{id:'system'}], _currTmpltInstance: {contextInfo:{uiaId:'system',ctxtId:'HomeScreen',contextSeq:1}},
    common: {_cachedVuiState: null, getCommonTransitionData() {}}, multicontroller: {getMode: () => 'controllerActive'},
    getCurrentApp() {return this._currTmpltInstance.contextInfo.uiaId;},
    getCurrCtxtId() {return this._currTmpltInstance.contextInfo.ctxtId;}, getAppInstance(id) {return apps[id];},
    _initApp() {}, _processNewFwkState() {}, _multicontrollerEventHandler() {return 'stock input';},
    _focusStackChange(ids) {if(nativeFocus)nativeFocus.call(this,ids);else this._focusStack=ids;},
    _handleMessage(id,m) {
      if(id==='phone'&&m.msgId==='NoCallState'&&callEnd)callEnd.call(apps.phone,m);
      if(id==='common'&&m.msgId==='vuiState')this.common._cachedVuiState=m.params.payload.state;return 'stock message';},
    routeMmuiMsg(m) {
      if(m.msgType==='focusStack') {
        if(loading===m.appIdList[0].id)this._loadingAppJsObj=m;
        else this._focusStackChange(m.appIdList);
      }
      if(m.msgType==='ctxtChg'&&m.ctxtId!=='Idle') {
        cache(m);
        if(!background){if(deferContext)pendingContexts.push(m);else apply(m);}
      }
      if(m.msgType==='msg')return this._handleMessage(m.uiaId,m);
    }, sendEventToMmui(...args) {calls.push(args);},
    instantiateControl(id,parent,kind,props) {return {properties:props, divElt:{classList:{add(){}},style:{}},handleControllerEvent(){},setText1(){},setText2(){}};},
    destroyControl() {return 'destroyed';}};
  ctx.Websockets = function () {this._preInitGuiMsgQueue=[];this._waitMsgArray=[];this._hasInitGui=true;};
  ctx.Websockets.prototype._doRouteMmuiMsg=function(text) {
    let m;try {m=JSON.parse(text);}catch{return;}
    if(!this._hasInitGui)this._preInitGuiMsgQueue.push(m);else fw.routeMmuiMsg(m);
  };
  function cache(m) {
    const app=apps[m.uiaId] ||= {_contextTable:{}};
    if(contextHandler) {
      app.isContextDifferent=contextCompare;
      app.uiaId=m.uiaId;
      app.isContextDifferentFrom=x=>contextCompare(app._currentContext,x);
      app.handleContext=function(x){return contextHandler.call(this,x);};
      if(nativeContext){fw._appStack[m.uiaId]=true;nativeContext.call(fw,m);}
      else contextHandler.call(app,m);
    } else {app._currentContext=m;}
  }
  function apply(m) {
    fw._currTmpltInstance.contextInfo=apps[m.uiaId]._currentContext;
  }
  const context = vm.createContext(ctx);
  function source(name, root=folder) {vm.runInContext(sources[name]||fs.readFileSync(path.join(root,name),'utf8'),context,{filename:name});}
  if(process.argv[3])vm.runInContext(fs.readFileSync(process.argv[3],'utf8'),context);
  source('carplay.js');
  fw.websockets=Object.assign(Object.create(ctx.Websockets.prototype),{_preInitGuiMsgQueue:[],_waitMsgArray:[],_hasInitGui:true});
  function supports() {
    source('runtime.js');source('dialog.js');source('settings.js');
    ctx.OpenConnect={autoshowState:()=>0,protected:()=>false};
  }
  if(load)supports();
  function send(m) {fw.websockets._doRouteMmuiMsg(JSON.stringify(m));}
  function focus(id='system') {send({msgType:'focusStack',appIdList:[{id}]});}
  function msg(id, payload, uiaId='carplay') {send({msgType:'msg',uiaId,msgId:id,params:{payload}});}
  function session(on, id='phone') {msg('SendCPSessionState',on ? {state:true,serialId:id,btMacAddress:''} : {state:false,serialId:'',btMacAddress:''});}
  function menu(wifi=false, nativeReady=true) {msg(wifi?'StatusMenuCarPlayWifi':'StatusMenuVisibleCarPlay',
    wifi?{appName:'carplay',appStatus:'Available'}:{appName:'carplay',state:'Visible'},'system');if(nativeReady)ready();}
  function ready(){msg('TimedSbn_CarplayConnected',{type:1});}
  function advance(ms=0) {
    const end=now+ms;let t;
    while((t=timers.filter(t=>t.live&&t.at<=end).sort((a,b)=>a.at-b.at)[0])) {
      now=t.at;t.live=false;if(++clock>10000)throw Error('timer loop');t.fn();
    }now=end;
  }
  function native(id, ctxt) {
    send({msgType:'ctxtChg',uiaId:id,ctxtId:ctxt,contextSeq:2});focus(id);
  }
  function connect(wifi=false) {session(true);menu(wifi);advance();}
  function count() {return calls.filter(v=>v[1]==='SelectCarPlay').length;}
  function event(type, values={}) {(events[type]||[]).forEach(fn=>fn({type,...values}));}
  focus();
  return {ctx, fw, calls, state, source, supports, session, menu, ready, msg, send, native, focus, advance, count, connect, event, apps,
    run(source){vm.runInContext(source,context);},
    background(id,ctxt,seq=90){background=true;try{send({msgType:'ctxtChg',uiaId:id,ctxtId:ctxt,contextSeq:seq});}finally{background=false;}},
    show(id){apply({uiaId:id});fw._processNewFwkState();},
    contexts(handler,compare){contextHandler=handler;contextCompare=compare;},
    phoneEnd(handler){callEnd=handler;},
    pendingTimers(){return timers.filter(t=>t.live).map(t=>t.at);},
    routing(proto){
      nativeContext=proto._contextChange;nativeFocus=proto._focusStackChange;
      fw._callHandleContext=proto._callHandleContext;fw._captureContext=()=>{};
      fw._appStack={};fw._appInstances=apps;fw.getCurrAppInstance=()=>apps[fw.getCurrentApp()];
      for(const [id,app] of Object.entries(apps)){app.uiaId=id;app.isContextDifferentFrom=x=>contextCompare(app._currentContext,x);}
    },
    delayApp(id){loading=id;},
    finishApp(proto){
      if(proto){
        fw._storeAppLoaded=id=>{fw._appStack[id]=true;};
        proto._appFinishedLoading.call(fw);
      }else fw._focusStackChange(fw._loadingAppJsObj.appIdList);
      loading=null;
    },
    defer(value=true){deferContext=value;},applyContext(){apply(pendingContexts.shift());fw._processNewFwkState();}};
}
let f=fixture();f.connect();assert.equal(f.count(),1,'quiet boot');
f.session(true);f.menu();f.advance();assert.equal(f.count(),1,'duplicate true');
f.session(false);f.connect(true);assert.equal(f.count(),2,'empty-ID disconnect');
let r=fixture(f.state);r.connect();assert.equal(r.count(),0,'connected reload');
r.session(false);r=fixture(r.state);r.connect();assert.equal(r.count(),1,'disconnected reload');
// Two cold kernels can publish the same early-entropy Linux boot_id. OC1's
// previous identity participates in the selector's nonsecret boot token instead.
const repeatedKernel = 'f7a1f4aa-1234-1234-1234-123456789abc';
function coldToken(previous) {
  const h=require('node:crypto').createHash('sha256').update('OCBOOT1|'+repeatedKernel+'|'+'a'.repeat(32)+'|'+previous+'|'+previous+'\n').digest('hex');
  return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20,32);
}
const firstToken=coldToken(repeatedKernel),secondToken=coldToken(firstToken);
assert.notEqual(firstToken,secondToken);
f=fixture({},true,firstToken);f.connect();assert.equal(f.count(),1,'first repeated-UUID cold boot');
r=fixture(f.state,true,firstToken);r.connect();assert.equal(r.count(),0,'same kernel reload stays consumed');
r=fixture(r.state,true,secondToken);r.connect();assert.equal(r.count(),1,'fresh cold kernel can select with repeated Linux UUID');
f=fixture(r.state,true,secondToken);f.connect();assert.equal(f.count(),0,'second kernel reload stays consumed');
f=fixture({failName:true});f.connect();assert.equal(f.count(),1);assert.ok(f.state.storage.get('oc107').endsWith(':C'));
f.state.name='oc107:'+boot+':A';r=fixture(f.state);r.connect();assert.equal(r.count(),0,'fallback C beats stale A');
r.session(false);r.connect();assert.equal(r.count(),1,'verified A/A reconnect');
f=fixture();f.session(true);f.menu();f.event('mousedown');f.advance();assert.equal(f.count(),0,'touch departure');
f=fixture();f.session(true);f.menu();f.fw._multicontrollerEventHandler('goBack');f.advance();assert.equal(f.count(),0,'commander');
for(const late of [false,true]) {
  f=fixture();if(!late){f.session(true);f.menu();}
  f.fw.websockets._waitMsgArray.push(['{"msgType":"focusStack"}',10]);
  f.fw.websockets._doRouteMmuiMsg(['{"msgType":"focusStack"}',10]);
  f.fw.websockets._waitMsgArray=[];
  if(late){f.session(true);f.menu();}
  f.advance();assert.equal(f.count(),0,'forced flush loses focus trust');
  f.focus();f.advance();assert.equal(f.count(),1,'fresh safe focus restores trust');
}
f=fixture();f.fw.websockets._waitMsgArray.push(['reverse',3]);f.connect();assert.equal(f.count(),0);
f.advance(15001);f.fw.websockets._waitMsgArray=[];f.focus();f.advance();assert.equal(f.count(),0,'no renewed expiry');
f=fixture();f.fw.websockets._hasInitGui=false;f.session(true);f.menu();f.event('keydown',{keyCode:72});
f.fw.websockets._hasInitGui=true;
for(const m of f.fw.websockets._preInitGuiMsgQueue)f.fw.routeMmuiMsg(m);
f.advance();assert.equal(f.count(),0,'pre-init input wins');
for(const status of ['Connecting','ActiveCall','IncomingCall']) {
  f=fixture();f.msg('StatusPhoneCall',{phoneCallStatus:status},'system');f.connect();assert.equal(f.count(),0,status);
  f.msg('StatusPhoneCall',{phoneCallStatus:'NoCall'},'system');f.session(false);f.connect();assert.equal(f.count(),1,'later reconnect');
}
for(const end of ['RemoveStateSBN_SiriActive','TimedSBN_SiriError']) {
  f=fixture();f.msg('ShowStateSBN_SiriActive',{},'system');f.connect();assert.equal(f.count(),0,'Siri over Home');
  f.msg(end,{},'system');f.advance();assert.equal(f.count(),0);f.session(false);f.connect();assert.equal(f.count(),1);
}
f=fixture();f.native('audiosettings','AudioTab');f.connect();assert.equal(f.count(),0,'Settings');
f=fixture();f.native('system','DisplayOff');f.connect();assert.equal(f.count(),0,'DisplayOff');
f=fixture();f.native('fmradio','NowPlaying');f.connect();assert.equal(f.count(),1,'audio context uses stock selection');
for(const touch of [false,true]) {
  f=fixture();f.native('system','Disclaimer');f.fw._initApp('system');
  const button={_isEnabled:true,_hasFocus:true,divElt:{contains:v=>v==='agree'}};
  const dialog=f.fw._currTmpltInstance.dialog3Ctrl={buttonCtrl_0:button};
  f.session(true);f.menu();
  if(touch)f.event('mousedown',{target:'agree'});else f.fw._multicontrollerEventHandler('selectStart');
  f.advance();assert.equal(f.count(),0,'Agree held');
  if(touch)f.event('mouseup',{target:'agree'});else f.fw._multicontrollerEventHandler('select');
  f.apps.system._contextTable.Disclaimer.controlProperties.Dialog3Ctrl.defaultSelectCallback(dialog,'Global.Yes');
  f.native('system','HomeScreen');f.advance();assert.equal(f.count(),1,'stock Agree release');
}
f=fixture();f.ctx.OpenConnectMaintenance={autoshowState:()=>2};
f.session(true);f.menu();f.advance();assert.equal(f.count(),0,'independent maintenance holds autoshow');
f.ctx.OpenConnectMaintenance=null;f.session(false);f.connect();assert.equal(f.count(),1,'closed popup releases the next connection');
// Critical messages can precede lazy installer modules; preserve their order.
for (const endBefore of [false,true]) {
  f=fixture({},false);
  f.msg('StatusPhoneCall',{phoneCallStatus:'IncomingCall'},'system');
  if(endBefore)f.msg('StatusPhoneCall',{phoneCallStatus:'NoCall'},'system');
  f.session(true);f.menu();
  if(!endBefore)f.msg('StatusPhoneCall',{phoneCallStatus:'NoCall'},'system');
  f.supports();f.advance();
  assert.equal(f.count(),endBefore?1:0,'call guard at actual edge, not module load');
}
f=fixture({},false);f.session(true);f.menu();f.supports();f.advance();assert.equal(f.count(),1,'early session/menu replay');
f=fixture({},false);f.msg('ShowStateSBN_SiriActive',{},'system');f.session(true);f.menu();
f.msg('RemoveStateSBN_SiriActive',{},'system');f.supports();f.advance();assert.equal(f.count(),0,'early Siri consumes edge');
f=fixture({},false);for(let i=0;i<33;i++)f.msg('StatusPhoneCall',{phoneCallStatus:'NoCall'},'system');
f.session(true);f.menu();f.supports();f.advance();assert.equal(f.count(),0,'bounded early queue overflow refuses selection');
f=fixture();f.session(true);f.menu();f.native('backupparking','Camera');f.advance();assert.equal(f.count(),0,'reverse defers');
f.native('system','HomeScreen');f.advance();assert.equal(f.count(),1,'reverse return resumes original edge');
f=fixture();f.session(true);f.menu();f.native('fmradio','NowPlaying');f.advance();assert.equal(f.count(),0,'ordinary user context departure cancels');
f=fixture();f.session(true);f.menu();f.native('netmgmt','Wifi');f.native('system','HomeScreen');f.advance();assert.equal(f.count(),0,'intervening Settings/native departure stays canceled');
console.log('CarPlay: boot/reconnect, provenance, input, focus, early events, calls, Siri and legacy ownership passed');
// USB script generations reuse the one boot-page observer and control wrappers.
f=fixture();
let d=f.fw.instantiateControl('system',f.ctx.document.body,'Dialog3Ctrl',{buttonConfig:{button1:{appData:'done'}}});
assert.equal(f.ctx.ocCarPlay.dialogs,1);
f.supports();assert.equal(f.ctx.ocCarPlay.dialogs,1,'module reload keeps existing modal accounting');
f.fw.destroyControl(d);f.advance();assert.equal(f.ctx.ocCarPlay.dialogs,0);
f.session(false);f.connect();assert.equal(f.count(),1,'modules bind once across generations');
// A native modal can appear between dialog.js and Settings support loading.
f=fixture({},false);f.source('runtime.js');f.source('dialog.js');
d=f.fw.instantiateControl('system',f.ctx.document.body,'Dialog3Ctrl',{buttonConfig:{button1:{appData:'done'}}});
f.fw.destroyControl(d);f.advance();f.source('settings.js');
assert.equal(f.ctx.ocCarPlay.dialogs,0);


// RAM support can finish after Mazda has already instantiated Disclaimer.
f=fixture({},false);f.native('system','Disclaimer');
const lateButton={_isEnabled:true,_hasFocus:true,divElt:{contains:v=>v==='agree'}};
const lateDialog=f.fw._currTmpltInstance.dialog3Ctrl={buttonCtrl_0:lateButton,properties:{...f.apps.system._contextTable.Disclaimer.controlProperties.Dialog3Ctrl}};
f.supports();f.session(true);f.menu();f.event('mousedown',{target:'agree'});f.event('mouseup',{target:'agree'});
lateDialog.properties.defaultSelectCallback(lateDialog,'Global.Yes');f.native('system','HomeScreen');f.advance();
assert.equal(f.count(),1,'already instantiated stock Agree callback is observed');

// Pending camera context precedes both its focus stack and its visible template.
f=fixture();f.apps.backupparking={_currentContext:{ctxtId:'TVMCameraDisplay'}};
f.session(true);f.defer();
f.send({msgType:'ctxtChg',uiaId:'backupparking',ctxtId:'TVMCameraDisplay',contextSeq:2});
f.menu();f.advance();assert.equal(f.count(),0,'pending loaded camera retains priority over old Home');
f.focus('backupparking');f.applyContext();f.advance();assert.equal(f.count(),0,'visible camera holds');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});
f.focus();f.advance();assert.equal(f.count(),0,'safe focus without applied return still holds');
f.applyContext();f.advance();assert.equal(f.count(),1,'confirmed safe return releases original intent');
// Even a return template cannot reuse Home focus from before the camera request.
f=fixture();f.session(true);f.defer();
f.send({msgType:'ctxtChg',uiaId:'backupparking',ctxtId:'TVMCameraDisplay',contextSeq:2});
f.menu();f.applyContext();f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});
f.applyContext();f.advance();assert.equal(f.count(),0,'return requires a post-camera applied safe focus');
f.focus();f.advance();assert.equal(f.count(),1);
// A later Home action is not exempt merely because reverse happened earlier.
f=fixture();f.session(true);f.native('backupparking','TVMCameraDisplay');
f.native('system','HomeScreen');f.advance();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});
f.menu();f.advance();assert.equal(f.count(),0,'post-return user departure consumes edge');
// Origin identity is a value snapshot: Mazda may mutate the previous context.
f=fixture();f.session(true);f.fw._currTmpltInstance.contextInfo.contextSeq=2;
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:2});
f.menu();f.advance();assert.equal(f.count(),0,'same Home with a new sequence is user departure');
for(const early of [false,true]) {
  f=fixture({},!early);f.session(true);
  f.msg('vuiState',{state:'Listening'},'common');f.msg('vuiState',{state:'Idle'},'common');
  if(early)f.supports();f.menu();f.advance();assert.equal(f.count(),0,'voice consumes edge before menu or support readiness');
  f.session(false);f.connect();assert.equal(f.count(),1,'voice end permits later reconnect');
}
f=fixture();f.session(true);f.fw.common._cachedVuiState='Processing';f.fw._processNewFwkState();f.advance();
f.fw.common._cachedVuiState='Idle';f.menu();f.advance();assert.equal(f.count(),0,'positive cache cancels before menu');
for(const wifi of [false,true]) {
  f=fixture();f.session(true);f.menu(wifi);
  f.msg(wifi?'StatusMenuCarPlayWifi':'StatusMenuVisibleCarPlay',wifi?{appName:'carplay',appStatus:'Unavailable'}:{appName:'carplay',state:'Hidden'},'system');
  f.advance();assert.equal(f.count(),0,'withdrawn menu cannot release intent');
  f.menu(wifi);f.advance();assert.equal(f.count(),1,'fresh availability can release still-unexpired edge');
}
f=fixture();f.session(true);f.menu();
f.msg('StatusMenuCarPlayWifi',{appName:'carplay',appStatus:'Unavailable'},'system');
f.advance();assert.equal(f.count(),1,'unrelated transport withdrawal preserves matching ready mark');
// An unreadable store may hide this boot's consumed mark; only false re-arms.
f=fixture({failName:true});f.connect();
f.state.failName=false;f.state.failRead=true;f.state.name='oc107:'+boot+':A';
r=fixture(f.state);r.connect();assert.equal(r.count(),0,'throwing fallback read cannot repeat consumed connection');
r.state.failRead=false;r.session(true);r.menu();r.advance();assert.equal(r.count(),0,'read recovery alone cannot re-arm');
r.session(false);r.connect();assert.equal(r.count(),1,'actual disconnect reconciles both stores');
f=fixture();f.connect();f.state.failNameRead=true;r=fixture(f.state);r.connect();assert.equal(r.count(),0,'throwing primary read is also ambiguous');
r.state.failNameRead=false;r.session(false);r.connect();assert.equal(r.count(),1);

function bootClient(notice='-',autoMedia=true,sources={}) {
  const x=fixture({},false,boot,sources), loads=[], intervals=[], requests=[], mediaRequests=[], nodes={}, token='a'.repeat(32);
  const query=x.ctx.document.querySelector;
  const head={appendChild(node){node.parentNode=head;if(node.id)nodes[node.id]=node;
    const deliver=()=>{x.source(node.src.split('/').at(-1));node.onload();};deliver.src=node.src;loads.push(deliver);
  },removeChild(node){if(nodes[node.id]===node)delete nodes[node.id];node.parentNode=null;}};
  x.ctx.document.getElementById=id=>nodes[id]||null;
  x.ctx.utility={loadScript(src,props,done){head.appendChild({...props,src,onload:done});}};
  x.ctx.document.querySelector=s=>s==='head'?head:s.includes('open-connect-version')?{getAttribute:()=> '0.3.0-dev.18'}:
    s.includes('open-connect-notice')?{getAttribute:()=>notice}:query(s);
  x.ctx.document.createElement=()=>({});
  x.ctx.setInterval=fn=>{intervals.push(fn);return fn;};
  x.ctx.XMLHttpRequest=function(){this.open=()=>{};this.setRequestHeader=()=>{};this.abort=()=>{};this.send=body=>{this.body=body;
    if(body.split('|')[3]==='media'){
      mediaRequests.push(this);
      if(autoMedia){this.readyState=4;this.status=200;this.responseText='{"ok":true,"media":null}';this.onreadystatechange();}
    }
    else requests.push(this);};};
  x.source('runtime.js');
  return Object.assign(x,{token,requests,mediaRequests,complete(){while(loads.length)loads.shift()();},
    legacyUSB(sessionToken='c'.repeat(32),advance=true){
      const launch=fs.readFileSync(path.join(folder,'session.sh'),'utf8').match(/navigate "(javascript:void\(setTimeout[^\n]+)"/)[1]
        .replaceAll('$runtime','/tmp/open-connect/sessions/session-ABC123').replaceAll('$token',sessionToken).replaceAll('$port','15557');
      const source=launch.slice('javascript:'.length);require('acorn').parse(source,{ecmaVersion:5});x.run(source);if(advance)x.advance();
    },
    reply(r,value){r.readyState=4;r.status=200;r.responseText=JSON.stringify(value);r.onreadystatechange();},
    offer(token,session){const r=mediaRequests.at(-1);r.readyState=4;r.status=200;r.responseText=JSON.stringify({ok:true,media:{token,session}});r.onreadystatechange();},
    deliver(name){const i=loads.findIndex(fn=>fn.src.endsWith('/'+name));assert.ok(i>=0,name);loads.splice(i,1)[0]();},
    tick(){intervals.forEach(fn=>fn());x.advance();}});
}
// Use the real installed receiver and Settings owner check before the accepted
// loader has executed. An ordinary drive never publishes an owned loader node.
f=bootClient();f.complete();f.connect();assert.equal(f.count(),1,'ordinary drive does not hold CarPlay');
f=bootClient('-',false);f.deliver('dialog.js');f.deliver('settings.js');
f.offer('c'.repeat(32),'session-ABC123');
assert.equal(f.ctx.ocCarPlay.owner(),2,'eligible loader holds Home before asset execution');
f.connect();assert.equal(f.count(),0,'ready CarPlay yields to delayed loader');
const pendingNode=f.ctx.document.getElementById('oc-maintenance-loader');
f.apps.usbaudio={_messageTable:{TimedSbn_ConnectionStatus(){return 'native';}}};
f.fw._initApp('usbaudio');
f.apps.usbaudio._messageTable.TimedSbn_ConnectionStatus({params:{payload:{status:'Connected',type:'UMASS',usb:'A'}}});
f.offer('e'.repeat(32),'session-DEF456');
assert.equal(pendingNode.parentNode,null);assert.equal(f.ctx.ocCarPlay.owner(),2,'replacement keeps the loader hold');
f.advance(65000);assert.equal(f.ctx.ocCarPlay.owner(),0,'delivery timeout releases the existing node hold');
f.deliver('loader.js');assert.equal(f.ctx.__ocMaintenanceLoading,undefined,'late superseded loader is passive');
f.session(false);f.connect();assert.equal(f.count(),1,'later connection proceeds after timeout');

// The actual dev.22 owner sees only __ocUSBLoading, not dev.23's node guard.
const legacy={};
for(const name of ['carplay.js','runtime.js','dialog.js','settings.js']){
  legacy[name]=require('node:child_process').execFileSync('git',[
    'show','71472aa42892a48e1f1b4a9562d8e8e6aa9def3a:cmu/installer/'+name
  ],{cwd:path.resolve(folder),encoding:'utf8'});
}
f=bootClient('-',true,legacy);f.complete();f.connect();
assert.equal(f.count(),1,'actual dev.22 ordinary drive allows CarPlay');
for(const stage of ['loader','helper','metadata']){
  f=bootClient('-',true,legacy);f.complete();
  const client=f.ctx.OpenConnect,menus=f.ctx.OpenConnectSettings,dialogs=f.ctx.OpenConnectInstaller,owner=f.ctx.ocCarPlay.owner;
  f.legacyUSB();const discovery=f.ctx.__ocUSBLoading;
  if(stage!=='loader')f.deliver('loader.js');
  if(stage==='metadata'){
    f.deliver('maintenance.js');f.reply(f.requests.at(-1),{ok:true,closed:false});
    assert.equal(f.requests.at(-1).body.split('|')[3],'settings');
  }
  assert.equal(f.ctx.ocCarPlay.owner(),2,'actual dev.22 holds priority during '+stage);
  f.connect();assert.equal(f.count(),0,'no SelectCarPlay during '+stage);
  if(stage==='metadata'){
    f.reply(f.requests.at(-1),{ok:true,revision:'b'.repeat(64),installed:true,retained:false,
      restart:false,pending:false,version:'0.3.0-dev.23',installedVersion:'0.3.0-dev.22'});
    f.reply(f.requests.at(-1),{ok:true,closed:false});
    assert.equal(f.ctx.ocCarPlay.dialogs,1,'native chooser owns the first display');
    assert.equal(f.ctx.__ocUSBLoading,undefined);assert.equal(discovery.owner,null);
    f.ctx.OpenConnectMaintenance.close();
  }else{
    f.advance(65000);assert.equal(f.ctx.__ocUSBLoading,undefined,'undelivered '+stage+' abandons within the entry budget');
    f.deliver(stage==='loader'?'loader.js':'maintenance.js');
    assert.equal(f.ctx.OpenConnectMaintenance,undefined,'late paired delivery stays passive');
  }
  assert.equal(f.ctx.ocCarPlay.owner,owner);assert.equal(f.ctx.ocCarPlay.owner(),0);
  assert.equal(f.ctx.OpenConnect,client);assert.equal(f.ctx.OpenConnectSettings,menus);assert.equal(f.ctx.OpenConnectInstaller,dialogs);
  f.session(false);f.connect();assert.equal(f.count(),1,'ordinary connection proceeds after '+stage+' abandonment/close');
}
console.log('Actual dev.22 CarPlay: loader/helper/metadata priority, first display, timeout, late delivery and ordinary drive passed');

for(const stage of ['probe','metadata']){
  f=bootClient('-',true,legacy);f.complete();f.legacyUSB();
  f.deliver('loader.js');f.deliver('maintenance.js');
  if(stage==='metadata')f.reply(f.requests.at(-1),{ok:true,closed:false});
  // B's entry and the native readiness messages are separate queued callbacks.
  f.legacyUSB('d'.repeat(32),false);f.session(true);f.menu();f.advance();
  assert.equal(f.count(),0,'replacement preserves CarPlay priority during '+stage);
  assert.equal(f.ctx.__ocUSBLoading.token,'d'.repeat(32));
  f.advance(65000);
}
console.log('Legacy discovery replacement keeps CarPlay priority through synchronous old-client cleanup');

f=bootClient();f.session(true);f.menu();f.advance();assert.equal(f.count(),0,'ordinary boot awaits real support callbacks');
f.complete();assert.equal(f.count(),1,'ready callback pumps first connection without another message');
f=bootClient('installed');f.complete();f.tick();assert.equal(f.requests.length,1);
f.advance(34000);f.session(true);f.advance();
f.advance(1001);f.menu();f.advance();assert.equal(f.count(),0,'proof expiry cannot send the same canceled edge');
f.session(false);f.connect();assert.equal(f.count(),1,'expired superseded proof does not block later sessions');
// Mazda appends independent script requests. Completion priority must exist
// before its asset runs, even after all three CarPlay observers become ready.
f=bootClient('installed');f.session(true);f.menu();f.deliver('dialog.js');f.deliver('settings.js');f.advance();
assert.equal(f.ctx.ocCarPlay.loaded,7);assert.equal(f.requests.length,0);assert.equal(f.count(),0,'notice priority precedes delayed completion delivery');
f.deliver('maintenance.js');f.tick();assert.equal(f.requests.length,1);assert.equal(f.requests[0].body.split('|')[3],'completion');
f=bootClient('installed');f.deliver('dialog.js');f.deliver('settings.js');f.advance(35000);
assert.equal(f.ctx.__ocCompletionLoading,undefined);f.deliver('maintenance.js');f.tick();
assert.equal(f.requests.length,0,'timed-out completion asset remains passive');f.connect();assert.equal(f.count(),1,'completion delivery timeout releases later connections');
console.log('Astra regressions: pending reverse, ownership, proof expiry, startup, input/voice, menu withdrawal and storage ambiguity passed');

// Stock GuiFramework treats Idle as a no-op, including background CarPlay.
f=fixture();f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'Idle',contextSeq:7});f.focus();
f.connect();assert.equal(f.count(),1,'background Idle does not block a Home connection');
f.session(false);f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'Idle',contextSeq:8});f.connect();
assert.equal(f.count(),2,'background Idle also preserves later reconnects');
f=fixture();f.session(true);f.defer();
f.send({msgType:'ctxtChg',uiaId:'backupparking',ctxtId:'TVMCameraDisplay',contextSeq:2});
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'Idle',contextSeq:7});f.menu();f.advance();
assert.equal(f.count(),0,'ignoring Idle cannot replace a real pending camera transition');
f.focus('backupparking');f.applyContext();f.advance();assert.equal(f.count(),0);
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();f.applyContext();f.advance();
assert.equal(f.count(),1,'original pending reverse still requires a confirmed safe return');

// DisplayOff is irreversible for the current generation, even before lazy
// Settings evaluation and after the latest context has already become Home.
f=bootClient();f.native('system','Disclaimer');f.session(true);f.menu();
f.native('system','DisplayOff');f.native('system','HomeScreen');
f.complete();f.advance();assert.equal(f.count(),0,'early DisplayOff survives Home replacement');
f.session(false);f.connect();assert.equal(f.count(),1,'DisplayOff does not block an actual subsequent connection');

// Applied reverse return must be recorded before another MMUI event, without
// depending on whether the zero-delay eligibility timer gets a turn.
for(const yieldTimer of [false,true]) {
  f=fixture();f.session(true);f.native('backupparking','TVMCameraDisplay');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();
  if(yieldTimer)f.advance();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:4});f.menu();f.advance();
  assert.equal(f.count(),0,'second Home entry cancels with timer turn='+yieldTimer);
}
// The first session can precede both a validator binding and menu readiness.
f=bootClient('installed');f.session(true);
assert.doesNotThrow(()=>f.complete(),'installed-notice ownership query waits for validator');
assert.equal(f.count(),0);f.menu();f.tick();assert.equal(f.requests.length,1);
const proof=f.requests[0],completion=f.ctx.OpenConnectCompletion;
assert.ok(completion,'completion owner exists before proof');
f.reply(proof,{ok:true,revision:'b'.repeat(64),package:'d'.repeat(64),boot,
  notice:'installed',installedVersion:'0.3.0-dev.18',completionReady:true});
f.advance();assert.equal(f.ctx.OpenConnectCompletion,completion,'valid proof keeps its live completion owner');
assert.equal(f.count(),0,'completion proof keeps priority after validation binds');
console.log('Final review regressions: Idle no-op, early DisplayOff, event-ordered reverse return and lazy validator passed');
// Replay the same reverse/Home ordering when all messages preceded Settings.
f=bootClient();f.session(true);f.native('backupparking','TVMCameraDisplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:4});f.menu();
f.complete();f.advance();assert.equal(f.count(),0,'second lazy Home entry cannot become the reverse return');
f=bootClient();f.session(true);f.native('backupparking','TVMCameraDisplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();f.menu();
f.complete();f.advance();assert.equal(f.count(),1,'one safe lazy reverse return preserves startup opportunity');

// Connections can start while a temporary context is already on screen.
for(const [id,ctx] of [['backupparking','TVMCameraDisplay'],['system','Disclaimer']]) {
  for(const yieldTimer of [false,true]) {
    f=fixture();f.native(id,ctx);f.session(true);
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();
    if(yieldTimer)f.advance();
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:4});f.menu();f.advance();
    assert.equal(f.count(),0,'temporary-origin second Home cancels '+ctx+' timer='+yieldTimer);
  }
  f=fixture();f.native(id,ctx);f.session(true);
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();f.menu();f.advance();
  assert.equal(f.count(),1,'single safe return remains eligible from '+ctx);
}

// A later reverse interruption must retain the safe screen established after
// connecting on a temporary screen, including before lazy Settings loads.
for(const lazy of [false,true]) {
  for(const [id,ctx] of [['backupparking','TVMCameraDisplay'],['system','Disclaimer']]) {
    for(const returned of ['HomeScreen','Entertainment']) {
      for(const yieldTimer of [false,true]) {
        f=lazy?bootClient():fixture();f.native(id,ctx);f.session(true);
        f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();
        if(yieldTimer)f.advance();
        f.native('backupparking','TVMCameraDisplay');
        f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:returned,contextSeq:5});f.focus();f.menu();
        if(lazy)f.complete();f.advance();
        assert.equal(f.count(),returned==='HomeScreen'?1:0,
          'temporary '+ctx+' -> Home -> reverse -> '+returned+' lazy='+lazy+' timer='+yieldTimer);
      }
    }
  }
}
console.log('Temporary-origin reverse preserves Home baseline: ready/lazy Home and Entertainment controls passed');

function mutationReplay(handler,compare,label) {
  f=bootClient();f.contexts(handler,compare);f.native('system','Disclaimer');f.session(true);
  f.native('backupparking','TVMCameraDisplay');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:13});f.focus();
  const first=f.apps.system._currentContext;
  assert.ok(f.ctx.ocCarPlay.early.some(m=>m._cp.ctx&&m._cp.ctx[1]==='HomeScreen'&&m._cp.ctx[2]===13),'applied Home identity snapshotted');
  assert.ok(first,'first Home retained by BaseApp');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:14});
  assert.equal(first.contextSeq,14,label+' really mutated the prior received object');
  f.menu();f.complete();f.advance();assert.equal(f.count(),0,label+' preserves original event sequence across lazy load');
  f.session(false);f.connect();assert.equal(f.count(),1,label+' permits a later real connection');
  f=bootClient();f.contexts(handler,compare);f.native('system','Disclaimer');f.session(true);
  f.native('backupparking','TVMCameraDisplay');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:13});f.focus();f.menu();
  f.complete();f.advance();assert.equal(f.count(),1,label+' single-return control');
}
function differentContext(a,b) {return !a||!b||a.uiaId!==b.uiaId||a.ctxtId!==b.ctxtId;}
mutationReplay(function(m) {
  if(this.isContextDifferent(this._currentContext,m))this._currentContext=m;
  else this._currentContext.contextSeq=m.contextSeq;
},differentContext,'authored mutable-context fixture');
if(process.argv[3]) {
  const stock={guiConfig:{testMode:false},log:{addSrcFile(){},debug(){},info(){},warn(){},error(){},writeError(){}}};
  const base=path.join(path.dirname(process.argv[3]),'BaseApp.js');
  vm.runInNewContext(fs.readFileSync(base,'utf8'),stock,{filename:base});
  mutationReplay(stock.BaseApp.prototype._handleContext,stock.BaseApp.prototype._isContextDifferent,'stock v74 BaseApp');
  console.log('Stock BaseApp Home 13 -> 14 mutation replay passed');
}
console.log('Remaining P2 regressions: temporary-origin baseline and immutable early contexts passed');

// Mazda caches non-focused app contexts without changing the displayed page.
// Contacts can arrive before or after the CarPlay edge, including during load.
function backgroundReplay(stock) {
function make(lazy) {
  const x=lazy?bootClient():fixture();
  if(stock){x.contexts(stock.BaseApp.prototype._handleContext,stock.BaseApp.prototype._isContextDifferent);x.routing(stock.GuiFramework.prototype);if(stock.phoneApp)x.phoneEnd(stock.phoneApp.prototype._NoCallStateMsgHandler);}
  return x;
}
for(const lazy of [false,true]) {
  for(const before of [false,true]) {
    for(const [id,ctxt] of [['contacts','Contacts'],['sms','Inbox'],['btaudio','NowPlaying']]) {
      f=make(lazy);
      if(before)f.background(id,ctxt);f.session(true);
      if(!before)f.background(id,ctxt);f.menu();
      if(lazy)f.complete();f.advance();
      assert.equal(f.count(),1,'background cache does not block Home '+id+' before='+before+' lazy='+lazy);
    }
  }
  // Focus makes an otherwise background context a real departure. A later
  // background update cannot erase it, even if Home returns before lazy load.
  f=make(lazy);f.session(true);
  f.background('fmradio','NowPlaying',2);f.background('contacts','Contacts',3);
  f.focus('fmradio');f.show('fmradio');f.focus();f.show('system');f.menu();
  if(lazy)f.complete();f.advance();
  assert.equal(f.count(),0,'applied audio focus departure survives background cache and return lazy='+lazy);
  for(const [id,ctxt] of [['phone','ActiveCall'],['system','DisplayOff']]) {
    f=make(lazy);f.session(true);f.background(id,ctxt);f.menu();
    if(lazy)f.complete();f.advance();assert.equal(f.count(),0,'background safety remains binding '+id+' lazy='+lazy);
  }
  f=make(lazy);f.session(true);f.background('backupparking','TVMCameraDisplay');f.menu();
  if(lazy)f.complete();f.advance();assert.equal(f.count(),0,'pending reverse remains binding lazy='+lazy);
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();f.advance();
  assert.equal(f.count(),1,'safe focused return releases reverse lazy='+lazy);
  f=make(lazy);f.native('emnavi','Active');f.session(true);f.menu();
  if(lazy)f.complete();f.advance();assert.equal(f.count(),1,'active Mazda Nav is eligible lazy='+lazy);
}
f=make(false);f.native('emnavi','NaviPreparing');f.connect();
assert.equal(f.count(),0,'unqualified Nav preparation stays guarded');
// Priority requests can precede the connection while their templates and
// focus changes have not applied. Background cache traffic cannot clear them.
for(const lazy of [false,true]) {
  for(const [id,ctxt,nav] of [['backupparking','TVMCameraDisplay',false],['phone','ActiveCall',false],['system','DisplayOff',true]]) {
    f=make(lazy);if(nav)f.native('emnavi','Active');
    f.background(id,ctxt);f.session(true);f.background('contacts','Contacts');f.menu();
    if(lazy)f.complete();f.advance();
    assert.equal(f.count(),0,'pre-edge priority '+ctxt+' lazy='+lazy);
  }
  for(const contacts of [false,true]) {
    f=make(lazy);f.session(true);f.background('backupparking','TVMCameraDisplay');
    if(contacts)f.background('contacts','Contacts');f.focus();f.menu();
    if(lazy)f.complete();f.advance();
    assert.equal(f.count(),0,'unchanged Home cannot acknowledge pending reverse contacts='+contacts+' lazy='+lazy);
    f.focus('backupparking');f.show('backupparking');
    f.background('backupparking','Idle');
    if(contacts)f.background('contacts','Contacts');f.focus();f.show('system');f.advance();
    assert.equal(f.count(),1,'actual cached Home return releases reverse contacts='+contacts+' lazy='+lazy);
  }
  f=make(lazy);f.session(true);f.background('contacts','Contacts',2);f.delayApp('contacts');
  f.focus('contacts');f.focus();f.finishApp(stock&&stock.GuiFramework.prototype);
  f.show('contacts');f.focus();f.show('system');f.menu();
  if(lazy)f.complete();f.advance();
  assert.equal(f.count(),0,'delayed applied Contacts departure survives newer Home ingress lazy='+lazy);
}
for(const pairs of [16,40]) {
  f=make(true);f.session(true);
  for(let i=0;i<pairs;i++){f.background('contacts','Contacts',10+i);f.focus();}
  assert.ok(f.ctx.ocCarPlay.early.length<10,'unchanged focus/background cache stay outside bounded history');
  f.menu();f.complete();f.advance();assert.equal(f.count(),1,'benign startup traffic retains first edge pairs='+pairs);
  f.session(false);f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:50});
  f.focus();f.connect();assert.equal(f.count(),2,'benign startup traffic retains reconnect pairs='+pairs);
}
// All native call dialogs retain priority before a phone-focus or status event.
for(const lazy of [false,true]) {
  for(const ctxt of ['IncomingCall','ActiveCall','CallWaiting','MultipleCallWaiting','BTMultipleCall']) {
    f=make(lazy);f.background('phone',ctxt);f.session(true);f.menu();
    if(lazy)f.complete();f.advance();assert.equal(f.count(),0,'pre-edge call dialog '+ctxt+' lazy='+lazy);
    f.msg('NoCallState',{},'phone');f.session(false);f.connect();
    assert.equal(f.count(),1,'explicit call end permits subsequent connection '+ctxt+' lazy='+lazy);
  }
  for(const tick of [false,true]) {
    f=make(lazy);f.session(true);f.native('backupparking','TVMCameraDisplay');
    f.background('system','DisplayOff');if(tick)f.advance();
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});f.focus();f.menu();
    if(lazy)f.complete();f.advance();
    assert.equal(f.count(),0,'DisplayOff consumes the generation during camera ownership lazy='+lazy+' tick='+tick);
    f.session(false);f.connect();assert.equal(f.count(),1,'observed wake allows a later connection');
  }
  for(const refocus of [false,true]) {
    f=make(lazy);f.background('phone','ActiveCall');const cached=f.apps.phone._currentContext;
    f.msg('NoCallState',{},'phone');assert.equal(f.apps.phone._currentContext,cached,'NoCallState retains native cached context');
    if(refocus){f.focus('phone');f.show('phone');}
    if(lazy)f.complete();
    if(refocus){f.connect();assert.equal(f.count(),0,'phone display still guards selection after call-end');}
    f.focus();f.show('system');f.session(false);f.connect();
    assert.equal(f.count(),1,'cached phone focus cannot revive an ended call refocus='+refocus+' lazy='+lazy);
    f.session(false);f.background('phone','ActiveCall',91);f.connect();
    assert.equal(f.count(),1,'a genuinely new call context restores priority');
  }
}
// Missing critical history is not resolved by an unrelated CarPlay disconnect.
for(const priority of ['camera','call']) {
  f=make(true);for(let i=0;i<32;i++)f.menu(false,false);
  if(priority==='camera')f.background('backupparking','TVMCameraDisplay');
  else f.msg('StatusPhoneCall',{phoneCallStatus:'IncomingCall'},'system');
  assert.equal(f.ctx.ocCarPlay.early.length,32,'bounded queue actually filled');
  assert.ok(f.ctx.ocCarPlay.busy&8,'critical history was dropped');
  f.session(true);f.menu();f.complete();f.advance();assert.equal(f.count(),0,'overflow prevents first selection '+priority);
  f.session(false);f.connect();assert.equal(f.count(),0,'disconnect cannot resolve dropped '+priority+' history');
}
// Native SessionActive/WifiAvailable precede resource_status becoming ready.
// Only a delivered native ready message releases the request; time alone cannot.
for(const lazy of [false,true]) {
  f=make(lazy);f.session(true);f.menu(false,false);if(lazy)f.complete();
  f.advance();assert.equal(f.count(),0,'menu availability alone cannot select lazy='+lazy);
  f.advance(200);f.ready();f.advance();assert.equal(f.count(),1,'native ready releases immediately lazy='+lazy);
  f.ready();f.menu();f.advance();assert.equal(f.count(),1,'duplicate ready never retries');
  f=make(lazy);f.session(true);f.menu(false,false);if(lazy)f.complete();
  f.advance(750);assert.equal(f.count(),0,'elapsed time cannot substitute for native readiness');
  f.advance(1000);assert.equal(f.count(),0,'still waiting for genuine native readiness');
  f.ready();f.advance();assert.equal(f.count(),1,'a later ready cue releases once');
  f=make(lazy);f.session(true);f.menu(false,false);f.native('syssettings','SystemTab');
  if(lazy)f.complete();f.advance(751);assert.equal(f.count(),0,'Settings departure cancels pending readiness');
  f=make(lazy);f.session(true);f.menu(false,false);f.native('backupparking','TVMCameraDisplay');
  if(lazy)f.complete();f.ready();f.advance(751);assert.equal(f.count(),0,'camera keeps priority over ready cue');
  f.native('system','HomeScreen');f.advance();assert.equal(f.count(),1,'confirmed safe return may use delivered ready cue');
}
f=make(false);f.session(true);f.menu(false,false);
const pendingReady={msgType:'msg',uiaId:'carplay',msgId:'TimedSbn_CarplayConnected',params:{payload:{type:1}},
  _cp:{seq:f.ctx.ocCarPlay.edge().seq+100,delivered:false}};
f.ctx.ocCarPlay.signal(pendingReady);f.advance();assert.equal(f.count(),0,'ingress alone is not delivered ready');
pendingReady._cp.delivered=true;f.ctx.ocCarPlay.pump();assert.equal(f.count(),1,'delivered native ready releases selection');
f=make(false);f.session(true);f.ready();f.advance();assert.equal(f.count(),0,'ready alone still requires matching menu');
f.menu(false,false);f.advance();assert.equal(f.count(),1,'ready before menu remains eligible');
f=make(false);f.ready();f.session(true);f.menu(false,false);f.advance();
assert.equal(f.count(),0,'stale ready before session does not release selection');
f.advance(750);assert.equal(f.count(),0,'stale cue is not replaced by elapsed time');
f.ready();f.advance();assert.equal(f.count(),1);
f=make(false);f.session(true);f.menu(false,false);f.advance(500);f.session(false);
f.session(true);f.menu(false,false);f.advance(250);assert.equal(f.count(),0,'elapsed time cannot release the new generation');
f.ready();f.advance();assert.equal(f.count(),1,'new generation native ready releases once');
f=make(true);f.session(true);f.menu(false,false);f.ready();
assert.ok(f.ctx.ocCarPlay.early.some(m=>m.msgId==='TimedSbn_CarplayConnected'),'native ready retained before Settings support loads');
f.complete();f.advance();assert.equal(f.count(),1,'early ready replays with original generation');
for(const lazy of [false,true]) {
  for(const nav of [false,true]) {
    for(const menuAt of [35,810]) {
      f=make(lazy);if(nav)f.native('emnavi','Active');f.session(true);
      f.advance(menuAt);f.menu(false,false);if(lazy)f.complete();f.advance();
      assert.equal(f.count(),0,'menu at '+menuAt+' cannot bypass missing ready lazy='+lazy+' nav='+nav);
      if(menuAt<750){f.advance(750-menuAt);assert.equal(f.count(),0,'750ms does not dispatch');}
      f.advance(900-Math.max(menuAt,750));f.ready();f.advance();
      assert.equal(f.count(),1,'slow native ready dispatches at900ms lazy='+lazy+' nav='+nav);
    }
  }
}
f=make(false);f.session(true);
for(let i=0;i<8;i++){
  f.menu(false,false);f.msg('StatusMenuVisibleCarPlay',{appName:'carplay',state:'Hidden'},'system');
}
f.advance();assert.deepEqual(f.pendingTimers(),[15000],'visibility cycles leave only the original expiry timer');
f.session(false);f.advance();assert.deepEqual(f.pendingTimers(),[],'disconnect leaves no readiness/fallback timer');
f=make(false);f.session(true);f.menu(false,false);f.fw._frameworkState=2;f.advance(15001);
f.fw._frameworkState=1;f.ready();f.advance();assert.equal(f.count(),0,'readiness cannot renew expired intent');
f=make(false);
let idleTimers=0;
const origSetTimeout=f.ctx.setTimeout;
f.ctx.setTimeout=(fn,ms)=>{idleTimers++;return origSetTimeout(fn,ms);};
for(let i=0;i<100;i++){
  f.msg('StatusUpdateAudio',{value:i},'system');
  f.advance();
}
assert.equal(idleTimers,0,'idle UI messages schedule zero timers without a pending connection');
assert.deepEqual(f.pendingTimers(),[],'no pending timers after idle traffic');
f.ctx.setTimeout=origSetTimeout;
f.msg('StatusPhoneCall',{phoneCallStatus:'IncomingCall'},'system');
f.session(true);f.menu(false,false);f.ready();f.advance();
assert.equal(f.count(),0,'pre-connection safety tracking still suppresses after idle traffic');
console.log('Live regressions: non-focused cache, applied focus history, safety priority, active Nav and idle timer guard passed');

// Keyboard Enter on Disclaimer Agree must release ocCarPlay.holding so HomeScreen can autoshow.
f=fixture();f.native('system','Disclaimer');f.fw._initApp('system');
{
  const button={_isEnabled:true,_hasFocus:true,divElt:{contains:()=>false}};
  const dialog=f.fw._currTmpltInstance.dialog3Ctrl={buttonCtrl_0:button};
  f.session(true);f.menu();
  f.event('keydown',{keyCode:13});
  f.apps.system._contextTable.Disclaimer.controlProperties.Dialog3Ctrl.defaultSelectCallback(dialog,'Global.Yes');
  f.native('system','HomeScreen');f.advance();
  assert.equal(f.ctx.ocCarPlay.holding,false);
  assert.equal(f.count(),1,'Enter on Disclaimer Agree releases holding and autoshows CarPlay');
}

// owner() combines multiple owners with max so 2 (cancel) beats 1 (wait), and check()
// cancels on dialogs/blocked/dOff/voice even when another owner is 1 (wait).
f=fixture();
f.ctx.OpenConnectMaintenance={autoshowState:()=>1};
f.ctx.OpenConnect={autoshowState:()=>2};
assert.equal(f.ctx.ocCarPlay.owner(),2,'owner 2 dominates owner 1');
f.session(true);f.menu();f.advance();
assert.equal(f.ctx.ocCarPlay.edge(),null,'owner 2 cancels edge despite maintenance 1');
f=fixture();
f.ctx.OpenConnectMaintenance={autoshowState:()=>1};
f.ctx.OpenConnect={autoshowState:()=>0};
f.ctx.ocCarPlay.dialogs=1;
f.session(true);f.menu();f.advance();
assert.equal(f.ctx.ocCarPlay.edge(),null,'dialogs=1 cancels edge even when owner returns 1');
// Missing framework.common in owner() does not throw.
f=fixture();const savedCommon=f.fw.common;f.fw.common=null;
assert.equal(f.ctx.ocCarPlay.owner(),0);
f.fw.common=savedCommon;

// Waking from system/DisplayOff to system/HomeScreen without focusStack clears dOff,
// while background phone ctxtChg during DisplayOff keeps dOff active.
f=fixture();
f.native('system','DisplayOff');
f.background('phone','DialPad');
f.connect();assert.equal(f.count(),0,'background phone ctxtChg does not clear DisplayOff');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:3});
f.session(false);f.connect();
assert.equal(f.count(),1,'same-app system wake from DisplayOff clears dOff without focusStack');

// Throwing inside stock _doRouteMmuiMsg still clears at via finally.
f=fixture();
const realRoute=f.fw.routeMmuiMsg;
f.fw.routeMmuiMsg=()=>{throw Error('boom');};
assert.throws(()=>f.send({msgType:'msg',uiaId:'system',msgId:'Test'}),/boom/);
f.fw.routeMmuiMsg=realRoute;
f.connect();assert.equal(f.count(),1,'recovery after throwing _doRouteMmuiMsg');

// Stale ocCarPlay.holding clears automatically if Disclaimer exits without mouseup/select.
f=fixture();
const discBtn={_isEnabled:true,_hasFocus:true,divElt:{contains:()=>true}};
f.fw._currTmpltInstance={contextInfo:{uiaId:'system',ctxtId:'Disclaimer',contextSeq:1},dialog3Ctrl:{buttonCtrl_0:discBtn}};
assert.equal(f.ctx.ocCarPlay.agree({type:'mousedown',target:{}}),true);
assert.equal(f.ctx.ocCarPlay.holding,true);
// Simulate Disclaimer auto-dismissal (transition to HomeScreen) with no mouseup/select event.
f.fw._currTmpltInstance={contextInfo:{uiaId:'system',ctxtId:'HomeScreen',contextSeq:2}};
f.connect();
assert.equal(f.ctx.ocCarPlay.holding,false,'stale holding cleared when Disclaimer button is gone');
assert.equal(f.count(),1,'CarPlay autoshow not permanently suppressed after missed mouseup');

// Pressing physical Home during Mazda's 'Connecting to CarPlay' loading alerts
// (system/SourceReconnect CarPlay, carplay/ConnectingDevice, btpairing/ConnectingDevice)
// skips autoshow for that connection even with no DOM event, then re-arms after disconnect (#379).
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:10,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:11});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'physical Home during system/SourceReconnect(CarPlay) skips autoshow');
f.session(false);
f.connect(true);
assert.equal(f.count(),1,'disconnect after Home-skip re-arms CarPlay autoshow');

f=fixture();
f.native('carplay','ConnectingDevice');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:12});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'physical Home during carplay/ConnectingDevice skips autoshow');
f.session(false);
f.connect(true);
assert.equal(f.count(),1,'disconnect after ConnectingDevice Home-skip re-arms autoshow');

f=fixture();
f.native('btpairing','ConnectingDevice');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:13});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'physical Home during btpairing/ConnectingDevice skips autoshow');

// Non-CarPlay SourceReconnect (e.g. BTAudio) -> Home must NOT suppress CarPlay autoshow.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:14,params:{payload:{audioSource:'BTAudio'}}});
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:15});
f.focus('system');
f.connect(true);
assert.equal(f.count(),1,'non-CarPlay SourceReconnect does not suppress CarPlay autoshow');

// Clicking on-screen Home (Global.IntentHome) during ConnectingDevice on a reconnect
// (where firstConnection=false) suppresses edge creation immediately in SendCPSessionState(true),
// isolating the fw.sendEventToMmui wrapper (without it, f.session(true) creates a non-null edge).
f=fixture();
f.connect(true);assert.equal(f.count(),1);
f.session(false);
f.native('carplay','ConnectingDevice');
f.fw.sendEventToMmui('common','Global.IntentHome');
f.session(true);
assert.equal(f.ctx.ocCarPlay.edge(),null,'Global.IntentHome wrapper prevents edge creation before HomeScreen arrives');
f.menu(true);f.advance();
assert.equal(f.count(),1,'Global.IntentHome wrapper skips reconnect autoshow');

// Wireless CarPlay SourceReconnect (audioSource='CarPlayWifi') -> Home also skips autoshow (#379).
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:17,params:{payload:{audioSource:'CarPlayWifi'}}});
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:18});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'physical Home during system/SourceReconnect(CarPlayWifi) skips autoshow');

// TimedSbn_CarplaySessionFailure clears connectingAlert and any pending skipConnectUntil.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:19,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.msg('TimedSbn_CarplaySessionFailure',{});
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:20});
f.focus('system');
f.connect(true);
assert.equal(f.count(),1,'TimedSbn_CarplaySessionFailure clears connectingAlert so subsequent HomeScreen does not suppress');

// skipConnectUntil expires cleanly after 60 s so a much-later connection still autoshows.
f=fixture();
f.native('carplay','ConnectingDevice');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:21});
f.focus('system');
f.advance(60001);
f.connect(true);
assert.equal(f.count(),1,'skipConnectUntil expires after 60 s');

// B1-1: Reverse camera during ConnectingDevice + CarPlay connects in reverse -> exiting reverse to HomeScreen
// must NOT destroy the valid deferred reverse edge.
f=fixture();
f.native('carplay','ConnectingDevice');
f.native('backupparking','TVMCameraDisplay');
f.connect(true);
assert.equal(f.count(),0,'deferred while in reverse camera');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:22});
f.focus('system');
f.advance();
assert.equal(f.count(),1,'exiting reverse camera to HomeScreen fires deferred CarPlay autoshow (B1-1)');

// B1-2: SourceReconnect(CarPlay) -> reverse camera -> exit reverse directly to HomeScreen -> CarPlay connects 3 s later
// must NOT be falsely suppressed as a Home press on SourceReconnect.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:23,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.native('backupparking','TVMCameraDisplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:24});
f.focus('system');
f.advance(3000);
f.connect(true);
assert.equal(f.count(),1,'exiting reverse camera straight to HomeScreen does not falsely suppress autoshow (B1-2)');

// B1-bonus: Reverse camera during ConnectingDevice that genuinely returns to ConnectingDevice
// re-arms connectingAlert, so pressing Home afterwards still skips autoshow.
f=fixture();
f.native('carplay','ConnectingDevice');
f.native('backupparking','TVMCameraDisplay');
f.focus('carplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:25});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'returning from reverse camera back to ConnectingDevice re-arms Home skip');

// B2-1: Opening CarPlay from system/Applications -> ConnectingDevice -> physical Home delivers focusStack([system])
// BEFORE ctxtChg(system/HomeScreen) (exposing stale cached Applications) -> must still suppress autoshow.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'Applications',contextSeq:26});
f.focus('system');
f.native('carplay','ConnectingDevice');
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:27});
f.connect(true);
assert.equal(f.count(),0,'focusStack([system]) with stale cached Applications before HomeScreen still suppresses (B2-1)');

// B2-2: Boot with system/SourceReconnect(CarPlay) -> normal CarPlayUI session -> disconnect ->
// focusStack([system]) arrives BEFORE ctxtChg(HomeScreen) exposing old cached SourceReconnect(CarPlay) ->
// must NOT re-arm connectingAlert or suppress reconnect 5 s later.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:28,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.connect(true);
f.native('carplay','CarPlayUI');
f.advance(600000);
f.session(false);
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:29});
f.advance(5000);
f.connect(true);
assert.equal(f.count(),1,'stale cached SourceReconnect(CarPlay) on post-disconnect focusStack does not suppress reconnect (B2-2)');

// Lazy-loaded carplay/ConnectingDevice: ctxtChg queued before focusStack([carplay]) and delivered via _handleMessage
// after carplayApp loads -> pressing Home still skips autoshow.
f=fixture();
const lazyMsg={msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:30};
f.fw.routeMmuiMsg(lazyMsg);
f.apps.carplay._currentContext=null;
f.focus('carplay');
f.apps.carplay._currentContext=lazyMsg;
f.fw._currTmpltInstance.contextInfo=lazyMsg;
f.fw._handleMessage('carplay',lazyMsg);
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:31});
f.focus('system');
f.connect(true);
assert.equal(f.count(),0,'lazy-loaded carplay/ConnectingDevice delivered via _handleMessage still suppresses on Home');

// R2-B1: Stock mutable BaseApp._handleContext mutates contextSeq in place when (uiaId, ctxtId) is unchanged,
// retaining the old object's _cp.seq. Verify repeat ConnectingDevice and fresh Applications return still work.
function mutableFixture() {
  const x=fixture();
  x.contexts(function(m) {
    if(this.isContextDifferent(this._currentContext,m))this._currentContext=m;
    else this._currentContext.contextSeq=m.contextSeq;
  },differentContext);
  return x;
}
// R2-B1 #1: Repeat carplay/ConnectingDevice after Home-skip + silent connect/disconnect still suppresses on Home.
f=mutableFixture();
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:11});f.focus('carplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:12});f.focus('system');
f.connect(true);assert.equal(f.count(),0,'first Home-skip suppresses');
f.session(false);
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:13});f.focus('carplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:14});f.focus('system');
f.connect(true);assert.equal(f.count(),0,'repeat carplay/ConnectingDevice under mutable BaseApp still suppresses (R2-B1 #1)');

// R2-B1 #2: Retry carplay/ConnectingDevice after TimedSbn_CarplaySessionFailure still suppresses on Home.
f=mutableFixture();
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:15});f.focus('carplay');
f.msg('TimedSbn_CarplaySessionFailure',{});
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:16});f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:17});f.focus('carplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:18});f.focus('system');
f.connect(true);assert.equal(f.count(),0,'retry carplay/ConnectingDevice after session failure still suppresses (R2-B1 #2)');

// R2-B1 #3: Repeat btpairing/ConnectingDevice after Home-skip still suppresses on Home.
f=mutableFixture();
f.send({msgType:'ctxtChg',uiaId:'btpairing',ctxtId:'ConnectingDevice',contextSeq:19});f.focus('btpairing');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:20});f.focus('system');
f.connect(true);assert.equal(f.count(),0);
f.session(false);
f.send({msgType:'ctxtChg',uiaId:'btpairing',ctxtId:'ConnectingDevice',contextSeq:21});f.focus('btpairing');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:22});f.focus('system');
f.connect(true);assert.equal(f.count(),0,'repeat btpairing/ConnectingDevice under mutable BaseApp still suppresses (R2-B1 #3)');

// R2-B1 #4: Fresh return to system/Applications under mutable BaseApp clears connectingAlert so a much-later
// Home press from Applications does NOT falsely suppress CarPlay autoshow.
f=mutableFixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'Applications',contextSeq:23});f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'ConnectingDevice',contextSeq:24});f.focus('carplay');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'Applications',contextSeq:25});f.focus('system');
f.advance(30000);
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:26});f.focus('system');
f.connect(true);assert.equal(f.count(),1,'fresh system/Applications return under mutable BaseApp clears connectingAlert (R2-B1 #4)');

// R2-B2 #1: SourceReconnect(CarPlay) -> backupparking -> focusStack([system]) BEFORE ctxtChg(HomeScreen)
// must NOT re-arm connectingAlert from cached SourceReconnect(CarPlay) or suppress boot autoshow.
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:27,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.native('backupparking','TVMCameraDisplay');
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:28});
f.advance(3000);
f.connect(true);assert.equal(f.count(),1,'focusStack-first reverse exit after SourceReconnect(CarPlay) does not suppress (R2-B2 #1)');

// R2-B2 #2: SourceReconnect(CarPlay) -> carplay/ConnectingDevice -> backupparking -> focusStack([system])
// BEFORE ctxtChg(HomeScreen) must NOT re-arm connectingAlert from cached SourceReconnect(CarPlay).
f=fixture();
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:29,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.native('carplay','ConnectingDevice');
f.native('backupparking','TVMCameraDisplay');
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:30});
f.advance(3000);
f.connect(true);assert.equal(f.count(),1,'focusStack-first reverse exit after SourceReconnect->ConnectingDevice does not suppress (R2-B2 #2)');

// P1 #2 (runs under both mock and stock BaseApp/GuiFramework): Stale cached Session 1 CarPlayUI
// on _focusStackChange must NOT trigger spurious Global.IntentHome or collapse reclaimUntil.
f=make(false);
const homeCntStale=()=>f.calls.filter(v=>v[0]==='common'&&v[1]==='Global.IntentHome').length;
f.connect(true);
f.native('carplay','CarPlayUI');
f.session(false);
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:31});
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:32,params:{payload:{audioSource:'CarPlay'}}});
f.focus('system');
f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:33});
f.focus('system');
// Stale focusStack([carplay]) arrives before a new ctxtChg, exposing cached Session 1 CarPlayUI.
f.focus('carplay');
assert.equal(homeCntStale(),0,'stale cached CarPlayUI on _focusStackChange does not trigger spurious reclaim (P1 #2)');
// Real native CarPlayUI takeover >3 s later must still bounce back because reclaimUntil was not collapsed.
f.advance(4000);
f.fw._browserShown=false;
f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:34});
f.focus('carplay');
assert.equal(homeCntStale(),1,'real CarPlayUI takeover after stale focusStack still bounces back (P1 #2)');

}
backgroundReplay();

// PR #412 startup Home-cancel + native CarPlayUI reclaim regressions
(function pr412Tests() {
  const hc = (x) => x.calls.filter(v => v[0] === 'common' && v[1] === 'Global.IntentHome').length;

  // P1 #5: Pre-connect SendCPSessionState(false) when liveDevice==="" while SourceReconnect is on screen
  // must NOT clear connectingAlert, and after Home must NOT wipe skipConnectUntil.
  let f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:31,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.session(false);
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:32});
  f.focus('system');
  f.session(false);
  f.connect(true);
  assert.equal(f.count(),0,'pre-connect SendCPSessionState(false) preserves both connectingAlert and skipConnectUntil (P1 #5)');

  // Native CarPlayUI takeover at t=0 (no prior f.advance) bounces back immediately.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:33,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:34});
  f.focus('system');
  f.fw._browserShown = false;
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),1,'reclaim fires cleanly at t=0 without prior advance');

  // Native CarPlayUI takeover with _browserShown=false: 1 s throttle, exact 3 s non-extension cap,
  // and 3-attempt cap within 3 s window.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:35,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:36});
  f.focus('system');
  f.advance(2000);
  f.connect(true);
  assert.equal(f.count(),0,'ocCarPlay autoshow suppressed');
  f.fw._browserShown = false;
  f.native('carplay','CarPlayUI'); // t=2000 -> #1, reclaimUntil=5000
  assert.equal(hc(f),1,'native CarPlayUI takeover bounces back via Global.IntentHome even with _browserShown=false');
  f.advance(400); // t=2400 (<1 s throttle)
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:37});
  assert.equal(hc(f),1,'reclaim throttled within 1 s');
  f.advance(1100); // t=3500 -> #2 (reclaimUntil MUST stay 5000, not slide to 6500)
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:38});
  assert.equal(hc(f),2,'native retry within 3 s window bounces back');
  f.advance(1000); // t=4500 -> #3 (still < 5000, hits 3-attempt cap)
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:39});
  assert.equal(hc(f),3,'3rd native retry within 3 s window bounces back');
  // Test non-extension at t=5500 (between unextended 5000 and hypothetical extended 6500) on a 2-reclaim run.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:40,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:41});
  f.focus('system');
  f.advance(2000);
  f.connect(true);
  f.native('carplay','CarPlayUI'); // t=2000 -> #1, reclaimUntil=5000
  f.advance(1500); // t=3500 -> #2 (reclaimUntil stays 5000)
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:42});
  assert.equal(hc(f),2);
  f.advance(2000); // t=5500 (> 5000, < 6500)
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:43});
  assert.equal(hc(f),2,'3 s post-reclaim cap does not slide on retry (blocked at t=5500)');

  // 4th attempt within 3 s is blocked by reclaimCount >= 3 cap.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:44,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:45});
  f.focus('system');
  f.advance(1000);
  f.native('carplay','CarPlayUI'); // t=1000 -> #1, reclaimUntil=4000
  f.advance(1000); // t=2000 -> #2
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:46});
  f.advance(1000); // t=3000 -> #3
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:47});
  assert.equal(hc(f),3,'3rd attempt fires');
  f.advance(1000); // t=4000 -> expired/capped
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:48});
  assert.equal(hc(f),3,'4th attempt blocked by cap/expiry');
  // P1 #3: Delayed SendCPSessionState(true) MUST NOT resurrect exhausted/expired reclaimUntil!
  f.advance(500); // t=4500 (still inside 60 s skipConnectUntil)
  f.connect(true);
  assert.equal(f.count(),0,'autoshow still suppressed');
  f.advance(1100);
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:49});
  assert.equal(hc(f),3,'SendCPSessionState(true) does not resurrect expired/exhausted reclaimUntil (P1 #3)');

  // P1 #3b: Throw in fw.sendEventToMmui clears reclaim and delayed SendCPSessionState(true) does not resurrect it.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:50,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:51});
  f.focus('system');
  const origSend = f.fw.sendEventToMmui;
  let threw = false;
  f.fw.sendEventToMmui = () => { threw = true; throw Error('mmui down'); };
  f.advance(1000);
  f.native('carplay','CarPlayUI');
  assert.equal(threw,true,'reclaim attempted and caught throw');
  f.fw.sendEventToMmui = origSend;
  f.advance(200);
  f.connect(true);
  f.advance(1200);
  f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:52});
  assert.equal(hc(f),0,'SendCPSessionState(true) does not resurrect reclaim cleared by throw (P1 #3)');

  // P1 #4: Synthetic Global.IntentHome MUST NOT pollute inputCount via dialog.js wrapper and break cold-boot firstConnection autoshow.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:53,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:54});
  f.focus('system');
  f.advance(1000);
  f.native('carplay','CarPlayUI'); // synthetic Global.IntentHome fires
  assert.equal(hc(f),1);
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:55});
  f.focus('system');
  f.msg('TimedSbn_CarplaySessionFailure',{}); // startup attempt fails before SendCPSessionState(true)
  f.advance(1000);
  f.connect(true); // next real connection on cold boot (firstConnection still true)
  assert.equal(f.count(),1,'synthetic reclaim Global.IntentHome does not pollute inputCount or break cold-boot autoshow (P1 #4)');

  // Active disconnect (hadLive === true) clears reclaimUntil so subsequent connection is unaffected.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:56,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:57});
  f.focus('system');
  f.advance(1000);
  f.connect(true);
  f.session(false); // real disconnect (hadLive === true)
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),0,'real disconnect (hadLive===true) clears reclaimUntil');

  // Explicit SelectCarPlay and non-Global carplay events clear reclaim; carplay Global.* does NOT.
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:58,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:59});
  f.focus('system');
  f.fw.sendEventToMmui('carplay','Global.GoBack'); // must NOT clear reclaim
  f.advance(1000);
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),1,'carplay Global.* event does not clear reclaim');
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:60,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:61});
  f.focus('system');
  f.fw.sendEventToMmui('carplay','SelectDevice');
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),0,'explicit carplay non-Global event cancels reclaim');
  f = fixture();
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:62,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:63});
  f.focus('system');
  f.fw.sendEventToMmui('system','SelectCarPlay');
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),0,'explicit SelectCarPlay cancels reclaim');

  // P1 #1 & P2 #6: Mixed-state safety guards for backupparking, phone, and mobile911
  // (including when fw.getCurrentApp()==='carplay' and focusList is null after _waitMsgArray flush).
  for (const safeApp of ['backupparking','phone','mobile911']) {
    // Case A: focusList[0].id === safeApp while fw.getCurrentApp() is still 'carplay'
    f = fixture();
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:64,params:{payload:{audioSource:'CarPlay'}}});
    f.focus('system');
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:65});
    f.focus('system');
    f.fw._currTmpltInstance = {contextInfo:{uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:66}};
    f.focus(safeApp);
    f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:67});
    assert.equal(hc(f),0,'focusList[0]==='+safeApp+' blocks reclaim even when getCurrentApp()===carplay (P1 #1)');

    // Case B: _waitMsgArray non-string flush clears focusList=null while fw._focusStack[0].id === safeApp
    f = fixture();
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:68,params:{payload:{audioSource:'CarPlay'}}});
    f.focus('system');
    f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:69});
    f.focus('system');
    f.fw._currTmpltInstance = {contextInfo:{uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:70}};
    f.fw._focusStack = [{id: safeApp}];
    f.fw.websockets._doRouteMmuiMsg(undefined); // non-string clears focusList=null
    f.send({msgType:'ctxtChg',uiaId:'carplay',ctxtId:'CarPlayUI',contextSeq:71});
    assert.equal(hc(f),0,'fw._focusStack[0]==='+safeApp+' blocks reclaim when focusList is null (P1 #1)');
  }

  // P2 #7: Backward wall-clock step while reclaimUntil is active clears reclaim instead of extending indefinitely.
  f = fixture();
  f.advance(100000);
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'SourceReconnect',contextSeq:72,params:{payload:{audioSource:'CarPlay'}}});
  f.focus('system');
  f.send({msgType:'ctxtChg',uiaId:'system',ctxtId:'HomeScreen',contextSeq:73});
  f.focus('system');
  f.advance(-90000); // clock steps backward by 90 s (reclaimUntil - now = 150000 > 60000)
  f.native('carplay','CarPlayUI');
  assert.equal(hc(f),0,'backward wall-clock step clears reclaim instead of extending window (P2 #7)');
}());
if(process.argv[3]) {
  const stock={guiConfig:{testMode:false},log:{addSrcFile(){},debug(){},info(){},warn(){},error(){},writeError(){}}};
  for(const name of ["BaseApp.js","GuiFramework.js"]) {
    const source=path.join(path.dirname(process.argv[3]),name);
    vm.runInNewContext(fs.readFileSync(source,"utf8"),stock,{filename:source});
  }
  if(process.argv[5]) {
    stock.framework={registerAppLoaded(){}};stock.clearInterval=()=>{};
    vm.runInNewContext(fs.readFileSync(process.argv[5],'utf8'),stock,{filename:process.argv[5]});
  }
  backgroundReplay(stock);
  console.log("Exact stock GuiFramework context/cache/focus and BaseApp replays passed");
}
