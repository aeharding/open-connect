const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let queued;
const animations=new Map();
const element=require("./ui-element.js");
const ctx = {document: {body: {}}, log: {error(e) { throw Error(e); }},
    setTimeout(fn,ms) { const id={animation:ms===900}; if(id.animation) animations.set(id,fn); else queued=fn; return id; },
    clearTimeout(id) { if(id&&id.animation) animations.delete(id); else queued=null; }};
ctx.window=ctx;
function idle() { const fn=queued; queued=null; if (fn) { fn(); } }
function settle() { while(animations.size) { const [id,fn]=animations.entries().next().value; animations.delete(id); fn(); } }
for (const path of process.argv.slice(2)) { vm.runInNewContext(fs.readFileSync(path, "utf8"), ctx); }
const settings = ctx.OpenConnectSettings;
const open=settings.open;
settings.open=(...args)=>{const result=open(...args);settle();return result;};
const pages = [], calls = [];
const offscreen = {removeChild(node) { node.parentNode = null; }, appendChild(n) { n.parentNode = this; }};
const parent = {removeChild(node) { node.parentNode = null; }, appendChild(n) { n.parentNode = this; }};
const input = () => "stock input", send = (...args) => calls.push(args);
const transition = () => "stock transition";
const host = {divElt: element(parent), list2Ctrl: {},
    handleControllerEvent: input};
const fw = {getCurrentApp: () => "syssettings", getCurrCtxtId: () => "SystemTab",
    _frameworkState: 1, _FWK_STATE_IDLE: 1, _currTmpltInstance: host, _offscreenTemplateParent: offscreen,
    common: {getCommonTransitionData: transition}, multicontroller: {getMode: () => "controllerActive"},
    sendEventToMmui: send,
    instantiateTemplate(app, container, type, props) {
        assert.equal(type, "List2Tmplt"); assert.equal(app, "syssettings"); assert.equal(container, offscreen);
        const ctrl = props.List2Ctrl;
        ctrl.updateItems = (first,last) => {
            assert.ok(first>=0&&last>=first&&last<ctrl.dataList.items.length);
        };
        pages.push({ctrl, list2Ctrl: ctrl, divElt: element(offscreen), events: [], cleanUps: 0,
            cleanUp() { this.cleaned = true; this.cleanUps += 1; }, handleControllerEvent(e) { this.events.push(e); return "consumed"; }});
        return pages.at(-1);
    }};
let values = {touch: 1, warning: 0}, reply;
const writes = [];
const store = {read: () => values, write(...args) { reply = args.pop(); writes.push(args); }};
const pick = i => {
    const ctrl = pages.at(-1).ctrl, rows = ctrl.dataList.items;
    if(typeof i==="string") i=rows.findIndex(row=>row.appData===i);
    if (rows[i].image1 === "radio") { rows.forEach((row,index) => { row.checked = index === i; }); }
    const result=ctrl.selectCallback(ctrl, rows[i].appData);settle();return result;
};
const back = () => {fw.sendEventToMmui("common", "Global.GoBack");settle();};
assert.equal(typeof settings.open(fw, store), "function");
assert.equal(settings.open(fw, store), false);
assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Always enabled");
assert.equal(pages.at(-1).ctrl.dataList.items[0].labelWidth, "wide");
assert.equal(pages.at(-1).ctrl.checkMinChangeInterval,undefined);
pick(0);
let page = pages.at(-1);
assert.deepEqual(Array.from(page.ctrl.dataList.items, row => row.text1), ["Factory behavior", "Always enabled", "Always disabled", "Always enabled (menus & nav)"]);
assert.equal(page.ctrl.checkMinChangeInterval,0);
assert.deepEqual(Array.from(page.ctrl.dataList.items, r => [r.image1,r.checked]), [["radio",false],["radio",true],["radio",false],["radio",false]]);
assert.equal(host.handleControllerEvent("ccw"), "consumed");
assert.deepEqual(writes, []);
pick(0); pick(1); pick(0);
assert.equal(pages.at(-1),page);
assert.deepEqual(Array.from(page.ctrl.dataList.items,r=>r.checked),[true,false,false,false]);
assert.deepEqual(writes,[["touch",1,0]]);
back(); assert.equal(pages.at(-1).ctrl.dataList.items[0].label1,"Factory behavior");
back(); assert.equal(host.divElt.style.display,"");
assert.deepEqual(writes,[["touch",1,0]]);
settings.open(fw,store); pick(0); pick(1);
assert.deepEqual(writes,[["touch",1,0]]);
values={touch:0,warning:0}; reply(values);
assert.deepEqual(writes,[["touch",1,0],["touch",0,1]]);
values={touch:1,warning:0}; reply(values);
assert.equal(pages.at(-1).ctrl.title.text1,"Touchscreen");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.checked),[false,true,false,false]);
pick(3);
assert.deepEqual(writes,[["touch",1,0],["touch",0,1],["touch",1,3]]);
values={touch:3,warning:0}; reply(values);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.checked),[false,false,false,true]);
back(); assert.equal(pages.at(-1).ctrl.dataList.items[0].label1,"Unrestricted");
pick(0); pick(1);
values={touch:1,warning:0}; reply(values);
back(); pick(1); pick(1); back(); back(); idle();
assert.equal(host.handleControllerEvent,input); assert.equal(fw.sendEventToMmui,send);
values={touch:1,warning:1}; reply(null); // acknowledgement lost after the write
assert.equal(fw.common.getCommonTransitionData,transition); assert.deepEqual(calls,[]);
settings.open(fw,store); pick(0); pick(0); idle(); reply(values);
assert.match(pages.at(-1).ctrl.title.text1,/could not be confirmed/); back();
assert.equal(host.divElt.style.display,"");
assert.equal(settings.open(fw,{read:()=>({touch:4,warning:1})}),false);
console.log("Native radio selection is immediate; saves coalesce across Back and re-entry");

const baseSelect = (c, value) => "stock:" + value;
const stockRows = [{appData: "language"}, {appData: "SelectAbout"}];
const list = {dataList: {items: stockRows, itemCount: 2}, properties: {selectCallback: baseSelect},
    setDataList(data) { this.dataList = data; this.rendered = 0; },
    updateItems(first,last) { assert.equal(first,0); this.rendered = last + 1; }};
