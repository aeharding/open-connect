const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(process.argv[2], "utf8");
const names = [
    ["fmradio", "FMRadio", "FmRadio"],
    ["amradio", "AMRadio", "AmRadio"],
    ["dab", "DAB", "DabRadio"],
    ["satradio", "SatRadio", "SdarsRadio"],
    ["xmaudio", "XmAudio", "XMAudio"],
    ["aharadio", "AhaRadio", "AhaRadio"],
    ["pandora", "Pandora", "Pandora"],
    ["stitcher", "Stitcher", "StitcherItem"],
    ["btaudio", "BTAudio", "Bluetooth"],
    ["carplay", "CarPlayWifi", "CarPlay"],
    ["carplay", "CarPlay", "USB1CarPlay"],
    ["androidauto", "AndroidAuto", "USB1AndroidAuto"],
    ["", "USB_A", "UsbAudioA"],
    ["", "USB_B", "UsbAudioB"],
    ["cd", "CD", "CdPlayer"],
    ["auxin", "AuxIn", "AuxIn"],
    ["dvd", "DVD", "DVDItem"],
    ["tv", "TV", "TVItem"],
];

function fixture(skip, hidden, sourceOrder, menuLoop, holdScroll) {
    const order = [], factoryIntro = function () { order.push("factoryIntro"); };
    const fw = {
        _appInstances: {},
        instantiateControl(uiaId, parentDiv, name, properties) {
            if (name === "MainMenuCtrl") return new box.MainMenuCtrl(uiaId, parentDiv, name, properties);
            if (name === "List2Ctrl") return new box.List2Ctrl(uiaId, parentDiv, name, properties);
            return null;
        },
        _initApp(id) {
            order.push("initialize:" + id);
            const items = names.map(([appName, audioSourceId, text1Id]) => ({
                appData: {appName, audioSourceId, isVisible: true},
                text1Id,
                disabled: false
            }));
            this._appInstances[id] = {
                _masterEntertainmentDataList: {items},
                _USB1EntIndex: items.findIndex(r => r.appData.audioSourceId === "USB_A"),
                _USB2EntIndex: items.findIndex(r => r.appData.audioSourceId === "USB_B"),
                _masterApplicationDataList: {items: [{appData: {appName: "xmdata", isVisible: true}}]},
                _messageTable: {},
                _contextTable: {IntroAnimation: {contextInFunction: factoryIntro}},
                _buildEntertainmentDataList() {
                    const out = [];
                    for (let i = 0; i < this._masterEntertainmentDataList.items.length; i++) {
                        if (this._masterEntertainmentDataList.items[i].appData.isVisible) {
                            out.push(this._masterEntertainmentDataList.items[i]);
                        }
                    }
                    return {itemCountKnown: true, itemCount: out.length, items: out, vuiSupport: true};
                }
            };
            return "initialized";
        }
    };
    const box = {framework: fw};
    vm.createContext(box);
    vm.runInContext(`
        function MainMenuCtrl() { this._focus = 2; this._hi = 2; }
        MainMenuCtrl.prototype._getFocus = function() { return this._focus; };
        MainMenuCtrl.prototype._setFocus = function(i) { this._focus = i; };
        MainMenuCtrl.prototype._setHighlight = function(i) { this._hi = i; };
        MainMenuCtrl.prototype._offsetFocus = function(dir) {
            var i = this._getFocus() + dir;
            if (i < 0) i = 0;
            if (i > 4) i = 4;
            if (i !== this._getFocus()) { this._setFocus(i); this._setHighlight(i); }
        };
        function List2Ctrl(uiaId, parentDiv, controlId, properties) {
            this.properties = { autoscrollTier1Timeout: 1500, scrollingDuringLoading: false };
            if (properties) { for (var k in properties) this.properties[k] = properties[k]; }
            this._hasFocus = true;
            this._inputMode = "controller";
            this._inLetterIndexMulticontroller = false;
            this._inListReorder = false;
            this._inLoading = false;
            this.dataList = null;
            this._focused = 0;
            this.calls = [];
        }
        List2Ctrl.prototype.hasDataList = function() { return !!(this.dataList && this.dataList.items && this.dataList.itemCount > 0); };
        List2Ctrl.prototype._getFocussedIndex = function() { return this._focused; };
        List2Ctrl.prototype._showFocus = function(idx) { this.calls.push(["showFocus", idx]); this._focused = idx; };
        List2Ctrl.prototype._handleMCCW = function() { this.calls.push(["stockCW"]); return "consumed"; };
        List2Ctrl.prototype._handleMCCCW = function() { this.calls.push(["stockCCW"]); return "consumed"; };
    `, box);
    const parts = [JSON.stringify(skip), JSON.stringify(hidden)];
    if (menuLoop !== undefined || holdScroll !== undefined) {
        parts.push(JSON.stringify(sourceOrder || 0), JSON.stringify(menuLoop || 0), JSON.stringify(holdScroll || 0));
    } else if (sourceOrder !== undefined) {
        parts.push(JSON.stringify(sourceOrder));
    }
    const origInstantiate = fw.instantiateControl;
    vm.runInContext(source.replace("/*OPEN_CONNECT_APPLIED*/", parts.join(",")), box);
    assert.equal(fw._initApp("system"), "initialized");
    return {fw, box, order, factoryIntro, origInstantiate, app: fw._appInstances.system};
}

