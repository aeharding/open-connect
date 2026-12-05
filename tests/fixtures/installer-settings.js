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
        assert.equal(type, "List2Tmplt"); assert.ok(app === "syssettings" || app === "system"); assert.equal(container, offscreen);
        const ctrl = props.List2Ctrl;
        ctrl.properties = ctrl;
        ctrl.setDataListCount = 0;
        ctrl.titleUpdates = [];
        ctrl.showFocusCalls = [];
        ctrl._hasFocus = false;
        ctrl._getFocussedIndex = () => ctrl.focussedItem;
        ctrl._showFocus = idx => { ctrl.showFocusCalls.push(idx); ctrl.focussedItem = idx; };
        ctrl.setTitle = t => { ctrl.titleUpdates.push(t); ctrl.title = t; };
        ctrl.setDataList = d => { ctrl.setDataListCount += 1; ctrl.dataList = d; };
        ctrl.updateItems = (first,last) => {
            assert.ok(first>=0&&last>=first&&last<ctrl.dataList.items.length);
        };
        pages.push({ctrl, list2Ctrl: ctrl, divElt: element(offscreen), events: [], cleanUps: 0,
            cleanUp() { this.cleaned = true; this.cleanUps += 1; }, handleControllerEvent(e) {
                this.events.push(e);
                if (e === "acceptFocusInit" && ctrl.dataList && ctrl.dataList.items.some(r => !r.disabled)) {
                    ctrl._hasFocus = true;
                }
                return "consumed";
            }});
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
assert.equal(pages.at(-1).ctrl.dataList.items[1].labelWidth, "normal");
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
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, row => row.text1), ["UART", "SSH", "Import public key", "Export diagnostic log"]);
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
assert.equal(pages.at(-1).ctrl.dataList.items[2].hasCaret, false);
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
// Prefer wireless, Touchscreen, Display density & HUD navigation live under Android Auto (disabled when Android Auto service is off).
values={...values,aaDensity:0,aaDensityCurrent:0,aaTouch:0,aaTouchCurrent:0,aaWireless:0,aaWirelessCurrent:0,hudNav:0,hudNavCurrent:0,carplayEnhanced:0,carplayEnhancedCurrent:0,carplayHd:0,carplayHdCurrent:0,preferWireless:0,preferWirelessCurrent:0,restart:false};
settings.open(fw,store); choose("androidAuto");
let aaCtrl=pages.at(-1).ctrl;
assert.deepEqual(Array.from(aaCtrl.dataList.items,r=>r.appData),["android-auto","aaWireless",4,"aaTouch",5,"hudNav"]);
assert.equal(aaCtrl.dataList.items[2].text1,"USB phone projection");
assert.equal(aaCtrl.dataList.items[2].label1,"Wired");
assert.equal(aaCtrl.dataList.items[2].labelWidth,"wide");
assert.equal(aaCtrl.dataList.items[4].text1,"Display density");
assert.equal(aaCtrl.dataList.items[4].label1,"Factory");
assert.equal(aaCtrl.dataList.items[4].labelWidth,"normal");
assert.equal(aaCtrl.dataList.items[4].itemStyle,"style06");
assert.equal(aaCtrl.dataList.items[4].hasCaret,true);
assert.equal(aaCtrl.dataList.items[1].disabled, undefined);
assert.equal(aaCtrl.dataList.items[2].disabled, undefined);
assert.equal(aaCtrl.dataList.items[3].disabled, undefined);
assert.equal(aaCtrl.dataList.items[4].disabled, undefined);
assert.equal(aaCtrl.dataList.items[5].disabled, undefined);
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
aaCtrl.selectCallback(aaCtrl,4);
let pwCtrl=pages.at(-1).ctrl;
assert.equal(pwCtrl.title.text1,"USB phone projection");
assert.deepEqual(Array.from(pwCtrl.dataList.items,r=>r.text1),["Wired priority","Prefer wireless","Wireless only"]);
pwCtrl.selectCallback(pwCtrl,1); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",0,1]);
values={...values,preferWireless:1,restart:true}; reply(values);
pwCtrl=pages.at(-1).ctrl;
pwCtrl.selectCallback(pwCtrl,2); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",1,2]);
values={...values,preferWireless:2,restart:true}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Android Auto");
assert.equal(pages.at(-1).ctrl.focussedItem,2);
assert.equal(pages.at(-1).ctrl.dataList.items[2].label1,"Wireless only");
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,4);
pwCtrl=pages.at(-1).ctrl;
pwCtrl.selectCallback(pwCtrl,0); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",2,0]);
values={...values,preferWireless:0,restart:true}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Android Auto");
assert.equal(pages.at(-1).ctrl.focussedItem,2);
assert.equal(pages.at(-1).ctrl.dataList.items[2].label1,"Wired");
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:2});
assert.equal(modal.props.title,"Disable Wireless Android Auto?");
assert.ok(modal.props.text1.length<=125);
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["aa-wireless",1,0]);
values={...values,aaWireless:0,restart:false}; reply(values);
aaCtrl=pages.at(-1).ctrl;
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaWirelessCurrent:2}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,preferWirelessCurrent:2}),true);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,preferWirelessCurrent:3}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,preferWireless:3}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaDensity:2,aaDensityCurrent:2}),true);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaDensity:3}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaDensityCurrent:3}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaDensity:120}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,aaDensityCurrent:120}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,services:[{id:"aa-density",label:"Bad",saved:1,current:1,enable:"E",disable:"D"}]}),false);
assert.equal(settings.validStatus({...values,ok:true,revision:"-",installed:true,retained:false,conflict:false,restart:false,pending:false,version:store.version,hudNavCurrent:2}),false);
aaCtrl.selectCallback(aaCtrl,5);
let adCtrl=pages.at(-1).ctrl;
assert.equal(adCtrl.title.text1,"Display density");
assert.deepEqual(Array.from(adCtrl.dataList.items,r=>r.text1),["Factory (141 DPI)","Compact (120 DPI)","Extra compact (110 DPI)"]);
assert.deepEqual(Array.from(adCtrl.dataList.items,r=>r.checked),[true,false,false]);
adCtrl.selectCallback(adCtrl,1); idle();
assert.deepEqual(writes.at(-1),["aa-density",0,1]);
values={...values,aaDensity:1,restart:true}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Android Auto");
assert.equal(pages.at(-1).ctrl.focussedItem,4);
assert.equal(pages.at(-1).ctrl.dataList.items[4].label1,"120 DPI");
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,5);
adCtrl=pages.at(-1).ctrl;
adCtrl.selectCallback(adCtrl,2); idle();
assert.deepEqual(writes.at(-1),["aa-density",1,2]);
values={...values,aaDensity:2,restart:true}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Android Auto");
assert.equal(pages.at(-1).ctrl.focussedItem,4);
assert.equal(pages.at(-1).ctrl.dataList.items[4].label1,"110 DPI");
aaCtrl=pages.at(-1).ctrl;
aaCtrl.selectCallback(aaCtrl,5);
adCtrl=pages.at(-1).ctrl;
adCtrl.selectCallback(adCtrl,0); idle();
assert.deepEqual(writes.at(-1),["aa-density",2,0]);
values={...values,aaDensity:0,restart:false}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Android Auto");
assert.equal(pages.at(-1).ctrl.focussedItem,4);
assert.equal(pages.at(-1).ctrl.dataList.items[4].label1,"Factory");
aaCtrl=pages.at(-1).ctrl;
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
assert.equal(pages.at(-1).ctrl.dataList.items[4].text1,"Display density");
assert.equal(pages.at(-1).ctrl.dataList.items[5].text1,"HUD navigation");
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
assert.equal(aaCtrl.dataList.items[5].disabled,true);
const beforeDisabledAa=writes.length;
const pagesBeforeDisabledAa=pages.length;
aaCtrl.selectCallback(aaCtrl,"aaWireless",{additionalData:1});
aaCtrl.selectCallback(aaCtrl,4);
aaCtrl.selectCallback(aaCtrl,"aaTouch",{additionalData:1});
aaCtrl.selectCallback(aaCtrl,5);
aaCtrl.selectCallback(aaCtrl,"hudNav",{additionalData:1});
idle();
assert.equal(writes.length,beforeDisabledAa);
assert.equal(pages.length,pagesBeforeDisabledAa);
assert.equal(modal,null);
const prevServices = values.services;
values={...values,services:prevServices.map(row=>row.id==="android-auto"?{...row,saved:0}:row),restart:true};
reply(values);
aaCtrl=pages.at(-1).ctrl;
assert.equal(aaCtrl.dataList.items[1].disabled,true);
assert.equal(aaCtrl.dataList.items[2].disabled,true);
assert.equal(aaCtrl.dataList.items[3].disabled,true);
assert.equal(aaCtrl.dataList.items[4].disabled,true);
assert.equal(aaCtrl.dataList.items[5].disabled,true);
aaCtrl.selectCallback(aaCtrl,"android-auto",{additionalData:1});
assert.equal(modal.props.title,"Enable Android Auto?");
confirm("apply"); idle();
assert.deepEqual(writes.at(-1),["android-auto",0,1]);
aaCtrl=pages.at(-1).ctrl;
assert.equal(aaCtrl.dataList.items[1].disabled,undefined);
assert.equal(aaCtrl.dataList.items[2].disabled,undefined);
assert.equal(aaCtrl.dataList.items[3].disabled,undefined);
assert.equal(aaCtrl.dataList.items[4].disabled,undefined);
assert.equal(aaCtrl.dataList.items[5].disabled,undefined);
values={...values,services:prevServices,restart:false};
reply(values);
back();