host.list2Ctrl = list;
let readyCalls = 0;
const stockReady = () => { readyCalls++; };
const app = {_contextTable: {SystemTab: {readyFunction: stockReady}}, _currentContextTemplate: host};
const detach = settings.attach(fw,app,store);
assert.equal(list.dataList.items.length, 3);
assert.equal(stockRows.length, 2); assert.equal(list.rendered, 3);
const refreshed = [{appData:"language"},{appData:"distance"},{appData:"SelectAbout"}];
list.setDataList({items:refreshed, itemCount:3, vuiSupport:false});
assert.deepEqual(Array.from(list.dataList.items,r=>r.appData),["language","distance","open-connect-settings","SelectAbout"]);
assert.equal(list.dataList.vuiSupport,false);
list.dataList.items[list.dataList.itemCount-1].disabled=true;
assert.equal(refreshed[2].disabled,true);
assert.equal(list.properties.selectCallback(list,"language"),"stock:language");
app._contextTable.SystemTab.readyFunction();
assert.equal(list.dataList.itemCount,4);
list.properties.selectCallback(list,"open-connect-settings");
settle();
assert.equal(host.divElt.style.display,"none");
back();
detach(); assert.equal(app._contextTable.SystemTab.readyFunction,stockReady);
assert.equal(readyCalls,1); assert.equal(list.rendered,3); assert.equal(list.properties.selectCallback,baseSelect);

let appName="system", context="HomeScreen", tick, success;
ctx.setInterval = fn => { tick = fn; return 42; };
ctx.clearInterval = () => { tick = null; };
fw.getCurrentApp=()=>appName; fw.getCurrCtxtId=()=>context;
assert.equal(typeof settings.fromHome(fw,store,r=>{ success=r; }),"function");
assert.deepEqual(calls.at(-1), ["system","SelectSettings"]);
tick(); assert.equal(success,undefined);
appName="syssettings"; context="ClockTab"; tick(); assert.equal(success,true); assert.equal(tick,null);
back();
appName="system"; context="HomeScreen"; settings.fromHome(fw,store,r=>{success=r;});
appName="communication"; context="Phone"; tick(); assert.equal(success,false); assert.equal(tick,null);

appName="audiosettings"; context="SoundTab";
settings.open(fw,store); pick(1); pick(0); idle(); reply(null);
assert.match(pages.at(-1).ctrl.title.text1,/could not be confirmed/);
assert.equal(pages.at(-1).ctrl.dataList.items[0].text1,"Return to Mazda Settings");
back(); assert.equal(host.divElt.style.display,"");
settings.open(fw,store); pick(1); pick(0); idle();
fw.common._vuiHelpDialog = {};
reply(null);
delete fw.common._vuiHelpDialog;
assert.equal(host.divElt.style.display,"");
assert.equal(host.handleControllerEvent,input); assert.equal(fw.sendEventToMmui,send);

settings.open(fw,store); back(); // dismiss the earlier interrupted failure
settings.open(fw,store); pick(1); pick(0); idle();
const originalRead = store.read; store.read=()=>{ throw Error("readback offline"); };
assert.doesNotThrow(()=>reply(null));
assert.match(pages.at(-1).ctrl.title.text1,/could not be confirmed/);
store.read=originalRead; back();

// The actual settings and dialog modules share one OEM input and transition owner.
let modal, removals = 0;
fw.instantiateControl = (app, parent, type, props) => {
    assert.equal(type, "Dialog3Ctrl");
    assert.equal(parent, ctx.document.body);
    modal = {props, divElt: {classList: {add() {}}, style: {}}, handleControllerEvent() {}, setText1(){}, setText2(){}};
    return modal;
};
ctx.document.addEventListener = () => {};
ctx.document.removeEventListener = () => {};
fw.destroyControl = control => { assert.equal(control, modal); modal = null; };
fw.common.handleControllerEvent = input;
settings.open(fw, store);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.text1),
    ["Touchscreen", "Startup disclaimer", "Apply changes", "Uninstall", "About"]);
assert.equal(pages.at(-1).ctrl.dataList.items[2].disabled, true);
pick("uninstall"); assert.equal(modal, undefined);
pick("about"); assert.equal(modal.props.text1, "Installed version unavailable.");
back(); back();
store.version = "0.2.1";
store.uninstall = leave => { removals++; leave(); return true; };
settings.open(fw, store);
pick("about"); assert.equal(modal.props.title, "About"); assert.equal(modal.props.text1, "Open Connect 0.2.1");
pick("uninstall"); assert.equal(modal.props.title, "About"); // background list cannot steal the modal
back(); assert.equal(modal, null);
pick("uninstall"); assert.equal(modal.props.buttonConfig.button1.label, "Cancel");
assert.equal(modal.props.initialFocus, 0);
const stale = modal;
back(); stale.props.defaultSelectCallback(stale, "uninstall"); assert.equal(removals, 0);
pick("uninstall"); assert.equal(fw.common.getCommonTransitionData(), "stock transition");
assert.equal(removals, 0); assert.equal(host.divElt.style.display, "");

settings.open(fw, store); pick(0); pick(0); back(); pick("uninstall");
assert.equal(modal.props.buttonConfig.button2.appData, "uninstall");
modal.props.defaultSelectCallback(modal, "cancel");
values = {touch: 0, warning: 1}; reply(values);
pick("uninstall");
const confirmed = modal;
confirmed.props.defaultSelectCallback(confirmed, "uninstall");
confirmed.props.defaultSelectCallback(confirmed, "uninstall");
assert.equal(removals, 1); assert.equal(modal, null); assert.equal(host.divElt.style.display, "");
assert.equal(fw.common.handleControllerEvent, input);
assert.equal(fw.common.getCommonTransitionData, transition);

appName = "syssettings"; context = "SystemTab";
const detachWithModal = settings.attach(fw, app, store);
list.properties.selectCallback(list, "open-connect-settings");
settle();
pick("uninstall");
const detached = modal;
detachWithModal();
assert.equal(modal, null);
detached.props.defaultSelectCallback(detached, "uninstall");
assert.equal(removals, 1);
assert.equal(host.divElt.style.display, "");

// Developer controls use Mazda's actual On/Off callback values. Import shares
// the preference session, so leaving the page cannot race uninstall or writes.
values = {touch: 0, warning: 1, developer: true, uart: 0, ssh: 0, uartCurrent: 0, sshCurrent: 0,
    key: "-", fingerprint: "-", restart: false};