for (const skip of [0, 1]) {
    const disabled = ["stitcher", "dab", "tv", "aharadio", "pandora", "satradio", "xmaudio", "xmdata", "dvd"];
    const t = fixture(skip, disabled.join(","));
    const rows = t.app._masterEntertainmentDataList.items;
    const originalOrder = rows.map(row => row.appData.appName);
    // Both availability and late native Visible updates must leave selected
    // rows absent. Preserve master entries and indices used by USB/CarPlay.
    for (const row of rows) {
        row.disabled = false;
        row.appData.isVisible = true;
        assert.equal(row.appData.isVisible, !disabled.includes(row.appData.appName));
    }
    assert.deepEqual(rows.map(row => row.appData.appName), originalOrder);
    assert.equal(rows.findIndex(row => row.appData.audioSourceId === "USB_A"), t.app._USB1EntIndex);
    assert.equal(rows[t.app._USB1EntIndex - 2].text1Id, "USB1CarPlay");
    assert.equal(rows[t.app._USB1EntIndex - 1].text1Id, "USB1AndroidAuto");
    const satelliteData = t.app._masterApplicationDataList.items[0].appData;
    satelliteData.isVisible = true;
    assert.equal(satelliteData.isVisible, false);
    assert(rows.filter(row => row.appData.isVisible).every(row => !disabled.includes(row.appData.appName)));
    if (!skip) assert.equal(t.app._contextTable.IntroAnimation.contextInFunction, t.factoryIntro);
    else assert.notEqual(t.app._contextTable.IntroAnimation.contextInFunction, t.factoryIntro);
    // Replacement of the USB/Settings client is separate from the page hook.
    t.box.OpenConnect = {saved: "all-on", dispose() { delete t.box.OpenConnect; }};
    t.box.OpenConnect.dispose();
    const before = t.app;
    t.fw._initApp("system");
    assert.notEqual(t.fw._appInstances.system, before);
    assert.equal(t.fw._appInstances.system._masterEntertainmentDataList.items[6].appData.isVisible, false);
}
{
    const t = fixture(0, "", 0);
    assert(t.app._masterEntertainmentDataList.items.every(row => row.appData.isVisible));
    assert.equal(t.app._contextTable.IntroAnimation.contextInFunction, t.factoryIntro);
    const built = t.app._buildEntertainmentDataList();
    assert.equal(built.items[0].appData.audioSourceId, "FMRadio");
}
{
    // Issue #216: Phone & media first reorders ONLY _buildEntertainmentDataList() output,
    // preserving _masterEntertainmentDataList order & Mazda _USB1EntIndex arithmetic,
    // and composing cleanly with concealed Base/Pandora/SiriusXM/Android Auto rows.
    const disabled = ["stitcher", "dab", "tv", "aharadio", "dvd", "pandora", "satradio", "xmaudio", "xmdata", "androidauto"];
    const t = fixture(1, disabled.join(","), 1);
    const master = t.app._masterEntertainmentDataList.items;
    assert.equal(master[0].appData.audioSourceId, "FMRadio");
    assert.equal(master[t.app._USB1EntIndex].appData.audioSourceId, "USB_A");
    assert.equal(master[t.app._USB1EntIndex - 2].text1Id, "USB1CarPlay");
    assert.equal(master[t.app._USB1EntIndex - 1].text1Id, "USB1AndroidAuto");
    const built = t.app._buildEntertainmentDataList();
    assert.equal(built.itemCount, built.items.length);
    assert.equal(built.vuiSupport, true);
    assert.deepEqual(
        Array.from(built.items, r => r.appData.audioSourceId),
        ["CarPlayWifi", "CarPlay", "USB_A", "USB_B", "BTAudio", "FMRadio", "AMRadio", "CD", "AuxIn"]
    );
    // Live reload re-applies the ordering hook cleanly.
    t.fw._initApp("system");
    const rebuilt = t.fw._appInstances.system._buildEntertainmentDataList();
    assert.deepEqual(
        Array.from(rebuilt.items, r => r.appData.audioSourceId),
        ["CarPlayWifi", "CarPlay", "USB_A", "USB_B", "BTAudio", "FMRadio", "AMRadio", "CD", "AuxIn"]
    );
    // With all sources visible (no hidden services), AndroidAuto sits right after CarPlay.
    const tAll = fixture(0, "", 1);
    assert.equal(tAll.app._contextTable.IntroAnimation.contextInFunction, tAll.factoryIntro);
    assert.deepEqual(
        Array.from(tAll.app._buildEntertainmentDataList().items.slice(0, 8), r => r.appData.audioSourceId),
        ["CarPlayWifi", "CarPlay", "AndroidAuto", "USB_A", "USB_B", "BTAudio", "FMRadio", "AMRadio"]
    );
}
{
    // Issue #213: Factory off leaves instantiateControl untouched.
    const tOff = fixture(0, "", 0, 0, 0);
    assert.equal(tOff.fw.instantiateControl, tOff.origInstantiate);
    const mmOff = tOff.fw.instantiateControl("system", null, "MainMenuCtrl", {});
    mmOff._focus = 0; mmOff._offsetFocus(-1); assert.equal(mmOff._focus, 0);
    const lOff = tOff.fw.instantiateControl("syssettings", null, "List2Ctrl", {});
    assert.equal(lOff.properties.autoscrollTier1Timeout, 1500);

    // Issue #213: holdScroll=1 alone changes default autoscrollTier1Timeout 1500->1000
    // without touching explicit caller timeouts or wrapping MainMenu/List2.
    const tHold = fixture(0, "", 0, 0, 1);
    const mmHold = tHold.fw.instantiateControl("system", null, "MainMenuCtrl", {});
    mmHold._focus = 4; mmHold._offsetFocus(1); assert.equal(mmHold._focus, 4);
    const lDefault = tHold.fw.instantiateControl("syssettings", null, "List2Ctrl", {});
    assert.equal(lDefault.properties.autoscrollTier1Timeout, 1000);
    const lExplicit = tHold.fw.instantiateControl("syssettings", null, "List2Ctrl", {autoscrollTier1Timeout: 1500});
    assert.equal(lExplicit.properties.autoscrollTier1Timeout, 1500);
    const lCustom = tHold.fw.instantiateControl("syssettings", null, "List2Ctrl", {autoscrollTier1Timeout: 2000});
    assert.equal(lCustom.properties.autoscrollTier1Timeout, 2000);
    lDefault.dataList = {itemCountKnown: true, itemCount: 2, items: [{disabled: false}, {disabled: false}]};
    lDefault._focused = 1;
    assert.equal(lDefault._handleMCCW(), "consumed");
    assert.equal(JSON.stringify(lDefault.calls), JSON.stringify([["stockCW"]]));

    // Issue #213: menuLoop=1 alone wraps MainMenuCtrl and List2Ctrl cleanly while
    // preserving factory autoscrollTier1Timeout=1500 and all safety guards.
    const tLoop = fixture(0, "", 0, 1, 0);
    const mm = tLoop.fw.instantiateControl("system", null, "MainMenuCtrl", {});
    mm._focus = 0; mm._offsetFocus(-1); assert.equal(mm._focus, 4); assert.equal(mm._hi, 4);
    mm._offsetFocus(1); assert.equal(mm._focus, 0); assert.equal(mm._hi, 0);
    mm._offsetFocus(1); assert.equal(mm._focus, 1);
    mm._focus = -1; mm._offsetFocus(-1); assert.equal(mm._focus, 4);
    mm._focus = -1; mm._offsetFocus(1); assert.equal(mm._focus, 0);
    // Second instantiation stays idempotent.
    const mm2 = tLoop.fw.instantiateControl("system", null, "MainMenuCtrl", {});
    mm2._focus = 4; mm2._offsetFocus(1); assert.equal(mm2._focus, 0);

    const list = tLoop.fw.instantiateControl("syssettings", null, "List2Ctrl", {});
    assert.equal(list.properties.autoscrollTier1Timeout, 1500);
    // Disabled first & last items: enabled range is [1, 2, 3].
    list.dataList = {
        itemCountKnown: true,
        itemCount: 5,
        items: [{disabled: true}, {disabled: false}, {disabled: false}, {disabled: false}, {disabled: true}]
    };
    const popCall = () => JSON.stringify(list.calls.pop());
    list._focused = 3;
    assert.equal(list._handleMCCW(), "consumed");
    assert.equal(popCall(), JSON.stringify(["showFocus", 1]));
    assert.equal(list._focused, 1);
    assert.equal(list._handleMCCCW(), "consumed");
    assert.equal(popCall(), JSON.stringify(["showFocus", 3]));
    assert.equal(list._focused, 3);
    // Middle move falls through to stock.
    list._focused = 2;
    list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._handleMCCCW(); assert.equal(popCall(), JSON.stringify(["stockCCW"]));
    // Guards fall through to stock: null focus, letter index, reorder, loading, unknown count, single enabled item, sparse item.
    list._focused = null; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._focused = 3;
    list._inLetterIndexMulticontroller = true; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._inLetterIndexMulticontroller = false;
    list._inListReorder = true; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._inListReorder = false;
    list._inLoading = true; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._inLoading = false;
    list._inputMode = "touch"; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list._inputMode = "controller";
    list.dataList.itemCountKnown = false; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list.dataList.itemCountKnown = true;
    list.dataList = {itemCountKnown: true, itemCount: 2, items: [{disabled: true}, {disabled: false}]};
    list._focused = 1; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list.dataList = {itemCountKnown: true, itemCount: 2, items: [undefined, {disabled: false}]};
    list._focused = 1; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    // Lazy-loaded List2Ctrl placeholder slots ({itemStyle: "empty"}) must fall through to stock.
    list.dataList = {
        itemCountKnown: true,
        itemCount: 3,
        items: [{disabled: false}, {disabled: false}, {itemStyle: "empty"}]
    };
    list._focused = 0; list._handleMCCCW(); assert.equal(popCall(), JSON.stringify(["stockCCW"]));
    list._focused = 1; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));
    list.dataList = {
        itemCountKnown: true,
        itemCount: 3,
        items: [{itemStyle: "empty"}, {disabled: false}, {disabled: false}]
    };
    list._focused = 2; list._handleMCCW(); assert.equal(popCall(), JSON.stringify(["stockCW"]));

    // Both menuLoop=1 and holdScroll=1 active together.
    const tBoth = fixture(1, "pandora", 1, 1, 1);
    const lBoth = tBoth.fw.instantiateControl("syssettings", null, "List2Ctrl", {});
    assert.equal(lBoth.properties.autoscrollTier1Timeout, 1000);
    lBoth.dataList = {itemCountKnown: true, itemCount: 2, items: [{disabled: false}, {disabled: false}]};
    lBoth._focused = 1; lBoth._handleMCCW(); assert.equal(lBoth._focused, 0);
}
{
    // Issue #276: CarPlay (NoteOnUseData / NoteOnUseDataWCP) and Android Auto (NoteOnUseData)
    // connection disclaimers auto-accept through stock callbacks only when Startup disclaimer=Skip.
    function appFixture(skip) {
        const sent = [], timers = new Map(), logCalls = [];
        let nextTimer = 1, currApp = "carplay", currCtxt = "NoteOnUseData", fwState = "idle";
        let focusStack = [{id: "carplay"}];
        const fw = {
            _appInstances: {},
            _FWK_STATE_IDLE: "idle",
            _FWK_STATE_TMPLT_CHANGE: "templateChange",
            get _frameworkState() { return fwState; },
            set _frameworkState(v) { fwState = v; },
            get _focusStack() { return focusStack; },
            set _focusStack(v) { focusStack = v; },
            getCurrentApp() { return currApp; },
            getCurrCtxtId() { return currCtxt; },
            sendEventToMmui(uiaId, evt) { sent.push([uiaId, evt]); },
            instantiateControl() { return null; },
            _initApp(id) {
                if (id === "carplay") {
                    const app = {
                        uiaId: "carplay",
                        _cachedFirstDialogDeviceName: "Alex's iPhone",
                        _connectingDeviceInfo: {btMacAddress: "aa:bb:cc:dd:ee:ff", friendlyName: ""},
                        _currentContext: null,
                        _dialogSelectCallback(btn, appData) {
                            if (appData === "SelectAgree") {
                                this._connectingDeviceInfo.friendlyName = this._cachedFirstDialogDeviceName;
                                this._connectingDeviceInfo.btMacAddress = null;
                            }
                            fw.sendEventToMmui(this.uiaId, appData);
                        }
                    };
                    const boundSel = app._dialogSelectCallback.bind(app);
                    app._contextTable = {
                        NoteOnUseData: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}}
                        },
                        NoteOnUseDataWCP: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}},
                            displayedFunction() { logCalls.push("origWcpDisp"); return "wcp-ok"; },
                            noLongerDisplayedFunction() { logCalls.push("origWcpHide"); }
                        },
                        StopForSetup: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}}
                        }
                    };
                    this._appInstances[id] = app;
                    return "cp-init";
                }
                if (id === "androidauto") {
                    const app = {
                        uiaId: "androidauto",
                        _currentContext: null,
                        _dialogDefaultSelectCallbackNoteOnUseData(btn, appData) {
                            fw.sendEventToMmui(this.uiaId, appData);
                        }
                    };
                    const boundSel = app._dialogDefaultSelectCallbackNoteOnUseData.bind(app);
                    app._contextTable = {
                        NoteOnUseData: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}},
                            displayedFunction: null
                        },
                        NoteOnUseAudio: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}}
                        },
                        ErrorCondition_DSU: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}}
                        },
                        ErrorCondition_NVSSU: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}}
                        }
                    };
                    this._appInstances[id] = app;
                    return "aa-init";
                }
                if (id === "system") {
                    const app = {
                        uiaId: "system",
                        _currentContext: null,
                        _masterEntertainmentDataList: {items: []},
                        _masterApplicationDataList: {items: []},
                        _disclaimerTime: {timeoutId: null, reset: true},
                        _selectCallbackDisclaimer(btn, appData) {
                            if (appData === "Global.Yes") {
                                this._disclaimerTime.timeoutId = null;
                                this._disclaimerTime.reset = true;
                                fw.sendEventToMmui("common", appData);
                            }
                        }
                    };
                    const boundSel = app._selectCallbackDisclaimer.bind(app);
                    app._contextTable = {
                        IntroAnimation: {},
                        Disclaimer: {
                            controlProperties: {Dialog3Ctrl: {defaultSelectCallback: boundSel}},
                            displayedFunction() { logCalls.push("origDiscDisp"); return "disc-ok"; },
                            noLongerDisplayedFunction() { logCalls.push("origDiscHide"); }
                        }
                    };
                    this._appInstances[id] = app;
                    return "sys-init";
                }
                return "other";
            }
        };
        const box = {
            framework: fw,
            setTimeout(fn, ms) {
                const tid = nextTimer++;
                timers.set(tid, {fn, ms});
                return tid;
            },
            clearTimeout(tid) { timers.delete(tid); }
        };
        vm.createContext(box);
        vm.runInContext(source.replace("/*OPEN_CONNECT_APPLIED*/", `${skip},""`), box);
        function flushTimers() {
            const pending = Array.from(timers.entries());
            timers.clear();
            for (const [, entry] of pending) entry.fn();
        }
        return {
            fw, sent, timers, logCalls, flushTimers,
            setApp: v => { currApp = v; focusStack = [{id: v}]; },
            setFocus: v => { focusStack = v; },
            setCtxt: v => { currCtxt = v; },
            setState: v => { fwState = v; }
        };
    }

    // Factory (skip=0): CarPlay, Android Auto, and system Disclaimer dialogs are untouched.
    const tOff = appFixture(0);
    assert.equal(tOff.fw._initApp("carplay"), "cp-init");
    assert.equal(tOff.fw._initApp("androidauto"), "aa-init");
    assert.equal(tOff.fw._initApp("system"), "sys-init");
    assert.equal(tOff.fw._appInstances.carplay._contextTable.NoteOnUseData.displayedFunction, undefined);
    assert.equal(tOff.fw._appInstances.androidauto._contextTable.NoteOnUseData.displayedFunction, null);
    tOff.setApp("system");
    tOff.setCtxt("Disclaimer");
    tOff.fw._appInstances.system._currentContext = {uiaId: "system", ctxtId: "Disclaimer", contextSeq: 0};
    assert.equal(tOff.fw._appInstances.system._contextTable.Disclaimer.displayedFunction(), "disc-ok");
    assert.equal(tOff.timers.size, 0);
    tOff.flushTimers();
    assert.equal(tOff.sent.length, 0);

    // Skip (skip=1): CarPlay wired NoteOnUseData auto-accepts once per contextSeq (including seq=0)
    // and leaves shared _dialogSelectCallback & StopForSetup untouched.
    const tOn = appFixture(1);
    assert.equal(tOn.fw._initApp("carplay"), "cp-init");
    const cp = tOn.fw._appInstances.carplay;
    assert.equal(cp._contextTable.StopForSetup.displayedFunction, undefined);
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 0};
    tOn.setCtxt("NoteOnUseData");
    cp._contextTable.NoteOnUseData.displayedFunction();
    assert.equal(tOn.sent.length, 0); // deferred until next macrotask
    assert.equal(tOn.timers.size, 1);
    tOn.flushTimers();
    assert.deepEqual(tOn.sent, [["carplay", "SelectAgree"]]);
    assert.equal(cp._connectingDeviceInfo.friendlyName, "Alex's iPhone");
    assert.equal(cp._connectingDeviceInfo.btMacAddress, null);
    // Repeated displayedFunction for same contextSeq=0 does not re-fire.
    cp._contextTable.NoteOnUseData.displayedFunction();
    assert.equal(tOn.timers.size, 0);

    // Wired CarPlay with _cachedFirstDialogDeviceName === undefined still fires cleanly.
    cp._cachedFirstDialogDeviceName = undefined;
    cp._connectingDeviceInfo = {btMacAddress: "aa:bb:cc:dd:ee:ff", friendlyName: "old"};
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 1};
    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[1], ["carplay", "SelectAgree"]);
    assert.equal(cp._connectingDeviceInfo.friendlyName, undefined);
    assert.equal(cp._connectingDeviceInfo.btMacAddress, null);
    cp._cachedFirstDialogDeviceName = "Alex's iPhone";

    // CarPlay wireless NoteOnUseDataWCP preserves original displayed/noLonger callbacks and fires on new seq.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseDataWCP", contextSeq: 2};
    tOn.setCtxt("NoteOnUseDataWCP");
    assert.equal(cp._contextTable.NoteOnUseDataWCP.displayedFunction(), "wcp-ok");
    assert.deepEqual(tOn.logCalls, ["origWcpDisp"]);
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[2], ["carplay", "SelectAgree"]);

    // noLongerDisplayedFunction cancels pending auto-accept before timer fires.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseDataWCP", contextSeq: 3};
    cp._contextTable.NoteOnUseDataWCP.displayedFunction();
    assert.equal(tOn.timers.size, 1);
    cp._contextTable.NoteOnUseDataWCP.noLongerDisplayedFunction();
    assert.deepEqual(tOn.logCalls, ["origWcpDisp", "origWcpDisp", "origWcpHide"]);
    assert.equal(tOn.timers.size, 0);
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 3);

    // Manual Disagree via pre-bound Dialog3Ctrl.defaultSelectCallback cancels timer AND suppresses
    // re-firing if displayedFunction is called again for the same contextSeq.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 4};
    tOn.setCtxt("NoteOnUseData");
    cp._contextTable.NoteOnUseData.displayedFunction();
    assert.equal(tOn.timers.size, 1);
    cp._contextTable.NoteOnUseData.controlProperties.Dialog3Ctrl.defaultSelectCallback(null, "SelectDisagree");
    assert.equal(tOn.timers.size, 0);
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[3], ["carplay", "SelectDisagree"]);
    assert.equal(tOn.sent.length, 4);
    cp._contextTable.NoteOnUseData.displayedFunction();
    assert.equal(tOn.timers.size, 0);

    // Preemption by backupparking (loadingApp, loadingTmplt, templateChange, _focusStack shift,
    // getCurrCtxtId mismatch, or foreground switch) keeps timer inert AND does not poison lastSeq
    // so returning to NoteOnUseData on the same contextSeq still auto-accepts.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 5};
    tOn.setCtxt("NoteOnUseData");
    for (const busyState of ["loadingApp", "loadingTmplt", "templateChange"]) {
        cp._contextTable.NoteOnUseData.displayedFunction();
        tOn.setState(busyState);
        tOn.flushTimers();
        assert.equal(tOn.sent.length, 4, busyState);
        tOn.setState("idle");
    }
    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.setFocus([{id: "backupparking"}, {id: "carplay"}]);
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 4);
    tOn.setFocus([{id: "carplay"}]);

    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.setCtxt("StopForSetup");
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 4);
    tOn.setCtxt("NoteOnUseData");

    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.setApp("backupparking");
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 4);
    // Return to CarPlay NoteOnUseData with the same contextSeq=5 -> now auto-accepts!
    tOn.setApp("carplay");
    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[4], ["carplay", "SelectAgree"]);
    assert.equal(tOn.sent.length, 5);

    // Context change before timer fires (NoteOnUseData -> StopForSetup) stays inert.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 6};
    cp._contextTable.NoteOnUseData.displayedFunction();
    cp._currentContext = {uiaId: "carplay", ctxtId: "StopForSetup", contextSeq: 7};
    tOn.setCtxt("StopForSetup");
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 5);

    // Reload replaces app instance -> stale timer from old instance stays inert.
    cp._currentContext = {uiaId: "carplay", ctxtId: "NoteOnUseData", contextSeq: 8};
    tOn.setCtxt("NoteOnUseData");
    cp._contextTable.NoteOnUseData.displayedFunction();
    tOn.fw._initApp("carplay");
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 5);

    // Android Auto NoteOnUseData auto-accepts, supports noLonger cancellation & manual Disagree
    // suppression, and leaves NoteOnUseAudio / ErrorCondition_* dialogs untouched.
    tOn.setApp("androidauto");
    tOn.setCtxt("NoteOnUseData");
    assert.equal(tOn.fw._initApp("androidauto"), "aa-init");
    const aa = tOn.fw._appInstances.androidauto;
    assert.equal(aa._contextTable.NoteOnUseAudio.displayedFunction, undefined);
    assert.equal(aa._contextTable.ErrorCondition_DSU.displayedFunction, undefined);
    assert.equal(aa._contextTable.ErrorCondition_NVSSU.displayedFunction, undefined);
    aa._currentContext = {uiaId: "androidauto", ctxtId: "NoteOnUseData", contextSeq: 10};
    aa._contextTable.NoteOnUseData.displayedFunction();
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[5], ["androidauto", "SelectAndroidAuto"]);

    aa._currentContext = {uiaId: "androidauto", ctxtId: "NoteOnUseData", contextSeq: 11};
    aa._contextTable.NoteOnUseData.displayedFunction();
    aa._contextTable.NoteOnUseData.noLongerDisplayedFunction();
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 6);

    aa._currentContext = {uiaId: "androidauto", ctxtId: "NoteOnUseData", contextSeq: 12};
    aa._contextTable.NoteOnUseData.displayedFunction();
    aa._contextTable.NoteOnUseData.controlProperties.Dialog3Ctrl.defaultSelectCallback(null, "ChangeDialogNoteOnUseAudio");
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[6], ["androidauto", "ChangeDialogNoteOnUseAudio"]);
    assert.equal(tOn.sent.length, 7);
    aa._contextTable.NoteOnUseData.displayedFunction();
    assert.equal(tOn.timers.size, 0);

    // Real-car fallback (#282): system/Disclaimer reached via Reverse-at-boot or warm ACC cycle
    // holds off while backupparking owns focus, then auto-accepts once system/Disclaimer is focused + idle.
    tOn.setApp("system");
    tOn.setCtxt("Disclaimer");
    assert.equal(tOn.fw._initApp("system"), "sys-init");
    const sys = tOn.fw._appInstances.system;
    sys._currentContext = {uiaId: "system", ctxtId: "Disclaimer", contextSeq: 20};
    tOn.setFocus([{id: "backupparking"}, {id: "system"}]);
    assert.equal(sys._contextTable.Disclaimer.displayedFunction(), "disc-ok");
    tOn.flushTimers();
    assert.equal(tOn.sent.length, 7, "backupparking focus blocks Disclaimer auto-accept");
    tOn.setFocus([{id: "system"}]);
    sys._contextTable.Disclaimer.displayedFunction();
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[7], ["common", "Global.Yes"]);
    assert.equal(tOn.sent.length, 8);
    // Repeated displayedFunction for same contextSeq does not re-fire.
    sys._contextTable.Disclaimer.displayedFunction();
    assert.equal(tOn.timers.size, 0);
    // Manual Agree click cancels timer cleanly.
    sys._currentContext = {uiaId: "system", ctxtId: "Disclaimer", contextSeq: 21};
    sys._contextTable.Disclaimer.displayedFunction();
    sys._contextTable.Disclaimer.controlProperties.Dialog3Ctrl.defaultSelectCallback(null, "Global.Yes");
    assert.equal(tOn.timers.size, 0);
    tOn.flushTimers();
    assert.deepEqual(tOn.sent[8], ["common", "Global.Yes"]);
    assert.equal(tOn.sent.length, 9);
}