// Apply changes restart tracking for aaDensity (110 DPI current -> 120 DPI enables restart; back to 110 DPI clears it).
back();
const storeAad2 = {...store, restart: () => true};
values={...values,aaDensity:2,aaDensityCurrent:2,restart:false};
settings.open(fw,storeAad2);
assert.equal(pages.at(-1).ctrl.dataList.items.find(r=>r.appData==="restart").disabled,true);
choose("androidAuto");
assert.equal(pages.at(-1).ctrl.dataList.items[4].label1,"110 DPI");
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,5);
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,1); idle();
values={...values,aaDensity:1,aaDensityCurrent:2,restart:true}; reply(values);
back(); back();
assert.equal(pages.at(-1).ctrl.dataList.items.find(r=>r.appData==="restart").disabled,false);
choose("androidAuto");
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,5);
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,2); idle();
values={...values,aaDensity:2,aaDensityCurrent:2,restart:false}; reply(values);
back(); back();
assert.equal(pages.at(-1).ctrl.dataList.items.find(r=>r.appData==="restart").disabled,true);
back();
values={...values,aaDensity:0,aaDensityCurrent:0,restart:false};
settings.open(fw,store);

choose("carplay");
let cpCtrl=pages.at(-1).ctrl;
assert.deepEqual(Array.from(cpCtrl.dataList.items,r=>r.appData),["wireless",4,2,"carplayEnhanced","carplayHd","hudNav"]);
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
assert.equal(cpCtrl.dataList.items[1].label1,"Wired");
assert.equal(cpCtrl.dataList.items[1].labelWidth,"wide");
assert.equal(cpCtrl.dataList.items[2].labelWidth,"normal");
cpCtrl.selectCallback(cpCtrl,4);
pwCtrl=pages.at(-1).ctrl;
assert.equal(pwCtrl.title.text1,"USB phone projection");
pwCtrl.selectCallback(pwCtrl,1); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",0,1]);
values={...values,preferWireless:1,restart:true}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Apple CarPlay");
assert.equal(pages.at(-1).ctrl.focussedItem,1);
assert.equal(pages.at(-1).ctrl.dataList.items[1].label1,"Wireless");
cpCtrl=pages.at(-1).ctrl;
cpCtrl.selectCallback(cpCtrl,4);
pwCtrl=pages.at(-1).ctrl;
pwCtrl.selectCallback(pwCtrl,2); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",1,2]);
values={...values,preferWireless:2,restart:true}; reply(values);
pwCtrl=pages.at(-1).ctrl;
pwCtrl.selectCallback(pwCtrl,0); idle();
assert.deepEqual(writes.at(-1),["prefer-wireless",2,0]);
values={...values,preferWireless:0,restart:false}; reply(values);
back();
assert.equal(pages.at(-1).ctrl.title.text1,"Apple CarPlay");
assert.equal(pages.at(-1).ctrl.focussedItem,1);
assert.equal(pages.at(-1).ctrl.dataList.items[1].label1,"Wired");
// Returning to current mode=2 clears needsRestart, while differing from current=2 enables Apply changes.
back(); back();
const storePw2 = {...store, restart: () => true};
values={...values,preferWireless:2,preferWirelessCurrent:2,restart:false};
settings.open(fw,storePw2);
let rootCtrl=pages.at(-1).ctrl;
assert.equal(rootCtrl.dataList.items.find(r=>r.appData==="restart").disabled,true);
choose("carplay");
cpCtrl=pages.at(-1).ctrl;
assert.equal(cpCtrl.dataList.items[1].label1,"Wireless only");
cpCtrl.selectCallback(cpCtrl,4);
pwCtrl=pages.at(-1).ctrl;
pwCtrl.selectCallback(pwCtrl,1); idle();
values={...values,preferWireless:1,preferWirelessCurrent:2,restart:true}; reply(values);
back(); back();
assert.equal(pages.at(-1).ctrl.dataList.items.find(r=>r.appData==="restart").disabled,false);
choose("carplay");
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,4);
pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl,2); idle();
values={...values,preferWireless:2,preferWirelessCurrent:2,restart:false}; reply(values);
back(); back();
assert.equal(pages.at(-1).ctrl.dataList.items.find(r=>r.appData==="restart").disabled,true);
back();
values={...values,preferWireless:0,preferWirelessCurrent:0,restart:false};
settings.open(fw,store); choose("carplay");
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
assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.hasCaret), [false, false]);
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