let importReply;
store.importKey = callback => { importReply = callback; };
settings.open(fw, store);
assert.equal(pages.at(-1).ctrl.dataList.items[2].text1, "Developer options");
pick(2);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, row => row.text1), ["UART", "SSH", "Import public key"]);
assert.equal(pages.at(-1).ctrl.title.titleStyle, "style02");
assert.equal(pages.at(-1).ctrl.title.text2, undefined);
assert.equal(pages.at(-1).ctrl.dataList.items[0].itemStyle, "styleOnOff");
assert.equal(pages.at(-1).ctrl.dataList.items[1].disabled, true);
pick(2);
assert.equal(modal.props.title, "Import public key?");
modal.props.defaultSelectCallback(modal, "cancel");
assert.equal(importReply, undefined);
pick(2); modal.props.defaultSelectCallback(modal, "import");
assert.equal(modal.props.text1, "Importing public key");
values = {...values, key: "c".repeat(64), fingerprint: Array(16).fill("ab").join(":"), restart: true};
importReply(values);
assert.equal(modal.props.title, "Public key imported");
modal.props.defaultSelectCallback(modal, "done");
assert.equal(modal, null);
assert.equal(pages.at(-1).ctrl.dataList.items[1].disabled, false);
const developerCtrl = pages.at(-1).ctrl;
developerCtrl.selectCallback(developerCtrl, "ssh", {additionalData: 1});
assert.equal(modal.props.title, "Enable SSH?");
assert.match(modal.props.text1, /Changes apply after restarting/);
modal.props.defaultSelectCallback(modal, "cancel");
assert.equal(pages.at(-1).ctrl.dataList.items[1].value, 2);
let sshCtrl = pages.at(-1).ctrl;
sshCtrl.selectCallback(sshCtrl, "ssh", {additionalData: 1});
modal.props.defaultSelectCallback(modal, "enable");
assert.deepEqual(writes.at(-1), ["ssh", 0, 1]);
values = {...values, ssh: 1}; reply(values);
values = {...values, restart: false};
const afterSshCtrl = pages.at(-1).ctrl;
afterSshCtrl.selectCallback(afterSshCtrl, "uart", {additionalData: 1});
assert.equal(modal.props.title, "Enable UART?");
modal.props.defaultSelectCallback(modal, "cancel");
assert.equal(pages.at(-1).ctrl.dataList.items[0].value, 2);
let uartCtrl = pages.at(-1).ctrl;
uartCtrl.selectCallback(uartCtrl, "uart", {additionalData: 1});
modal.props.defaultSelectCallback(modal, "enable");
const savingUartPage = pages.at(-1);
assert.equal(savingUartPage.ctrl.dataList.items[2].disabled, false);
assert.deepEqual(writes.at(-1), ["uart", 0, 1]);
values = {...values, uart: 1, restart: true}; reply(values);
assert.equal(pages.at(-1), savingUartPage);
assert.equal(savingUartPage.ctrl.dataList.items[2].disabled, false);
// Toggling off and back on while first write is in flight coalesces cleanly.
const beforeCoalesced = writes.length;
const cancelCtrl = pages.at(-1).ctrl;
cancelCtrl.selectCallback(cancelCtrl, "uart", {additionalData: 2});
cancelCtrl.selectCallback(cancelCtrl, "uart", {additionalData: 1});
modal.props.defaultSelectCallback(modal, "enable");
assert.equal(writes.length, beforeCoalesced + 1);
values = {...values, uart: 0}; reply(values);
assert.equal(writes.length, beforeCoalesced + 2);
values = {...values, uart: 1}; reply(values);
assert.equal(pages.at(-1).ctrl.dataList.items[2].disabled, false);
// Keep every fingerprint octet visible in Mazda's fixed-width dialog.
pick(2); modal.props.defaultSelectCallback(modal, "import");
importReply(values);
assert.equal(modal.props.title, "Public key imported");
const fingerprintLines = modal.props.text1.split("\n");
assert.equal(fingerprintLines.length, 4);
assert.equal(fingerprintLines.slice(1, 3).join(":"), values.fingerprint);
assert.equal(fingerprintLines[1].length, 23);
assert.equal(fingerprintLines[2].length, 23);
modal.props.defaultSelectCallback(modal, "done");
back(); back();

// Legacy scalar Pandora remains available in Audio sources.
const choose = key => {
    const ctrl = pages.at(-1).ctrl;
    const row = ctrl.dataList.items.find(row => row.appData === key);
    assert.ok(row, `missing ${key}`);
    return pick(ctrl.dataList.items.indexOf(row));
};
const toggle = (key, enabled) => {
    const ctrl = pages.at(-1).ctrl;
    ctrl.selectCallback(ctrl, key, {additionalData: enabled ? 1 : 2});
};
const confirm = action => modal.props.defaultSelectCallback(modal, action);
const keys = () => Array.from(pages.at(-1).ctrl.dataList.items, row => row.appData);
values = {...values, pandora: 1};
settings.open(fw, store); choose("sources");
assert.equal(pages.at(-1).ctrl.title.text1, "Audio sources");
assert.deepEqual(keys(), ["pandora"]);
const beforeService = writes.length;
toggle("pandora", false);
assert.match(modal.props.text1, /after restarting Mazda Connect/);
assert.doesNotMatch(modal.props.text1, /Sources/);
confirm("cancel"); idle();
assert.equal(writes.length, beforeService);
assert.equal(pages.at(-1).ctrl.dataList.items[0].value, 1);
toggle("pandora", false); confirm("apply"); back(); back(); idle();
assert.deepEqual(writes.at(-1), ["pandora", 1, 0]);
values = {...values, pandora: 0, restart: true}; reply(values);

// Legacy Base is now a root checkbox and retains the scalar logging explanation.
values = {...values, base: 0};
settings.open(fw, store);
assert.equal(pages.at(-1).ctrl.dataList.items[2].text1, "Startup optimizations");
assert.equal(pages.at(-1).ctrl.dataList.items[2].hasCaret, false);
toggle("base", true);
assert.match(modal.props.title, /Enable Startup optimizations/);
assert.match(modal.props.text1, /native diagnostic logging/);
confirm("cancel"); idle();
assert.equal(writes.length, beforeService + 1);
toggle("base", true); confirm("apply"); idle();
assert.deepEqual(writes.at(-1), ["base", 0, 1]);
values = {...values, base: 1}; reply(values);
assert.equal(pages.at(-1).ctrl.focussedItem, 2);
toggle("base", false);
assert.match(modal.props.text1, /Restores original native logging/);
confirm("apply"); idle();
values = {...values, base: 0}; reply(values); back();

// Real catalog defaults, labels and wire IDs; no preference schema changes.
const catalog = fs.readFileSync(require("node:path").join(process.argv[3], "../services.tsv"), "utf8")
    .split("\n").filter(line => line && !line.startsWith("#")).map(line => {
        const [id, label, saved, , enable, disable] = line.split("|");
        return {id, label, saved: Number(saved), current: Number(saved), enable, disable};
    });