// Speed-restriction unlock (touch=3, applied[5] === 1):
// suppresses Common Global.AtSpeed while keeping Global.NoSpeed intact.
{
    function makeCommon() {
        const calls = [];
        const common = {
            _atSpeed: false,
            _AtSpeedMsgHandler(msg) { this._atSpeed = true; calls.push(["atSpeed", msg]); },
            _NoSpeedMsgHandler(msg) { this._atSpeed = false; calls.push(["noSpeed", msg]); },
            getAtSpeedValue() { return this._atSpeed; },
            calls
        };
        common._messageTable = {
            "Global.AtSpeed": common._AtSpeedMsgHandler.bind(common),
            "Global.NoSpeed": common._NoSpeedMsgHandler.bind(common)
        };
        return common;
    }

    // 1. Disabled (applied[5] omitted/0): Common is untouched.
    {
        const fw = {
            _appInstances: {},
            common: null,
            _initApp() {},
            _commonFinishedLoading() { this.common = makeCommon(); return "loaded"; }
        };
        const box = {framework: fw};
        vm.createContext(box);
        vm.runInContext(source.replace("/*OPEN_CONNECT_APPLIED*/", '0,"",0,0,0,0'), box);
        assert.equal(fw._commonFinishedLoading(), "loaded");
        assert.equal(typeof fw.common._messageTable["Global.AtSpeed"], "function");
        fw.common._messageTable["Global.AtSpeed"]({msgId: "Global.AtSpeed"});
        assert.equal(fw.common.getAtSpeedValue(), true);
        assert.equal(fw.common.calls.length, 1);
    }

    // 2. Enabled (applied[5] === 1): patches Common created via _commonFinishedLoading.
    {
        const fw = {
            _appInstances: {},
            common: null,
            _initApp() {},
            _commonFinishedLoading() { this.common = makeCommon(); return "loaded"; }
        };
        const box = {framework: fw};
        vm.createContext(box);
        vm.runInContext(source.replace("/*OPEN_CONNECT_APPLIED*/", '0,"",0,0,0,1'), box);
        assert.equal(fw._commonFinishedLoading(), "loaded");
        assert.equal("Global.AtSpeed" in fw.common._messageTable, false);
        assert.equal(typeof fw.common._messageTable["Global.NoSpeed"], "function");
        fw.common._AtSpeedMsgHandler({msgId: "Global.AtSpeed"});
        assert.equal(fw.common.getAtSpeedValue(), false);
        fw.common._messageTable["Global.NoSpeed"]({msgId: "Global.NoSpeed"});
        assert.deepEqual(fw.common.calls, [["noSpeed", {msgId: "Global.NoSpeed"}]]);
    }

    // 3. Enabled when fw.common already exists before hook runs: patches immediately and clears _atSpeed.
    {
        const existing = makeCommon();
        existing._atSpeed = true;
        const fw = {_appInstances: {}, common: existing, _initApp() {}};
        const box = {framework: fw};
        vm.createContext(box);
        vm.runInContext(source.replace("/*OPEN_CONNECT_APPLIED*/", '0,"",0,0,0,1'), box);
        assert.equal(existing.getAtSpeedValue(), false);
        assert.equal("Global.AtSpeed" in existing._messageTable, false);
        assert.equal(typeof existing._messageTable["Global.NoSpeed"], "function");
        existing._AtSpeedMsgHandler({msgId: "Global.AtSpeed"});
        assert.equal(existing.getAtSpeedValue(), false);
    }
}
console.log("System hook preserves source indices, applied policy, late visibility, source order, nav conveniences, reload, app disclaimers and factory Intro");