// CarPlay-parity Android Auto menu in both Settings -> Devices and Applications.
{
  let devCb = null, connCalls = [], discCalls = [], stockSelects = [], devUpdates = 0, mmuiSent = [];
  let sbCalls = [];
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
  const devTab = {sbNameId: "Settings", readyFunction() {}};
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
  const origApp = fw.getCurrentApp;
  const origCtxt = fw.getCurrCtxtId;
  const origTmplt = fw._currTmpltInstance;
  const origSendMmui = fw.sendEventToMmui;
  const origGetApp = fw.getAppInstance;
  fw._ocAaWireless = 1;
  fw.getCurrentApp = () => "syssettings";
  fw.getCurrCtxtId = () => "DevicesTab";
  fw._currTmpltInstance = devHost;
  fw.sendEventToMmui = (a, e, p) => { mmuiSent.push([a, e, p]); };
  fw.getAppInstance = (id) => (id === "syssettings" ? devApp : null);
  fw.common.setSbName = (n) => { sbCalls.push(["name", n]); };
  fw.common.setSbNameId = (u, id) => { sbCalls.push(["id", u, id]); };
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

  // 1) Opening Devices -> Android Auto sets status bar "Android Auto", uses CarPlay noTitle +
  //    normal 35px font (no smallItemText), and updates in place without destroying/recreating List2Tmplt
  //    or aborting an in-flight entry slide.
  const pagesBeforeAaOpen = pages.length;
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  assert.equal(pages.length, pagesBeforeAaOpen + 1);
  const firstAaPage = pages.at(-1);
  assert.deepEqual(sbCalls.at(-1), ["name", "Android Auto"]);
  assert.equal(firstAaPage.ctrl.titleConfiguration, "noTitle");
  assert.equal(firstAaPage.ctrl.smallItemText, undefined);
  assert.equal(firstAaPage.ctrl.dataList.items[0].text1, "Show Android Auto");
  assert.equal(firstAaPage.ctrl.dataList.items[0].disabled, true);
  assert.equal(firstAaPage.ctrl.dataList.items[1].text1, "Loading devices...");
  assert.ok(devCb);
  devCb(null);
  assert.equal(pages.length, pagesBeforeAaOpen + 1, "Same-view load reply must update List2Ctrl in place without DOM recreate");
  assert.equal(animations.size, 1, "Same-view load reply must NOT abort in-flight 400 ms entry slide");
  settle();
  assert.equal(pages.at(-1), firstAaPage);
  assert.equal(pages.at(-1).ctrl.dataList.items[1].text1, "Unable to load devices");
  assert.equal(pages.at(-1).ctrl.dataList.items[2].appData, "retry");
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "retry");
  assert.equal(pages.length, pagesBeforeAaOpen + 1, "Retry must update in place");
  assert.equal(pages.at(-1).ctrl.dataList.items[1].text1, "Loading devices...");

  // 2) Successful load filters out wcp:true iPhones, sorts connected first, uses style02 +
  //    Android_Auto_Active.png + hasCaret:true, and appends Add New Device (CarPlay parity).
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
  assert.equal(pages.length, pagesBeforeAaOpen + 1, "Device list arrival must update existing List2Ctrl in place");
  let aaCtrl = pages.at(-1).ctrl;
  assert.deepEqual(Array.from(aaCtrl.dataList.items, r => r.appData), ["show", "dev:3", "dev:4", "addDevice"]);
  assert.equal(aaCtrl.dataList.items[0].disabled, true);
  assert.equal(aaCtrl.dataList.items[1].text1, "Pixel 7a");
  assert.equal(aaCtrl.dataList.items[1].itemStyle, "style02");
  assert.equal(aaCtrl.dataList.items[1].hasCaret, true);
  assert.equal(aaCtrl.dataList.items[1].image1, "");

  // 3) Tapping a phone slides into the CarPlay-parity Device subpage (title=phone name,
  //    Connect + Enable Android Auto). With carplayActive, Connect asks confirmation (initialFocus=1),
  //    shows translucent style14 connecting scrim (fullScreen:false, StatusBar visible, goBack-cancelable),
  //    and handles failure cleanly.
  aaCtrl.selectCallback(aaCtrl, "dev:3");
  settle();
  aaCtrl = pages.at(-1).ctrl;
  assert.equal(aaCtrl.titleConfiguration, "listTitle");
  assert.equal(aaCtrl.title.text1, "Pixel 7a");
  assert.equal(aaCtrl.title.titleStyle, "style02");
  assert.deepEqual(Array.from(aaCtrl.dataList.items, r => r.appData), ["connect", "stockToggle"]);
  assert.equal(aaCtrl.dataList.items[0].disabled, false);

  aaCtrl.selectCallback(aaCtrl, "connect");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  assert.equal(modal.props.initialFocus, 1, "Switch confirm dialog must focus Connect button (factory parity)");
  assert.match(modal.props.text1, /Disconnects Apple CarPlay and connects Pixel 7a/);
  confirm("apply");
  assert.equal(connCalls.length, 1);
  assert.equal(connCalls[0][0], 3);
  assert.equal(modal.props.contentStyle, "style14");
  assert.equal(modal.props.fullScreen, false);
  assert.equal(modal.props.text1, "Connecting Pixel 7a");
  assert.notEqual(modal.divElt.style.top, "0px");
  // Back cancels connecting cleanly and restores interactive subpage.
  fw.sendEventToMmui("common", "Global.GoBack");
  assert.equal(modal, null, "Global.GoBack must dismiss translucent connecting scrim");
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, false);

  // Connect backend error shows Unable to connect and refreshes state on dismiss.
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "connect");
  confirm("apply");
  assert.equal(connCalls.length, 2);
  devCb = null;
  connCalls[1][1](null);
  assert.equal(modal.props.title, "Unable to connect");
  confirm("done");
  assert.ok(devCb, "Dismissing connect error must reload fresh device/CarPlay state");
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: true,
    hfpDeviceId: 0,
    devices: [
      {id: 4, name: "Pixel 8", mac: "74:74:46:B0:ED:52", wcp: false, connected: false},
      {id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}
    ]
  });

  // 4) Connect keeps translucent Connecting scrim open until real AA activation is confirmed,
  //    then closes scrim and slides back to DeviceList with Android_Auto_Active.png already active!
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "connect");
  confirm("apply");
  assert.equal(connCalls.length, 3);
  connCalls[2][1]({ok: true, id: 3, switched: true});
  assert.ok(modal && modal.props.contentStyle === "style14", "Connecting scrim must remain open until AA activates");
  devCb = null;
  idle();
  assert.ok(devCb, "Activation poll must query aaDevices while connecting");
  devCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [
      {id: 4, name: "Pixel 8", mac: "74:74:46:B0:ED:52", wcp: false, connected: false},
      {id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}
    ]
  });
  settle();
  assert.equal(modal, null, "Connecting scrim must close once AA activation is confirmed");
  assert.equal(pages.at(-1).ctrl.titleConfiguration, "noTitle");
  aaCtrl = pages.at(-1).ctrl;
  // Connected phone sorts first with stock Android_Auto_Active.png; Show Android Auto enabled.
  assert.deepEqual(Array.from(aaCtrl.dataList.items, r => r.appData), ["show", "dev:3", "dev:4", "addDevice"]);
  assert.equal(aaCtrl.dataList.items[0].disabled, false);
  assert.equal(aaCtrl.dataList.items[1].image1, "apps/system/images/Android_Auto_Active.png");
  assert.equal(aaCtrl.dataList.items[2].image1, "");

  // 5) Connected phone subpage disables Connect, shows Disconnect, and handles stockToggle +
  //    Back returning to DeviceList with focus on dev:3.
  aaCtrl.selectCallback(aaCtrl, "dev:3");
  settle();
  aaCtrl = pages.at(-1).ctrl;
  assert.deepEqual(Array.from(aaCtrl.dataList.items, r => r.appData), ["connect", "disconnect", "stockToggle"]);
  assert.equal(aaCtrl.dataList.items[0].disabled, true);
  assert.equal(aaCtrl.dataList.items[1].disabled, false);

  // Stock wired Enable Android Auto toggle still sends SetAndroidAuto and syncs cleanly.
  aaCtrl.selectCallback(aaCtrl, "stockToggle", {additionalData: 2});
  assert.equal(mmuiSent.length, 1);
  assert.equal(mmuiSent[0][0], "syssettings");
  assert.equal(mmuiSent[0][1], "SetAndroidAuto");
  assert.equal(mmuiSent[0][2].payload.enable, "Off");
  assert.equal(pages.at(-1).ctrl.dataList.items[2].disabled, true);
  devApp._cachedAndroidAutoCheckedDisable = false;
  devApp._SetDevicesTabStatus();
  assert.equal(pages.at(-1).ctrl.dataList.items[2].disabled, false);

  // Disconnect failure shows Unable to disconnect cleanly (even if modal declined by VUI help).
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "disconnect");
  assert.equal(discCalls.length, 1);
  fw.common._vuiHelpDialog = {};
  discCalls[0][1](null);
  delete fw.common._vuiHelpDialog;
  assert.equal(pages.at(-1).ctrl.dataList.items[1].disabled, false);

  // Back from Device subpage returns to DeviceList with focus on dev:3; Back again closes to DevicesTab.
  back();
  assert.equal(pages.at(-1).ctrl.titleConfiguration, "noTitle");
  assert.equal(pages.at(-1).ctrl.dataList.items[pages.at(-1).ctrl.focussedItem].appData, "dev:3");

  // Show Android Auto closes overlay and sends SelectAndroidAuto to system.
  mmuiSent = [];
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "show");
  assert.equal(fw.common._openConnectPage, undefined);
  assert.equal(devHost.divElt.style.display, "");
  assert.deepEqual(mmuiSent, [["system", "SelectAndroidAuto", undefined]]);

  // Re-entering Devices -> Android Auto renders cached device list on frame 0 (zero "Loading devices..." flash!).
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.appData), ["show", "dev:3", "dev:4", "addDevice"]);
  settle();
  devCb({ok: true, aaActive: false, carplayActive: false, hfpDeviceId: 0, devices: []});
  mmuiSent = [];
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "addDevice");
  assert.equal(fw.common._openConnectPage, undefined);
  assert.deepEqual(mmuiSent, [["syssettings", "SelectBluetooth", undefined]]);

  // R3-B1: Reply arriving mid-slide-out after Global.GoBack must NOT leak an orphaned page,
  // and closing restores status bar to Settings.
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
  assert.deepEqual(sbCalls.at(-1), ["id", "syssettings", "Settings"]);

  // 6) Applications -> Android Auto uses the exact same CarPlay-parity menu and stays enabled
  //    across StatusMenu Unavailable updates, while preserving dialog.js safety when closed.
  let appSelects = [], appUpdates = 0;
  const appAaItem = {
    appData: {appName: "androidauto", isVisible: true, audioSourceId: "AndroidAuto", mmuiEvent: "SelectAndroidAuto"},
    text1Id: "AndroidAuto",
    disabled: true,
    itemStyle: "style01",
    hasCaret: false
  };
  const appCpItem = {
    appData: {appName: "carplay", isVisible: true, audioSourceId: "CarPlay", mmuiEvent: "SelectCarPlay"},
    text1Id: "CarPlay",
    disabled: false,
    itemStyle: "style01",
    hasCaret: false
  };
  const appsListCtrl = {
    dataList: {itemCountKnown: true, itemCount: 2, items: [appCpItem, appAaItem]},
    properties: {
      selectCallback(s, v) { appSelects.push(v); }
    },
    setDataList(d) { this.dataList = d; },
    updateItems() { appUpdates += 1; }
  };
  const appsHost = {
    divElt: element(parent),
    list2Ctrl: appsListCtrl,
    handleControllerEvent() {}
  };
  const appsCtxt = {sbNameId: "Applications", readyFunction() {}};
  const sysAppMock = {
    _currentContext: {ctxtId: "Applications"},
    _currentContextTemplate: appsHost,
    _masterApplicationDataList: {items: [appCpItem, appAaItem]},
    _contextTable: {Applications: appsCtxt},
    _enableAppListItem(name, disabled, list) {
      for (const it of list.items) {
        if (it.appData.appName === name) it.disabled = disabled;
      }
    },
    _StatusMenuMsgHandler(msg) {
      const sm = msg.params.payload.statusMenu;
      this._enableAppListItem(sm.appName, sm.appStatus !== "Available", this._masterApplicationDataList);
    },
    _messageTable: {}
  };
  sysAppMock._messageTable.StatusMenu = sysAppMock._StatusMenuMsgHandler.bind(sysAppMock);
  const origCpWifiHandler = () => {};
  const origCpWiredHandler = () => {};
  sysAppMock._messageTable.StatusMenuCarPlayWifi = origCpWifiHandler;
  sysAppMock._messageTable.StatusMenuVisibleCarPlay = origCpWiredHandler;
  fw.getCurrentApp = () => "system";
  fw.getCurrCtxtId = () => "Applications";
  fw._currTmpltInstance = appsHost;

  // Dialogs are rejected on system/Applications when no Open Connect page is open.
  assert.equal(ctx.OpenConnectInstaller.message(fw, "Test", "Blocked", {button1: {label: "OK", appData: "ok"}}, () => {}), false);

  const detachSys = settings.attachSystem(fw, sysAppMock, aaStore);
  assert.equal(appAaItem.disabled, false, "Applications -> Android Auto must be enabled when Wireless AA is on");
  assert.ok(appUpdates >= 1);

  // Stock StatusMenu Unavailable must NOT re-disable Applications -> Android Auto.
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Unavailable"}}}});
  assert.equal(appAaItem.disabled, false);

  // Selecting Apple CarPlay still passes through to stock Applications handler.
  appsListCtrl.properties.selectCallback(appsListCtrl, appCpItem.appData);
  assert.equal(appSelects.length, 1);
  assert.equal(appSelects[0].appName, "carplay");

  // Selecting Android Auto opens the exact same CarPlay-parity screen and allows progress/error dialogs.
  appsListCtrl.properties.selectCallback(appsListCtrl, appAaItem.appData);
  settle();
  assert.deepEqual(sbCalls.at(-1), ["name", "Android Auto"]);
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: false,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.appData), ["show", "dev:3", "addDevice"]);
  // Open Pixel 7a subpage from Applications: must NOT show syssettings stockToggle (H3)
  // even though syssettings is loaded with _cachedAndroidAutoDisable === false.
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:3");
  settle();
  assert.deepEqual(Array.from(pages.at(-1).ctrl.dataList.items, r => r.appData), ["connect"]);

  // H2: Voice/foreign/non-idle blocks input while open and blocks entry from Applications.
  fw._frameworkState = 0;
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "connect");
  assert.equal(connCalls.length, 3, "Non-idle framework must block select()");
  fw._frameworkState = fw._FWK_STATE_IDLE;

  // M6: Declined showWait (e.g. VUI help dialog) must NOT set busy or call aaConnect.
  fw.common._vuiHelpDialog = {};
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "connect");
  assert.equal(connCalls.length, 3, "Declined showWait must not dispatch aaConnect");
  delete fw.common._vuiHelpDialog;

  // Normal Connect (no CarPlay active -> direct translucent style14 Connecting scrim, no confirm modal).
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "connect");
  assert.equal(connCalls.length, 4);
  assert.equal(modal.props.contentStyle, "style14");
  assert.equal(modal.props.fullScreen, false);
  assert.equal(modal.props.text1, "Connecting Pixel 7a");
  connCalls[3][1]({ok: true, id: 3, switched: false});
  // StatusMenu Available while waiting immediately triggers activation check (zero 1.5 s delay)!
  devCb = null;
  let statusLoads = 0;
  const origAaDevices = aaStore.aaDevices;
  aaStore.aaDevices = cb => { statusLoads += 1; return origAaDevices(cb); };
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
  aaStore.aaDevices = origAaDevices;
  assert.equal(statusLoads, 1, "StatusMenu(androidauto: Available) must trigger immediate activation check");
  assert.ok(devCb, "StatusMenu(androidauto) must query aaDevices");
  devCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]
  });
  settle();
  assert.equal(modal, null);
  assert.equal(pages.at(-1).ctrl.dataList.items[0].disabled, false);
  // Add New Device from Applications opens Settings -> Devices tab cleanly.
  mmuiSent = [];
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "addDevice");
  assert.equal(mmuiSent.length, 1);
  assert.equal(mmuiSent[0][0], "common");
  assert.equal(mmuiSent[0][1], "Global.IntentSettingsTab");
  assert.equal(mmuiSent[0][2].payload.settingsTab, "Devices");

  // Applications -> Android Auto jumps straight to stock AndroidAutoUI in 1 tap when AA is already Available!
  appSelects = [];
  appsListCtrl.properties.selectCallback(appsListCtrl, appAaItem.appData);
  assert.equal(appSelects.length, 1, "Active AA must launch directly from Applications in 1 tap");
  assert.equal(appSelects[0].appName, "androidauto");
  assert.equal(fw.common._openConnectPage, undefined);

  // Additional PR #417 adversarial coverage:
  // A) sameView aaRowsEqual no-op suppression, Device subpage setTitle, startDisconnect success +
  //    focus move to row 0 + transient follow-up load(true) error NOT kicking user off subpage.
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Unavailable"}}}});
  devCb = null;
  fw.getCurrentApp = () => "syssettings";
  fw.getCurrCtxtId = () => "DevicesTab";
  fw._currTmpltInstance = devHost;
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  settle();
  const cachedPage = pages.at(-1);
  // Frame 0 cached state reflects StatusMenu(Unavailable) -> Show Android Auto disabled.
  assert.equal(cachedPage.ctrl.dataList.items[0].disabled, true);
  assert.ok(devCb);
  const activePayload = {
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [{id: 3, name: "Pixel 7a", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]
  };
  devCb(activePayload);
  const setCallsAfterLoad = cachedPage.ctrl.setDataListCount;
  // Identical refresh triggers ZERO setDataList redraws (aaRowsEqual no-op).
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
  devCb(activePayload);
  assert.equal(cachedPage.ctrl.setDataListCount, setCallsAfterLoad, "Identical sameView refresh must not call setDataList");

  // Open Device subpage: rename updates via setTitle, and startDisconnect success removes Disconnect,
  // moves visual focus to row 0 (Connect), and survives a transient follow-up load(true) failure.
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:3");
  settle();
  const devSubPage = pages.at(-1);
  assert.deepEqual(Array.from(devSubPage.ctrl.dataList.items, r => r.appData), ["connect", "disconnect", "stockToggle"]);
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
  devCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]
  });
  assert.equal(devSubPage.ctrl.titleUpdates.at(-1).text1, "Pixel 7a Pro", "Device rename must call List2Ctrl.setTitle");

  const discCountBefore = discCalls.length;
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "disconnect");
  assert.equal(discCalls.length, discCountBefore + 1);
  assert.equal(modal.props.contentStyle, "style14");
  devCb = null;
  discCalls.at(-1)[1]({ok: true, id: 3});
  assert.equal(modal, null);
  assert.deepEqual(Array.from(devSubPage.ctrl.dataList.items, r => r.appData), ["connect", "stockToggle"]);
  assert.equal(devSubPage.ctrl.focussedItem, 0, "Focus must move to Connect after Disconnect row disappears");
  assert.equal(devSubPage.ctrl.showFocusCalls.at(-1), 0, "_showFocus must run on real List2Ctrl");
  // Transient follow-up load(true) failure must keep user on Device subpage (NOT boot to Retry).
  assert.ok(devCb);
  devCb(null);
  assert.equal(pages.at(-1), devSubPage, "Transient post-disconnect load failure must not kick user off Device subpage");
  assert.deepEqual(Array.from(devSubPage.ctrl.dataList.items, r => r.appData), ["connect", "stockToggle"]);

  // B) pollActivation: otherConnected suppresses false activeNow, multi-poll retries, and timeout shows Unable to connect.
  const connBeforePoll = connCalls.length;
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  assert.equal(connCalls.length, connBeforePoll + 1);
  // StatusMenu(Available) arriving while aaConnect is still in flight triggers immediate poll on aaConnect reply!
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
  devCb = null;
  connCalls.at(-1)[1]({ok: true, id: 3, switched: false});
  assert.ok(devCb, "StatusMenu(Available) during aaConnect must trigger immediate activation poll without 1.5 s wait");
  // Poll 1: another phone is still connected -> must NOT treat as activeNow.
  devCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 9,
    devices: [
      {id: 9, name: "Other", mac: "AA:BB:CC:DD:EE:FF", wcp: false, connected: true},
      {id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}
    ]
  });
  assert.ok(modal, "Other device connected must keep Connecting scrim open");
  // Cancel via Global.GoBack during pollActivation cleans up timer and restores input mode.
  fw.sendEventToMmui("common", "Global.GoBack");
  assert.equal(modal, null, "Global.GoBack must dismiss Connecting scrim during pollActivation");
  assert.equal(devSubPage.events.at(-1), "controllerActive", "Cancelling Connecting scrim must resync multicontroller mode");

  // C) StatusMenuCarPlayWifi & StatusMenuVisibleCarPlay update aaCachedState.carplayActive,
  //    and any aaConnect failure sets stateFresh=false + needReload=true so dismissing error reloads.
  const connBeforeFail = connCalls.length;
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  assert.equal(connCalls.length, connBeforeFail + 1);
  // Real Mazda CarPlay Wi-Fi status message arrives while busy -> marks stateFresh=false & needReload.
  sysAppMock._messageTable.StatusMenuCarPlayWifi({params: {payload: {appName: "carplay", appStatus: "Available"}}});
  connCalls.at(-1)[1](null);
  assert.equal(modal.props.title, "Unable to connect");
  devCb = null;
  confirm("done");
  assert.ok(devCb, "aaConnect failure / deferred StatusMenuCarPlayWifi must trigger load() on error dismiss");
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: true,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  // Confirm dialog re-checks findDev on apply: if device became connected while confirm was open, skip aaConnect.
  const connBeforeStaleApply = connCalls.length;
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  assert.equal(modal.props.initialFocus, 1);
  // Simulate device becoming connected before user taps Connect on confirm modal:
  devSubPage.ctrl.dataList.items[0].disabled = false;
  // Trigger a refresh via StatusMenuVisibleCarPlay + update cached state? No, confirm is open so onStatusChange defers;
  // directly exercise apply when device is already connected via load completing while modal is open:
  confirm("cancel");
  // Now test real confirm("apply") skipping aaConnect when a concurrent load marks device connected!
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  // Start a fresh load? Even simpler: mutate active device state as if in-flight load() completed while confirm was open.
  // Re-open after StatusMenuVisibleCarPlay to verify wired CarPlay status tracking too:
  confirm("cancel");
  sysAppMock._messageTable.StatusMenuCarPlayWifi({params: {payload: {appName: "carplay", appStatus: "Unavailable"}}});
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: false,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  sysAppMock._messageTable.StatusMenuVisibleCarPlay({params: {payload: {appName: "carplay", state: "Visible"}}});
  assert.ok(devCb, "StatusMenuVisibleCarPlay(Visible) must trigger live reload");
  // While load() is in flight (devCb pending), test confirm("apply") skipping aaConnect if devCb marks device connected!
  const pendingLoadCb = devCb;
  devCb = null;
  // First resolve with carplayActive=true, connected=false, open confirm, then fire a second load marking connected=true:
  pendingLoadCb({
    ok: true,
    aaActive: false,
    carplayActive: true,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  // Trigger StatusMenu(Available) BEFORE opening confirm so load() is in flight while confirm opens!
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
  assert.ok(devCb);
  const inflightCb = devCb;
  devCb = null;
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  assert.equal(modal.props.title, "Switch to Android Auto?");
  // In-flight load resolves showing device 3 is already connected while confirm is open:
  inflightCb({
    ok: true,
    aaActive: true,
    carplayActive: false,
    hfpDeviceId: 3,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: true}]
  });
  confirm("apply");
  assert.equal(connCalls.length, connBeforeStaleApply, "Confirm apply must re-check findDev and skip aaConnect if already connected");

  // D) pollActivation timeout (10 polls / 15 s deadline) dismisses Connecting scrim and shows "Unable to connect".
  sysAppMock._messageTable.StatusMenuVisibleCarPlay({params: {payload: {appName: "carplay", state: "Hidden"}}});
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: false,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  devSubPage.ctrl.selectCallback(devSubPage.ctrl, "connect");
  connCalls.at(-1)[1]({ok: true, id: 3, switched: false});
  for (let attempt = 1; attempt <= 10; attempt += 1) {
    devCb = null;
    // Trigger immediate poll via StatusMenu(Available) (or timer):
    sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Available"}}}});
    assert.ok(devCb, `pollActivation attempt ${attempt} must query aaDevices`);
    devCb({
      ok: true,
      aaActive: false,
      carplayActive: false,
      hfpDeviceId: 0,
      devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
    });
  }
  assert.equal(modal.props.title, "Unable to connect", "pollActivation timeout after 10 attempts must show Unable to connect");
  confirm("done");
  assert.equal(modal, null);
  fw.sendEventToMmui("common", "Global.GoBack");
  settle();
  fw.sendEventToMmui("common", "Global.GoBack");
  settle();

  // E) !stateFresh cached frame-0 click: re-opening AA menu renders synchronously from cache,
  //    tapping device -> Connect BEFORE initial load() completes queries fresh aaDevices and prompts
  //    "Switch to Android Auto?" if CarPlay became active while closed!
  devCb = null;
  devListCtrl.properties.selectCallback(devListCtrl, "oc_aa_devices");
  settle();
  assert.ok(devCb, "Initial load() should be in flight");
  // Do NOT resolve initial load() yet; open Pixel 7a Pro from cached frame-0 list and tap Connect!
  pages.at(-1).ctrl.selectCallback(pages.at(-1).ctrl, "dev:3");
  settle();
  const cachedSubPage = pages.at(-1);
  devCb = null;
  cachedSubPage.ctrl.selectCallback(cachedSubPage.ctrl, "connect");
  assert.ok(devCb, "Connect while !stateFresh must issue fresh aaDevices check before deciding prompt");
  assert.equal(cachedSubPage.ctrl.dataList.items[0].disabled, true, "Connect row must disable visually while pre-connect check runs");
  devCb({
    ok: true,
    aaActive: false,
    carplayActive: true,
    hfpDeviceId: 0,
    devices: [{id: 3, name: "Pixel 7a Pro", mac: "74:74:46:B0:ED:51", wcp: false, connected: false}]
  });
  assert.equal(modal.props.title, "Switch to Android Auto?", "Fresh check discovering CarPlay active must prompt confirmation");
  confirm("cancel");
  fw.sendEventToMmui("common", "Global.GoBack");
  settle();
  fw.sendEventToMmui("common", "Global.GoBack");
  settle();

  // Detach restores exact stock disabled state for Applications -> Android Auto (Unavailable -> true)
  // and restores StatusMenuCarPlayWifi / StatusMenuVisibleCarPlay handlers cleanly.
  sysAppMock._messageTable.StatusMenu({params: {payload: {statusMenu: {appName: "androidauto", appStatus: "Unavailable"}}}});
  detachSys();
  assert.equal(appAaItem.disabled, true);
  assert.equal(sysAppMock._messageTable.StatusMenuCarPlayWifi, origCpWifiHandler);
  assert.equal(sysAppMock._messageTable.StatusMenuVisibleCarPlay, origCpWiredHandler);

  // Hidden androidauto (Services toggle off) must NOT be enabled by attachSystem.
  const hiddenAa = {appData: {appName: "androidauto"}, disabled: true};
  Object.defineProperty(hiddenAa.appData, "isVisible", {enumerable: true, get() { return false; }, set() {}});
  const hiddenSys = {
    _masterApplicationDataList: {items: [hiddenAa]},
    _contextTable: {Applications: {readyFunction() {}}}
  };
  const detachHidden = settings.attachSystem(fw, hiddenSys, aaStore);
  assert.equal(hiddenAa.disabled, true);
  detachHidden();

  // 7) Detach while OFF DevicesTab (e.g. SystemTab) without mock _SetDevicesTabStatus rewriting fields
  //    MUST still restore the exact snapshotted DevicesTab Android Auto row fields (B7).
  devApp._SetDevicesTabStatus = function () {};
  fw.getCurrentApp = () => "syssettings";
  fw.getCurrCtxtId = () => "SystemTab";
  detachDev();
  assert.equal(devItems[2].appData, "SetAndroidAuto");
  assert.equal(devItems[2].itemStyle, "styleOnOff");
  assert.equal(devItems[2].disabled, false);
  assert.equal(Object.prototype.hasOwnProperty.call(devItems[2], "hasCaret"), false);
  delete fw._ocAaWireless;
  delete fw.common.setSbName;
  delete fw.common.setSbNameId;
  fw.getCurrentApp = origApp;
  fw.getCurrCtxtId = origCtxt;
  fw._currTmpltInstance = origTmplt;
  fw.sendEventToMmui = origSendMmui;
  fw.getAppInstance = origGetApp;
}