store.version = fs.readFileSync(require("node:path").join(process.argv[3], "../VERSION"), "utf8").trim();
assert.match(store.version, /^0\.3\.0-dev\.[0-9]+$/);
values = {...values, wireless: 0, wirelessCurrent: 0, wirelessFactory: false,
    carplayAutoshow: 0, carplayAutoshowCurrent: 0, services: catalog};
settings.open(fw, store);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, row => row.text1), [
    "Touchscreen", "Startup disclaimer", "Startup optimizations",
    "Apple CarPlay", "Android Auto", "Audio sources", "Developer options", "Apply changes", "Uninstall", "About"
]);
assert.deepEqual(keys(), [0, 1, "base", "carplay", "androidAuto", "sources", "developer", "restart", "uninstall", "about"]);
assert.equal(pages.at(-1).ctrl.toggleMinChangeInterval, 0);
choose("carplay");
assert.equal(pages.at(-1).ctrl.title.text1, "Apple CarPlay");
assert.deepEqual(keys(), ["wireless", 2]);
assert.equal(pages.at(-1).ctrl.dataList.items[1].label1, "Factory");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items.filter(r => r.itemStyle === "styleOnOff"), r => r.value), [2]);
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 3);
choose("androidAuto");
assert.equal(pages.at(-1).ctrl.title.text1, "Android Auto");
assert.deepEqual(keys(), ["android-auto"]);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.value), [1]);
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 4);
choose("sources"); assert.deepEqual(keys(), ["pandora", "siriusxm"]);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.value), [1, 1]);
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 5);
choose("developer");
assert.equal(pages.at(-1).ctrl.dataList.items[2].hasCaret, true);
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 6);

// Each toggle has a cancel-first native dialog, saves the same backend key and
// returns focus to the selected row. Catalog current/restart state stays visible.
for (const id of ["android-auto", "pandora", "siriusxm"]) {
    const group = id === "android-auto" ? "androidAuto" : "sources";
    choose(group);
    const initial = values.services.find(row => row.id === id).saved;
    const index = keys().indexOf(id), before = writes.length;
    toggle(id, !initial);
    assert.equal(modal.props.initialFocus, 0);
    assert.equal(modal.props.buttonConfig.button1.label, "Cancel");
    assert.match(modal.props.text1, /CarPlay and CDs are unchanged/);
    assert.match(modal.props.text1, /after restart/);
    assert.ok(modal.props.text1.length <= 150);
    confirm("cancel"); idle();
    assert.equal(writes.length, before);
    assert.equal(pages.at(-1).ctrl.dataList.items[index].value, initial ? 1 : 2);
    toggle(id, !initial); confirm("apply"); idle();
    assert.deepEqual(writes.at(-1), [id, initial, 1-initial]);
    values = {...values, services: values.services.map(row => row.id === id ? {...row, saved: 1-initial} : row)};
    reply(id === "android-auto" ? null : values); idle(); // lost acknowledgement reconciles, never resends
    assert.equal(writes.length, before+1);
    assert.equal(pages.at(-1).ctrl.focussedItem, index);
    back(); choose(group);
    assert.match(pages.at(-1).ctrl.dataList.items[index].text1, /restart needed/);
    assert.equal(pages.at(-1).ctrl.dataList.items[index].value, initial ? 2 : 1);
    toggle(id, !!initial); confirm("apply"); idle();
    values = {...values, services: values.services.map(row => row.id === id ? {...row, saved: initial} : row)};
    reply(values); back();
}
back();
// Earlier installed catalogs retain their own explanations and do not promise
// the later Sources filtering merely because a newer Settings UI is loaded.
const currentCatalogValues = values;
values = {...values, services: [{id: "pandora", label: "Pandora", saved: 1, current: 1,
    enable: "Pandora will load after Mazda Connect restarts.",
    disable: "Pandora will stop loading after Mazda Connect restarts."}]};
settings.open(fw, store); choose("sources"); toggle("pandora", false);
assert.equal(modal.props.text1, values.services[0].disable);
assert.doesNotMatch(modal.props.text1, /Sources/);
confirm("cancel"); back(); back();
values = currentCatalogValues;
settings.open(fw, store);

// Wireless lives inside Apple CarPlay. Cancel, factory-enabled refusal and vanished
// status still preserve preference/session ownership and the native Back path.
choose("carplay");
const beforeWireless = writes.length;
toggle("wireless", true);
assert.match(modal.props.text1, /restarting Mazda Connect/);
assert.match(modal.props.text1, /Bluetooth/);
confirm("cancel"); idle(); assert.equal(writes.length, beforeWireless);
assert.equal(pages.at(-1).ctrl.focussedItem, 0);
toggle("wireless", true); confirm("apply"); idle();
assert.deepEqual(writes.at(-1), ["wireless", 0, 1]);
values = {...values, wireless: 1}; reply(values);
assert.equal(pages.at(-1).ctrl.dataList.items[0].value, 1);
toggle("wireless", false);
assert.match(modal.props.text1, /original CarPlay behavior/);
confirm("apply"); idle(); values = {...values, wireless: 0}; reply(values);
back(); back();
values = {...values, wirelessFactory: true};
settings.open(fw, store); choose("carplay");
assert.match(pages.at(-1).ctrl.dataList.items[0].text1, /factory enabled/);
assert.equal(pages.at(-1).ctrl.dataList.items[0].value, 1);
assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, true);
const beforeFactory = writes.length;
toggle("wireless", false); toggle("wireless", true); idle();
assert.equal(writes.length, beforeFactory); assert.equal(modal, null);
back(); back(); values = {...values, wirelessFactory: false};

for (const action of ["select", "back"]) {
    settings.open(fw, store); choose("androidAuto");
    const available = values, before = writes.length;
    values = null;
    assert.doesNotThrow(() => action === "select" ? toggle("android-auto", false) : back());
    assert.match(pages.at(-1).ctrl.title.text1, /could not be confirmed/);
    back(); values = available; assert.equal(writes.length, before);
}
assert.equal(settings.open(fw, {read: () => ({...values, services: [...values.services, values.services[0]]})}), false);
values = {...values, services: values.services.map(row => row.id === "pandora" ? {...row, current: null} : row)};
settings.open(fw, store); choose("sources");
assert.match(pages.at(-1).ctrl.dataList.items[0].text1, /startup unknown/);
back(); back();

