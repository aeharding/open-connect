const assert=require('node:assert/strict'),path=require('node:path'),fixture=require('./runtime-fixture.js');
const f=fixture(path.dirname(process.argv[2]));f.install();const ui=f.ctx.OpenConnectInstaller;
assert.equal(ui.choose,undefined);assert.equal(ui.complete,undefined,'installed helper has no installer popup');
const close=ui.message(f.fw,'Title','Text',{button1:{label:'OK',appData:'done'}},()=>{});
assert.equal(typeof close,'function');assert.equal(ui.message(f.fw,'Another','Text',{},()=>{}),false);
const d=f.dialog;close();assert.equal(d.destroyed,true);
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
f.nativeSettings();assert.equal(ui.claim(f.fw),true);
const p=ui.progress(f.fw,'Applying changes','Do not turn off the car.',()=>{});
assert.equal(p.update('Restarting Mazda Connect','Do not turn off the car.'),true);
assert.equal(f.dialog.props.contentStyle,'style27');p.close();ui.release(f.fw);
assert.equal(f.fw.common.handleControllerEvent,f.oldInput);assert.equal(f.fw.common.getCommonTransitionData,f.oldTransition);
ui.about(f.fw,f.version,()=>{});assert.match(f.dialog.props.text1,/Open Connect/);f.pick('done');
ui.confirmUninstall(f.fw,false,()=>{});assert.deepEqual(Object.values(f.dialog.props.buttonConfig).map(b=>b.appData),['cancel','uninstall']);
f.pick('cancel');assert.equal(f.fw.common._openConnectDialog,undefined);
// Translucent connecting overlay: style14, fullScreen:false (DialogBG_Style01), top != 0px, Home untouched,
// StatusBar touch passthrough (incl. drag across y=64 boundary), content touch blocked, goBack cancels.
{
 const home=f.armHome();
 let connCancelled=0;
 const conn=ui.connecting(f.fw,'Connecting Pixel 7a',()=>{connCancelled+=1;});
 assert.ok(conn);
 assert.equal(f.dialog.props.contentStyle,'style14');
 assert.equal(f.dialog.props.fullScreen,false);
 assert.equal(f.dialog.props.text1,'Connecting Pixel 7a');
 assert.notEqual(f.dialog.divElt.style.top,'0px','connecting scrim must preserve 64px StatusBar');
 assert.notEqual(home.button._holdTimeoutId,null,'connecting scrim must leave StatusBar Home hold intact');
 for(const key of Object.keys(home.original))assert.equal(home.button.properties[key],home.original[key]);
 // Touch in StatusBar (clientY < 64) passes through; drag below y=64 still lets matching mouseup through.
 assert.equal(f.touch('mousedown',undefined,{clientY:30}).stopped,undefined);
 assert.equal(f.touch('mouseup',undefined,{clientY:200}).stopped,undefined,'matching mouseup after StatusBar mousedown must pass through');
 // Subsequent content-area touches (clientY >= 64) are blocked cleanly.
 for(const type of ['mousedown','mouseup','click']){
  const e=f.touch(type,undefined,{clientY:200});
  assert.equal(e.stopped,true);assert.equal(e.defaultPrevented,true);
 }
 // Commander directional / select / goBackStart / goBackHold are swallowed; goBack cancels.
 for(const key of ['cw','ccw','select','selectStart','selectHold','left','right','up','down','goBackStart','goBackHold']){
  assert.equal(f.fw.common.handleControllerEvent(key,false),undefined);
 }
 assert.equal(connCancelled,0);
 assert.equal(conn.update('Connecting Pixel 8'),true);
 assert.equal(f.dialog.props.text1,'Connecting Pixel 8');
 f.fw.common.handleControllerEvent('goBack',false);
 assert.equal(connCancelled,1,'goBack must cancel translucent connecting overlay');
 assert.equal(f.dialog,undefined);
 assert.equal(f.fw.common.handleControllerEvent,f.oldInput);
 assert.equal(f.touch('click',undefined,{clientY:200}).stopped,undefined);
}
// Global.StartHelp / Global.StartExamples cancel translucent connecting overlay and restore handlers.
for(const event of ['Global.StartHelp','Global.StartExamples']){
 const x=fixture(path.dirname(process.argv[2]));x.install();const helper=x.ctx.OpenConnectInstaller,home=x.armHome();
 let cancelled=0;
 const c=helper.connecting(x.fw,'Connecting Pixel 7a',()=>{cancelled+=1;});
 assert.ok(c);
 assert.equal(x.fw.common._messageTable[event](),'native voice');
 assert.equal(cancelled,1);assert.equal(x.dialog,undefined);
 assert.equal(x.fw.common.handleControllerEvent,x.oldInput);assert.equal(x.fw.common.getCommonTransitionData,x.oldTransition);
 for(const key of Object.keys(home.messages))assert.equal(x.fw.common._messageTable[key],home.messages[key]);
}
// message(..., initialFocus): valid non-negative finite integers pass through; NaN / Infinity / negative / float fall back to 0.
for(const [arg,expected] of [[1,1],[0,0],[NaN,0],[Infinity,0],[-1,0],[1.5,0],[undefined,0]]){
 const c=ui.message(f.fw,'Confirm','Body',{button1:{label:'Cancel',appData:'cancel'},button2:{label:'OK',appData:'ok'}},()=>{},arg);
 assert.equal(typeof c,'function');assert.equal(f.dialog.props.initialFocus,expected);c();
}
console.log('Installed dialog helper: native input, progress, connecting scrim, About and uninstall lifecycle passed');
for(const event of ['Global.StartHelp','Global.StartExamples']){
 const x=fixture(path.dirname(process.argv[2]));x.install();const helper=x.ctx.OpenConnectInstaller,home=x.armHome();
 assert.equal(helper.claim(x.fw),true);const progress=helper.progress(x.fw,'Applying','Keep power on',()=>{});
 assert.ok(progress);assert.equal(home.button._holdTimeoutId,null);assert.equal(home.button._isEnabled,false);
 for(const key of ['select','selectStart','selectHold','goBack','goBackHold','cw','ccw','left','leftHold','right','rightHold','up','upHold','down','downHold'])assert.equal(x.fw.common.handleControllerEvent(key,false),undefined);
 for(const type of ['mousedown','mouseup','click']){const e=x.touch(type);assert.equal(e.stopped,true);assert.equal(e.defaultPrevented,true);}
 x.advance(600);assert.deepEqual(home.fired,[],'prearmed hold is released without firing any callback');
 assert.equal(x.fw.common._messageTable[event](),'native voice');assert.equal(x.dialog,undefined);
 assert.equal(x.fw.common.handleControllerEvent,x.oldInput);assert.equal(x.fw.common.getCommonTransitionData,x.oldTransition);
 for(const key of Object.keys(home.original))assert.equal(home.button.properties[key],home.original[key]);
 for(const key of Object.keys(home.messages))assert.equal(x.fw.common._messageTable[key],home.messages[key]);
 assert.equal(x.touch('click').stopped,undefined);helper.release(x.fw);
}
console.log('Installed native progress: touch/commander suppression, Home hold cleanup and exact Help/Examples restoration passed');
// Re-entrant destroyControl cannot drive ocCarPlay.dialogs negative.
{
 const x=fixture(path.dirname(process.argv[2]));
 x.ctx.ocCarPlay={loaded:0,early:[],cancel(){},pump(){},wrap(){}};
 const origDestroy=x.fw.destroyControl;
 let reenter=true;
 x.fw.destroyControl=function(c){if(reenter){reenter=false;return x.fw.destroyControl(c);}return origDestroy.call(this,c);};
 x.install();
 const d=x.fw.instantiateControl('system',x.ctx.document.body,'Dialog3Ctrl',{buttonConfig:{button1:{appData:'done'}}});
 assert.equal(x.ctx.ocCarPlay.dialogs,1);
 x.fw.destroyControl(d);
 assert.equal(x.ctx.ocCarPlay.dialogs,0);
}