// Developer options -> Export diagnostic log prompts cancel-first, runs queued task, and shows success/failure dialogs.
{
  let exportDiagReply = null;
  const devDiagStore = {
    ...store,
    read: () => ({...store.read(), developer: true, uart: 0, uartCurrent: 0, ssh: 0, sshCurrent: 0, key: "-", fingerprint: "-"}),
    importKey: () => {},
    exportDiag: cb => { exportDiagReply = cb; },
    exportPrefs: () => {},
    importPrefs: () => {},
    restart: () => {},
    uninstall: () => {}
  };
  settings.open(fw, devDiagStore);
  // Root menu: submenu entries carry carets; toggles and modal actions do not (#380).
  const rootCaretMap = Object.fromEntries(
    Array.from(pages.at(-1).ctrl.dataList.items, r => [String(r.appData), !!r.hasCaret])
  );
  assert.deepEqual(rootCaretMap, {
    "0": true,
    "1": true,
    base: false,
    carplay: true,
    androidAuto: true,
    sources: true,
    dial: true,
    backup: true,
    developer: true,
    restart: false,
    uninstall: false,
    about: false
  });
  choose("developer");
  assert.equal(pages.at(-1).ctrl.title.text1, "Developer options");
  assert.ok(pages.at(-1).ctrl.dataList.items.some(r => r.appData === "exportDiag" && r.text1 === "Export diagnostic log"));
  assert.deepEqual(
    Array.from(pages.at(-1).ctrl.dataList.items.filter(r => r.appData === "import" || r.appData === "exportDiag"), r => r.hasCaret),
    [false, false]
  );
  choose("exportDiag");
  assert.equal(modal.props.title, "Export diagnostic log?");
  assert.equal(modal.props.initialFocus, 0);
  confirm("cancel"); assert.equal(exportDiagReply, null);
  choose("exportDiag"); confirm("export"); idle();
  assert.ok(exportDiagReply);
  exportDiagReply(devDiagStore.read());
  assert.equal(modal.props.title, "Diagnostic log exported");
  confirm("done");
  exportDiagReply = null;
  choose("exportDiag"); confirm("export"); idle();
  assert.ok(exportDiagReply);
  exportDiagReply(null);
  assert.equal(modal.props.title, "Export failed");
  confirm("done");
  back(); back();
}
console.log("Reorganized native menus preserve defaults, confirmations, wire keys, restart state and Back focus");