// Current Base keeps the Navigation warning with Wireless enabled. Longest
// enable body fits the fixed native dialog without the previous verbose copy.
for (const version of [store.version]) for (const wireless of [0, 1]) {
    store.version = version;
    values = {...values, base: 0, wireless};
    settings.open(fw, store); toggle("base", true);
    assert.match(modal.props.text1, /background logging and unused services/);
    assert.equal(/Mazda Navigation about 20 s/.test(modal.props.text1), wireless === 1);
    assert.ok(modal.props.text1.length <= 125);
    confirm("cancel"); back();
}
store.version = "0.3.0-dev.20";

// A fresh-status response must not reopen Settings after detach or navigation.
let freshReply;
store.refresh = done => { freshReply = done; };
const cachedRead=store.read;
store.read=()=>null;
let deferredDetach = settings.attach(fw, app, store);
let beforeDeferred = pages.length;
list.properties.selectCallback(list, "open-connect-settings");
assert.equal(pages.length, beforeDeferred);
deferredDetach(); freshReply(true); assert.equal(pages.length, beforeDeferred);
deferredDetach = settings.attach(fw, app, store);
list.properties.selectCallback(list, "open-connect-settings");
const selectedTemplate = fw._currTmpltInstance;
fw._currTmpltInstance = {divElt: host.divElt, list2Ctrl: {}};
freshReply(true); assert.equal(pages.length, beforeDeferred);
fw._currTmpltInstance = selectedTemplate;
deferredDetach(); delete store.refresh;
store.read=cachedRead;

// Ownership begins before the debounce timer and survives Back until ack.
let allow=true, pendingStates=[];
store.pending = value => { pendingStates.push(value); return !value || allow; };
settings.open(fw,store); pick(0);
const beforePending=writes.length;
allow=false; pick(1-values.touch);
assert.equal(queued,null);
assert.equal(pages.at(-1).ctrl.dataList.items[values.touch].checked,true);
allow=true; pick(1-values.touch);
assert.equal(pendingStates.at(-1),true);
back(); back(); idle();
assert.equal(writes.length,beforePending+1);
assert.equal(pendingStates.at(-1),true);
values={...values,touch:1-values.touch}; reply(values);
assert.equal(pendingStates.at(-1),false);

// Autoshow retains radio confirmation, wire ID and two-level Back focus.
settings.open(fw,store); choose("carplay"); choose(2);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.text1),["Factory behavior","Automatically show"]);
const beforeAutoshow=writes.length;
pick(1); assert.match(modal.props.text1,/restart/i); assert.equal(writes.length,beforeAutoshow);
confirm("cancel");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.checked),[true,false]);
pick(1); confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["carplay-autoshow",0,1]);
values={...values,carplayAutoshow:1}; reply(values); back();
assert.equal(pages.at(-1).ctrl.title.text1, "Apple CarPlay");
assert.equal(pages.at(-1).ctrl.focussedItem, 1);
assert.equal(pages.at(-1).ctrl.dataList.items[1].label1, "Auto");
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 3); back();
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:true,pending:false,version:store.version,wirelessCurrent:0}),true);
assert.equal(settings.open(fw,{read:()=>({...values,carplayAutoshowCurrent:2})}),false);

// CarPlay Enhanced & High-resolution live under Apple CarPlay; Android Auto Wireless,
// Prefer wireless, Touchscreen & HUD navigation live under Android Auto (disabled when Android Auto service is off).
values={...values,aaTouch:0,aaTouchCurrent:0,aaWireless:0,aaWirelessCurrent:0,hudNav:0,hudNavCurrent:0,carplayEnhanced:0,carplayEnhancedCurrent:0,carplayHd:0,carplayHdCurrent:0,preferWireless:0,preferWirelessCurrent:0,restart:false};
settings.open(fw,store); choose("androidAuto");
let aaCtrl=pages.at(-1).ctrl;
assert.deepEqual(Array.from(aaCtrl.dataList.items,r=>r.appData),["android-auto","aaWireless","preferWireless","aaTouch","hudNav"]);
assert.equal(aaCtrl.dataList.items[1].disabled, undefined);
assert.equal(aaCtrl.dataList.items[2].disabled, undefined);
assert.equal(aaCtrl.dataList.items[3].disabled, undefined);
assert.equal(aaCtrl.dataList.items[4].disabled, undefined);
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:1});
assert.equal(modal.props.title,"Enable Wireless Android Auto?");
assert.ok(modal.props.text1.length<=125);
confirm("cancel"); assert.equal(pages.at(-1).ctrl.dataList.items[1].value,2);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:1});
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["aa-wireless",0,1]);
values={...values,aaWireless:1,restart:true}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"preferWireless",{additionalData:1});
assert.equal(modal.props.title,"Enable Prefer wireless over USB?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",0,1]);
values={...values,preferWireless:1,restart:true}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"preferWireless",{additionalData:2});
assert.equal(modal.props.title,"Disable Prefer wireless over USB?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",1,0]);
values={...values,preferWireless:0,restart:true}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:2});
assert.equal(modal.props.title,"Disable Wireless Android Auto?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["aa-wireless",1,0]);
values={...values,aaWireless:0,restart:false}; reply(values);
aaCtrl=pages.at(-1).ctrl;
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaWirelessCurrent:2}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,preferWirelessCurrent:2}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,hudNavCurrent:2}),false);
aaCtrl.selectCallback(aaCtrl,"aaTouch",{additionalData:1});
assert.equal(modal.props.title,"Enable Android Auto touchscreen?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["aa-touch",0,1]);
values={...values,aaTouch:1,restart:true}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"aaTouch",{additionalData:2});
assert.equal(modal.props.title,"Disable Android Auto touchscreen?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["aa-touch",1,0]);
values={...values,aaTouch:0,restart:false}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"hudNav",{additionalData:1});
assert.equal(modal.props.title,"Enable HUD navigation?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["hud-nav",0,1]);
values={...values,hudNav:1,restart:true}; reply(values);
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"hudNav",{additionalData:2});
assert.equal(modal.props.title,"Disable HUD navigation?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["hud-nav",1,0]);
values={...values,hudNav:0,restart:false}; reply(values);

// Dependent AA toggles grey out immediately on in-page Android Auto disable,
// refuse clicks while disabled, and re-enable immediately on in-page enable (#327).
assert.equal(pages.at(-1).ctrl.dataList.items[3].text1,"Touchscreen");
assert.equal(pages.at(-1).ctrl.dataList.items[4].text1,"HUD navigation");
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"android-auto",{additionalData:2});
assert.equal(modal.props.title,"Disable Android Auto?");
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["android-auto",1,0]);
aaCtrl=pages.at(-1).ctrl;
assert.equal(aaCtrl.dataList.items[1].disabled,true);
assert.equal(aaCtrl.dataList.items[2].disabled,true);
assert.equal(aaCtrl.dataList.items[3].disabled,true);
assert.equal(aaCtrl.dataList.items[4].disabled,true);
const beforeDisabledAa=writes.length;
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:1});
aaCtrl.selectCallback(aaCtrl,"preferWireless",{additionalData:1});
aaCtrl.selectCallback(aaCtrl,"aaTouch",{additionalData:1});
aaCtrl.selectCallback(aaCtrl,"hudNav",{additionalData:1});
idle();
assert.equal(writes.length,beforeDisabledAa);
assert.equal(modal,null);
const prevServices = values.services;
values={...values,services:prevServices.map(row=>row.id==="android-auto"?{...row,saved:0}:row),restart:true};
reply(values);
aaCtrl=pages.at(-1).ctrl;
assert.equal(aaCtrl.dataList.items[1].disabled,true);
assert.equal(aaCtrl.dataList.items[2].disabled,true);
assert.equal(aaCtrl.dataList.items[3].disabled,true);
assert.equal(aaCtrl.dataList.items[4].disabled,true);
aaCtrl.selectCallback(aaCtrl,"android-auto",{additionalData:1});
assert.equal(modal.props.title,"Enable Android Auto?");
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["android-auto",0,1]);
aaCtrl=pages.at(-1).ctrl;
assert.equal(aaCtrl.dataList.items[1].disabled,undefined);
assert.equal(aaCtrl.dataList.items[2].disabled,undefined);
assert.equal(aaCtrl.dataList.items[3].disabled,undefined);
assert.equal(aaCtrl.dataList.items[4].disabled,undefined);
values={...values,services:prevServices,restart:false};
reply(values);
back();

choose("carplay");
let cpCtrl=pages.at(-1).ctrl;
assert.deepEqual(Array.from(cpCtrl.dataList.items,r=>r.appData),["wireless","preferWireless",2,"carplayEnhanced","carplayHd","hudNav"]);
cpCtrl.selectCallback(cpCtrl,"hudNav",{additionalData:1});
assert.equal(modal.props.title,"Enable HUD navigation?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["hud-nav",0,1]);
values={...values,hudNav:1,restart:true}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"hudNav",{additionalData:2});
assert.equal(modal.props.title,"Disable HUD navigation?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["hud-nav",1,0]);
values={...values,hudNav:0,restart:false}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"preferWireless",{additionalData:1});
assert.equal(modal.props.title,"Enable Prefer wireless over USB?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",0,1]);
values={...values,preferWireless:1,restart:true}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"preferWireless",{additionalData:2});
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",1,0]);
values={...values,preferWireless:0,restart:false}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"carplayEnhanced",{additionalData:1});
assert.equal(modal.props.title,"Enable Enhanced CarPlay?");
confirm("cancel"); assert.equal(pages.at(-1).ctrl.dataList.items[3].value,2);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"carplayEnhanced",{additionalData:1});
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["carplay-enhanced",0,1]);
values={...values,carplayEnhanced:1,restart:true}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"carplayHd",{additionalData:1});
assert.equal(modal.props.title,"Enable High-resolution CarPlay?");
assert.match(modal.props.text1,/1024x608/);
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["carplay-hd",0,1]);
values={...values,carplayHd:1,restart:true}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"carplayEnhanced",{additionalData:2});
assert.equal(modal.props.title,"Disable Enhanced CarPlay?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["carplay-enhanced",1,0]);
values={...values,carplayEnhanced:0,restart:true}; reply(values);
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,"carplayHd",{additionalData:2});
assert.equal(modal.props.title,"Disable High-resolution CarPlay?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["carplay-hd",1,0]);
values={...values,carplayHd:0,restart:false}; reply(values);
back(); back();
assert.equal(settings.open(fw,{read:()=>({...values,aaTouchCurrent:2})}),false);
assert.equal(settings.open(fw,{read:()=>({...values,carplayEnhancedCurrent:2})}),false);
assert.equal(settings.open(fw,{read:()=>({...values,carplayHdCurrent:2})}),false);

// Issue #216: Source order lives in Audio sources, writes wire key source-order,
// drives restart state, preserves two-level Back focus, and validates bit pairs.
values={...values,sourceOrder:0,sourceOrderCurrent:0,restart:false,carplayAutoshow:0,carplayAutoshowCurrent:0};
settings.open(fw,store); choose("sources");
assert.equal(pages.at(-1).ctrl.title.text1, "Audio sources");
assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Source order");
assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Factory");
choose(3);
assert.equal(pages.at(-1).ctrl.title.text1, "Source order");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.text1),["Factory order","Phone & media first"]);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.checked),[true,false]);
pick(1); idle();
assert.deepEqual(writes.at(-1),["source-order",0,1]);
values={...values,sourceOrder:1,restart:true}; reply(values); back();
assert.equal(pages.at(-1).ctrl.title.text1, "Audio sources");
assert.equal(pages.at(-1).ctrl.focussedItem, 0);
assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Phone first");
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 5); back();
assert.equal(settings.open(fw,{read:()=>({...values,sourceOrderCurrent:2})}),false);

// Issue #213: Commander Dial submenu exposes independent menuLoop & holdScroll toggles,
// writes wire keys menu-loop & hold-scroll, drives restart state, and preserves Back focus.
values={...values,sourceOrder:0,sourceOrderCurrent:0,menuLoop:0,menuLoopCurrent:0,holdScroll:0,holdScrollCurrent:0,restart:false};
settings.open(fw,store); choose("dial");
assert.equal(pages.at(-1).ctrl.title.text1, "Commander Dial");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.text1),["Wrap-around menus & lists","Faster hold-scroll"]);
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items,r=>r.value),[2,2]);
let dialCtrl=pages.at(-1).ctrl;
dialCtrl.selectCallback(dialCtrl,"menuLoop",{additionalData:1});
assert.equal(modal.props.title,"Enable Wrap-around menus & lists?");
confirm("cancel"); assert.equal(pages.at(-1).ctrl.dataList.items[0].value,2);
dialCtrl=pages.at(-1).ctrl;
dialCtrl.selectCallback(dialCtrl,"menuLoop",{additionalData:1});
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["menu-loop",0,1]);
values={...values,menuLoop:1,restart:true}; reply(values);
dialCtrl=pages.at(-1).ctrl;
dialCtrl.selectCallback(dialCtrl,"holdScroll",{additionalData:1});
assert.equal(modal.props.title,"Enable Faster hold-scroll?");
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["hold-scroll",0,1]);
values={...values,holdScroll:1,restart:true}; reply(values);
back(); assert.equal(pages.at(-1).ctrl.focussedItem, 6); back();
assert.equal(settings.open(fw,{read:()=>({...values,menuLoopCurrent:2})}),false);
assert.equal(settings.open(fw,{read:()=>({...values,holdScrollCurrent:2})}),false);

// Null prefs.values() while inside Developer options or CarPlay autoshow renders unknown state safely without throwing.
let allowRead = true;
const flakyStore = {...store, read: () => (allowRead ? values : null)};
settings.open(fw, flakyStore); choose("developer");
allowRead = false;
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "uart", {additionalData: 1});
assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Return to Mazda Settings");
allowRead = true; back();
settings.open(fw, flakyStore); choose("carplay"); choose(2);
allowRead = false;
pick(1);
assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Return to Mazda Settings");
allowRead = true; back();

// Issue #130: Backup & restore submenu is gated on store.exportPrefs/importPrefs,
// prompts cancel-first, runs queued tasks, shows result dialogs, and returns Back focus.
let exportReply = null, importPrefsReply = null;
const backupStore = {...store, exportPrefs: cb => { exportReply = cb; }, importPrefs: cb => { importPrefsReply = cb; }};
settings.open(fw, backupStore);
choose("backup");
assert.equal(pages.at(-1).ctrl.title.text1, "Backup & restore");
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.appData), ["exportPrefs", "importPrefs"]);
pick(0);
assert.equal(modal.props.title, "Export preferences?");
assert.equal(modal.props.initialFocus, 0);
confirm("cancel"); assert.equal(exportReply, null);
pick(0); confirm("export"); idle();
assert.ok(exportReply);
exportReply(values);
assert.equal(modal.props.title, "Preferences exported");
confirm("done");
pick(1);
assert.equal(modal.props.title, "Import preferences?");
confirm("import"); idle();
assert.ok(importPrefsReply);
importPrefsReply(null, true);
assert.equal(modal.props.title, "Import failed");
confirm("done");
pick(1); confirm("import"); idle();
values = {...values, touch: 2, restart: true};
importPrefsReply(values);
assert.equal(modal.props.title, "Preferences imported");
assert.match(modal.props.text1, /after restarting Mazda Connect/);
confirm("done");
// No-op import (restart === false) confirms preferences already match without asking for restart.
pick(1); confirm("import"); idle();
values = {...values, restart: false};
importPrefsReply(values);
assert.equal(modal.props.title, "Preferences imported");
assert.equal(modal.props.text1, "Preferences already match.");
confirm("done");
back();
assert.equal(pages.at(-1).ctrl.dataList.items[pages.at(-1).ctrl.focussedItem].appData, "backup");
back();
idle();

// Issue #322: Settings -> Devices -> Android Auto submenu when Wireless AA is active.
{
  let devCb = null, connCalls = [], discCalls = [], stockSelects = [], devUpdates = 0, mmuiSent = [];
  const devItems = [
    {appData: "SelectBluetooth", itemStyle: "style01", text1Id: "Bluetooth"},
    {appData: "SelectAppleCarPlay", itemStyle: "style01", text1Id: "CarPlayApple"},
    {appData: "SetAndroidAuto", itemStyle: "styleOnOff", text1Id: "AndroidAuto", value: 1, disabled: false},
    {appData: "SelectNetworkManagement", itemStyle: "style01", text1Id: "NetworkManagement"}
  ];
  const devListCtrl = {
    dataList: {itemCountKnown: true, itemCount: 4, items: devItems},
    properties: {
      selectCallback(s, v) { stockSelects.push(v); }
    },
    setDataList(d) { this.dataList = d; },
    updateItems() { devUpdates += 1; }
  };
  const devHost = {
    divElt: element(parent),
    list2Ctrl: devListCtrl,
    handleControllerEvent() {}
  };
  const sysTab = {readyFunction() {}};
  const devTab = {readyFunction() {}};
  const devApp = {
    _currentContext: {ctxtId: "DevicesTab"},
    _currentContextTemplate: devHost,
    _IndexOfAndroidAuto: 2,
    _disableSpeedRestricted: false,
    _cachedAndroidAutoDisable: false,
    _cachedAndroidAutoChecked: 1,
    _cachedAndroidAutoCheckedDisable: false,
    _contextTable: {SystemTab: sysTab, DevicesTab: devTab},
    _SetDevicesTabStatus() {
      devItems[2].appData = "SetAndroidAuto";
      devItems[2].itemStyle = "styleOnOff";
      devItems[2].disabled = false;
    }
  };
  const origCtxt = fw.getCurrCtxtId;
  const origTmplt = fw._currTmpltInstance;
  const origSendMmui = fw.sendEventToMmui;
  fw._ocAaWireless = 1;
  fw.getCurrCtxtId = () => "DevicesTab";
  fw._currTmpltInstance = devHost;
  fw.sendEventToMmui = (a, e, p) => { mmuiSent.push([a, e, p]); };
  let devAborts = 0;
  const aaStore = {
    ...store,
    aaDevices(cb) { devCb = cb; return () => { devAborts += 1; }; },
    aaConnect(id, cb) { connCalls.push([id, cb]); },
    aaDisconnect(id, cb) { discCalls.push([id, cb]); }
  };
  const detachDev = settings.attach(fw, devApp, aaStore);
  assert.equal(devItems[2].appData, "oc_aa_devices");
  assert.equal(devItems[2].itemStyle, "style01");
  assert.equal(devItems[2].disabled, false);
  assert.ok(devUpdates >= 1);

  // Stock Bluetooth click still reaches original callback.
  devListCtrl.properties.selectCallback(devListCtrl, "SelectBluetooth");
  assert.deepEqual(stockSelects, ["SelectBluetooth"]);

  // 1) Fast aaDevices reply BEFORE slide animation finishes must settle moving cleanly (B6).
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Loading devices...");
  assert.ok(devCb);
  // Reply immediately before settle() — must not leak animation or call endTransitionTo on cleaned template.
  devCb(null);
  settle();
  assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Unable to load devices");
  assert.equal(pages.at(-1).ctrl.dataList.items[1].appData, "retry");
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "retry");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].text1, "Loading devices...");

  // 2) Successful load filters out wcp:true iPhones and renders Pixel 7a, Pixel 8 + stock Enable toggle.
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: true,
    hfpDeviceId: 0,
    devices: [
      {id: 1, name: "iPhone", mac: "58:E2:8F:45:90:A9", wcp: true, connected: false},
      {id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: false},
      {id: 4, name: "Pixel 8", mac: "74:74:46:B0:ED:52", wcp: false, connected: false}
    ]
  });
  let aaDevCtrl = pages.at(-1).ctrl;
  assert.deepEqual(Array.from(aaDevCtrl.dataList.items, r => r.appData), ["dev:3", "dev:4", "stockToggle"]);
  assert.equal(aaDevCtrl.dataList.items[0].text1, "Pixel 7a");

  // 3) Connect failure re-renders rows enabled and displays Unable to connect.
  aaDevCtrl.selectCallback(aaDevCtrl, "dev:3");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  assert.match(modal.props.text1, /Disconnects Apple CarPlay and connects Pixel 7a/);
  assert.ok(modal.props.text1.length <= 125);
  confirm("apply");
  assert.equal(connCalls.length, 1);
  assert.equal(connCalls[0][0], 3);
  assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Connecting...");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, true);
  connCalls[0][1](null);
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, false);
  assert.equal(modal.props.title, "Unable to connect");
  confirm("done");

  // 4) Connect success disables connecting row so duplicate taps are blocked; cancelling a
  //    second-device dialog or opening a modal while refreshTimer fires defers refresh instead
  //    of stranding pendingId or clobbering the open modal (R2-I2, Minor #4).
  aaDevCtrl = pages.at(-1).ctrl;
  aaDevCtrl.selectCallback(aaDevCtrl, "dev:3");
  confirm("apply");
  connCalls[1][1]({ok: true, id: 3, switched: true});
  assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Connecting...");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, true);
  // Open confirmation dialog on second device while refreshTimer is armed, fire timer -> modal
  // stays intact and refreshTimer reschedules; then cancel modal and fire timer -> load() runs!
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:4");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  const devCbBeforeModal = devCb;
  devCb = null;
  idle();
  assert.equal(devCb, null, "refreshTimer must not call load() behind an open modal");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  confirm("cancel");
  idle();
  assert.ok(devCb, "refreshTimer must fire after cancelled modal instead of stranding Connecting...");
  // R3-I1: User taps dev:4 while armRefresh's load() XHR is in flight; load() resolves behind
  // the open modal, then user cancels -> cancelled modal must flush deferred render!
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:4");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  devCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [
      {id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true},
      {id: 4, name: "Pixel 8", mac: "74:74:46:B0:ED:52", wcp: false, connected: false}
    ]
  });
  confirm("cancel");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].label1, "Connected");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, false);
  devCb = devCbBeforeModal;

  // R3-B1: Reply arriving mid-slide-out (after Global.GoBack, before settle()) must NOT
  // instantiate an orphaned List2Tmplt over DevicesTab or call cleanUp() twice.
  back();
  assert.equal(devHost.divElt.style.display, "");
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  settle();
  const staleSlideCb = devCb;
  const slidePage = pages.at(-1);
  const pagesBeforeSlide = pages.length;
  const abortsBeforeBack = devAborts;
  fw.sendEventToMmui("common", "Global.GoBack");
  assert.equal(devAborts, abortsBeforeBack + 1, "Global.GoBack must abort in-flight aaDevices immediately");
  staleSlideCb({ok: true, aaActive: true, carplayActive: false, hfpDeviceId: 3, devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]});
  settle();
  assert.equal(pages.length, pagesBeforeSlide, "Mid-slide-out reply must not instantiate an orphaned page");
  assert.equal(slidePage.cleanUps, 1, "Closing page must cleanUp exactly once");
  assert.equal(slidePage.divElt.parentNode, null, "Closed page must be detached from DOM");
  assert.equal(devHost.divElt.style.display, "");
  assert.equal(fw.common._openConnectPage, undefined);

  // 5) aaDisconnect error re-renders rows enabled BEFORE msgOk even when msgOk declines (I3, Minor #4).
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  settle();
  devCb({ok: true, aaActive: true, carplayActive: false, hfpDeviceId: 3, devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]});
  aaDevCtrl = pages.at(-1).ctrl;
  assert.equal(aaDevCtrl.dataList.items[0].label1, "Connected");
  aaDevCtrl.selectCallback(aaDevCtrl, "dev:3");
  assert.equal(modal.props.title, "Disconnect Android Auto?");
  confirm("apply");
  assert.equal(discCalls.length, 1);
  // Force msgOk to decline via active VUI help dialog -> rows must still be re-enabled!
  fw.common._vuiHelpDialog = {};
  discCalls[0][1](null);
  delete fw.common._vuiHelpDialog;
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, false);

  // Also verify stockToggle during Connecting... does not strand refreshTimer (R2-I2).
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  back();
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  settle();
  devCb({ok: true, aaActive: false, carplayActive: false, hfpDeviceId: 0, devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]});
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:3");
  confirm("apply");
  connCalls[2][1]({ok: true, id: 3, switched: false});
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "stockToggle", {additionalData: 2});
  assert.equal(mmuiSent.length, 1);
  assert.equal(mmuiSent[0][0], "syssettings");
  assert.equal(mmuiSent[0][1], "SetAndroidAuto");
  assert.equal(mmuiSent[0][2].payload.enable, "Off");
  assert.equal(pages.at(-1).ctrl.dataList.items[1].disabled, true);
  devApp._cachedAndroidAutoCheckedDisable = false;
  devApp._SetDevicesTabStatus();
  assert.equal(pages.at(-1).ctrl.dataList.items[1].disabled, false);
  assert.equal(pages.at(-1).ctrl.focussedItem, 1);
  devCb = null;
  idle();
  assert.ok(devCb, "stockToggle during Connecting... must not strand refreshTimer");

  // 7) Detach while OFF DevicesTab (e.g. SystemTab) without mock _SetDevicesTabStatus rewriting fields
  //    MUST still restore the exact snapshotted DevicesTab Android Auto row fields (B7).
  devApp._SetDevicesTabStatus = function () {};
  fw.getCurrCtxtId = () => "SystemTab";
  detachDev();
  assert.equal(devItems[2].appData, "SetAndroidAuto");
  assert.equal(devItems[2].itemStyle, "styleOnOff");
  assert.equal(devItems[2].disabled, false);
  assert.equal(Object.prototype.hasOwnProperty.call(devItems[2], "hasCaret"), false);
  delete fw._ocAaWireless;
  fw.getCurrCtxtId = origCtxt;
  fw._currTmpltInstance = origTmplt;
  fw.sendEventToMmui = origSendMmui;
}
console.log("Reorganized native menus preserve defaults, confirmations, wire keys, restart state and Back focus");
