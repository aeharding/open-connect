/* SPDX-License-Identifier: AGPL-3.0-or-later */
var ocCarPlay = (function (fw, win) {
  "use strict";
  var tokenEl = document.querySelector('meta[name="open-connect-token"]');
  var bootId = tokenEl && tokenEl.getAttribute("data-boot");
  if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(bootId)) {
    return null;
  }

  var mark = "oc107:" + bootId + ":";
  var armed;
  var liveDevice = "";
  var edge;
  var ttlTimer;
  var pumpTimer;
  var inputCount = 0;
  var seqNum = 0;
  var batchState;
  var firstConnection = true;
  var focusTrusted = true;
  var focusList;
  var lastForegroundCtxt;
  var lastFocusCtxt;
  var lastAppCtxt = {};
  var connectingAlert = false;
  var connectingApp = "";
  var connectingSrcSeq = 0;
  var connectingSeq = 0;
  var reverseResumeApp = "";
  var reverseResumeSeq = 0;
  var SAFETY_APP = /^(backupparking|phone|mobile911)$/;
  var connectBoundarySeq = 0;
  var skipConnectUntil = 0;
  var reclaimUntil = 0;
  var reclaimCount = 0;
  var lastReclaim = 0;
  var reclaimMinSeq = 0;
  var reclaiming = false;

  var api = {
    busy: 0,
    loaded: 0,
    early: [],
    cancel: stop,
    pump: pump,
    wrap: wrap
  };

  api.copy = function (msg) {
    return msg && [msg.uiaId, msg.ctxtId, msg.contextSeq];
  };

  function readSlot(useSessionStorage) {
    try {
      return (useSessionStorage ? win.sessionStorage && win.sessionStorage.getItem("oc107") : win.name) || "";
    } catch (e) {
      return null;
    }
  }

  function saveMarker(stateCode) {
    var value = mark + stateCode;
    var winName = readSlot(0);
    var storageVal = readSlot(1);
    try {
      if (winName != null && (!winName || winName.indexOf("oc107:") === 0)) {
        win.name = value;
      }
    } catch (e) {}
    try {
      if (storageVal || readSlot(0) !== value) {
        win.sessionStorage.setItem("oc107", value);
      }
    } catch (e) {}
    winName = readSlot(0);
    storageVal = readSlot(1);
    return (
      winName != null &&
      storageVal != null &&
      (winName === value || storageVal === value) &&
      (stateCode === "C" || (winName !== mark + "C" && storageVal !== mark + "C"))
    );
  }

  armed = [readSlot(0), readSlot(1)].every(function (value) {
    return value != null && (value.indexOf(mark) !== 0 || value === mark + "A");
  });

  function stop() {
    edge = null;
    clearTimeout(ttlTimer);
    clearTimeout(pumpTimer);
  }

  function isConnectingCtx(uiaId, ctxtId, params) {
    if ((uiaId === "carplay" || uiaId === "btpairing") && ctxtId === "ConnectingDevice") {
      return true;
    }
    if (uiaId === "system" && ctxtId === "SourceReconnect") {
      var payload = params && params.payload;
      return !!(payload && (payload.audioSource === "CarPlay" || payload.audioSource === "CarPlayWifi"));
    }
    return false;
  }

  function clearConnectingAlert() {
    connectingAlert = false;
    connectingApp = "";
    connectingSrcSeq = 0;
    connectingSeq = 0;
    reverseResumeApp = "";
    reverseResumeSeq = 0;
    connectBoundarySeq = seqNum;
  }

  function clearReclaim() {
    reclaimUntil = 0;
    reclaimCount = 0;
    lastReclaim = 0;
    reclaimMinSeq = 0;
  }

  function clearSkip() {
    skipConnectUntil = 0;
    clearReclaim();
  }

  function suppressPendingConnect() {
    var minSeq = connectingSeq ? connectingSeq - 1 : seqNum;
    clearConnectingAlert();
    skipConnectUntil = Date.now() + 60000;
    reclaimUntil = skipConnectUntil;
    reclaimCount = 0;
    lastReclaim = 0;
    reclaimMinSeq = minSeq;
    stop();
  }

  function tryReclaimNativeCarPlay(ctxSeq) {
    var now = Date.now();
    if (
      !reclaimUntil ||
      now >= reclaimUntil ||
      reclaimUntil - now > 60000 ||
      (reclaimCount > 0 && now < lastReclaim) ||
      reclaimCount >= 3
    ) {
      clearReclaim();
      return;
    }
    if (reclaimCount > 0 && now - lastReclaim < 1000) {
      return;
    }
    if (
      (focusList && focusList[0] && SAFETY_APP.test(focusList[0].id)) ||
      (fw._focusStack && fw._focusStack[0] && SAFETY_APP.test(fw._focusStack[0].id)) ||
      (typeof fw.getCurrentApp === "function" && SAFETY_APP.test(fw.getCurrentApp())) ||
      typeof fw.sendEventToMmui !== "function"
    ) {
      return;
    }
    reclaimCount++;
    lastReclaim = now;
    if (ctxSeq && ctxSeq > reclaimMinSeq) {
      reclaimMinSeq = ctxSeq;
    }
    /* Shrink reclaim window to 3 s after first bounce-back so a subsequent
     * user-initiated physical long-press Home into CarPlay is not fought. */
    if (reclaimUntil > now + 3000) {
      reclaimUntil = now + 3000;
    }
    reclaiming = true;
    try {
      fw.sendEventToMmui("common", "Global.IntentHome");
    } catch (err) {
      clearReclaim();
    } finally {
      reclaiming = false;
    }
  }

  function observeContext(uiaId, ctxtId, params, fromFocus, ctxSeq) {
    if (!uiaId || !ctxtId || ctxtId === "Idle") {
      return;
    }
    if (isConnectingCtx(uiaId, ctxtId, params)) {
      var resumeMatch = !!(
        fromFocus &&
        reverseResumeApp &&
        uiaId === reverseResumeApp &&
        ctxSeq === reverseResumeSeq
      );
      reverseResumeApp = "";
      reverseResumeSeq = 0;
      if ((ctxSeq ? ctxSeq > connectBoundarySeq : connectBoundarySeq === 0) || resumeMatch) {
        connectingAlert = true;
        connectingApp = uiaId;
        connectingSrcSeq = ctxSeq;
        connectingSeq = seqNum;
      }
    } else if (connectingAlert) {
      if (uiaId === "system" && ctxtId === "HomeScreen") {
        suppressPendingConnect();
      } else if (fromFocus && uiaId === "system" && (!ctxSeq || ctxSeq < connectingSeq)) {
        return;
      } else if (uiaId === "backupparking") {
        var resumeApp = connectingApp && connectingApp !== "system" ? connectingApp : "";
        var resumeSeq = resumeApp ? connectingSrcSeq : 0;
        clearConnectingAlert();
        reverseResumeApp = resumeApp;
        reverseResumeSeq = resumeSeq;
      } else {
        clearConnectingAlert();
      }
    } else if (uiaId !== "backupparking") {
      reverseResumeApp = "";
      reverseResumeSeq = 0;
    }
    if (uiaId === "carplay" && ctxtId === "CarPlayUI" && (!fromFocus || (ctxSeq && ctxSeq > reclaimMinSeq))) {
      tryReclaimNativeCarPlay(ctxSeq);
    }
  }

  function schedulePump() {
    if (!edge) {
      return;
    }
    clearTimeout(pumpTimer);
    pumpTimer = setTimeout(pump, 0);
  }

  function wrap(obj, key, before, after) {
    var orig = obj[key];
    obj[key] = function () {
      try {
        if (before) {
          before.apply(this, arguments);
        }
      } catch (err) {
        stop();
      }
      try {
        return orig.apply(this, arguments);
      } finally {
        try {
          if (after) {
            after.apply(this, arguments);
          }
        } catch (err) {
          stop();
        }
      }
    };
  }

  function noteMessage(msg) {
    if (msg._cp) {
      return;
    }
    var snapshot = batchState || {t: Date.now(), k: inputCount};
    Object.defineProperty(msg, "_cp", {
      value: {
        end: snapshot.t + 15000,
        k: snapshot.k,
        seq: ++seqNum
      }
    });

    var payload = msg.params && msg.params.payload;
    var msgId = msg.msgId;

    if (msg.msgType === "focusStack") {
      focusList = msg.appIdList;
    }
    if (msg.msgType === "ctxtChg") {
      if (msg.uiaId && msg.ctxtId && msg.ctxtId !== "Idle") {
        lastAppCtxt[msg.uiaId] = msg;
      }
      var isForeground = msg.uiaId === fw.getCurrentApp() ||
        (focusList && focusList[0] && focusList[0].id === msg.uiaId);
      if (isForeground && msg.ctxtId !== "Idle") {
        lastForegroundCtxt = msg;
        msg._cp.obs = true;
        observeContext(msg.uiaId, msg.ctxtId, msg.params, false, msg._cp.seq);
      }
      if (isForeground || /^(backupparking|phone)$/.test(msg.uiaId) || msg.ctxtId === "DisplayOff") {
        msg._cp.ctx = api.copy(msg);
      }
      if (msg.uiaId === "backupparking") {
        msg._cp.base = api.copy(fw._currTmpltInstance && fw._currTmpltInstance.contextInfo);
      }
    }

    if (msg.uiaId === "carplay" && msgId === "TimedSbn_CarplaySessionFailure") {
      clearConnectingAlert();
      clearSkip();
    }

    if (msg.uiaId === "carplay" && msgId === "SendCPSessionState" && payload) {
      if (payload.state === false) {
        var hadLive = !!liveDevice;
        stop();
        if (hadLive) {
          clearConnectingAlert();
          clearSkip();
        }
        liveDevice = "";
        armed = saveMarker("A");
        firstConnection = false;
      }
      if (
        payload.state === true &&
        ((typeof payload.serialId === "string" && payload.serialId && payload.serialId.length <= 256) ||
          (typeof payload.btMacAddress === "string" &&
            /^(?:[\da-f]{2}:){5}[\da-f]{2}$/i.test(payload.btMacAddress)))
      ) {
        var deviceKey = (payload.serialId || "") + "/" + (payload.btMacAddress || "");
        if (liveDevice === deviceKey) {
          return;
        }
        stop();
        clearConnectingAlert();
        liveDevice = deviceKey;
        var wasArmed = armed;
        var now = Date.now();
        var skipped = !!(skipConnectUntil && now < skipConnectUntil && skipConnectUntil - now <= 60000);
        skipConnectUntil = 0;
        if (skipped) {
          /* Cap an active reclaim window to 6 s post-connect (never resurrect an
           * already expired, exhausted, or cleared reclaimUntil). Bounded
           * trade-off: physical long-press Home directly into CarPlayUI without
           * SelectCarPlay is reclaimed until this 6 s / 3 s window expires. */
          if (reclaimUntil > now + 6000) {
            reclaimUntil = now + 6000;
          }
        } else {
          clearReclaim();
        }
        armed = false;
        if (saveMarker("C") && wasArmed && !skipped && (!firstConnection || !inputCount)) {
          var tmplt = fw._currTmpltInstance;
          edge = msg._cp;
          edge.origin = api.copy(tmplt && tmplt.contextInfo);
          ttlTimer = setTimeout(stop, Math.max(0, edge.end - now));
        }
        firstConnection = false;
      }
    }
    tapMessage(msg);
  }

  function tapMessage(msg) {
    if (api.signal) {
      api.signal(msg);
    } else if (
      msg._cp.ctx ||
      /^(vuiState|TimedSbn_CarplayConnected|SendCPSessionState|StatusMenu.*CarPlay.*|StatusPhoneCall|(Active|Conference)CallInfo|BTMultipleCallCP|NoCallState|.*Siri.*|TimedSBN_(VRLoading|VoiceNotSupported))$/.test(msg.msgId)
    ) {
      if (api.early.length < 32) {
        api.early.push(msg);
      } else {
        api.busy |= 8;
      }
    }
  }

  wrap(
    Websockets.prototype,
    "_doRouteMmuiMsg",
    function (text) {
      if (typeof text !== "string") {
        focusTrusted = false;
        focusList = null;
      }
      batchState = {t: Date.now(), k: inputCount, len: this._preInitGuiMsgQueue.length};
    },
    function () {
      var list = this._preInitGuiMsgQueue;
      if (batchState) {
        for (var i = batchState.len; i < list.length; i++) {
          noteMessage(list[i]);
        }
        batchState = null;
      }
      schedulePump();
    }
  );

  wrap(fw, "routeMmuiMsg", noteMessage, schedulePump);

  wrap(fw, "_focusStackChange", null, function () {
    if (focusList === fw._focusStack) {
      focusTrusted = true;
    }
    var appId = fw._focusStack && fw._focusStack[0] && fw._focusStack[0].id;
    var appInst = appId && fw.getAppInstance(appId);
    if (!appId) {
      return;
    }
    var curObj = appInst && appInst._currentContext;
    var currentCtx = api.copy(curObj) || [appId, "", 0];
    api.focus = ++seqNum;
    if (String(currentCtx) !== String(lastFocusCtxt)) {
      var curSeq = curObj && curObj._cp ? curObj._cp.seq : 0;
      var curParams = curObj && curObj.params;
      var latest = lastAppCtxt[currentCtx[0]];
      if (latest && latest.ctxtId === currentCtx[1] && latest._cp && latest._cp.seq > curSeq) {
        curSeq = latest._cp.seq;
        curParams = latest.params;
      }
      observeContext(currentCtx[0], currentCtx[1], curParams, true, curSeq);
      tapMessage({msgType: "ctxtChg", _cp: {seq: seqNum, ctx: currentCtx, focus: 1}});
    }
    lastFocusCtxt = currentCtx;
    schedulePump();
  });

  if (typeof fw.sendEventToMmui === "function") {
    wrap(fw, "sendEventToMmui", function (uiaId, eventId) {
      if (connectingAlert && uiaId === "common" && eventId === "Global.IntentHome") {
        suppressPendingConnect();
      } else if (
        (uiaId === "system" && eventId === "SelectCarPlay") ||
        (uiaId === "carplay" && typeof eventId === "string" && eventId && eventId.indexOf("Global.") !== 0)
      ) {
        clearSkip();
      }
    });
  }

  wrap(fw, "_handleMessage", null, function (id, msg) {
    noteMessage(msg);
    msg._cp.delivered = true;
    if (
      msg.msgType === "ctxtChg" &&
      !msg._cp.obs &&
      msg.ctxtId !== "Idle" &&
      (msg.uiaId === fw.getCurrentApp() || (focusList && focusList[0] && focusList[0].id === msg.uiaId))
    ) {
      msg._cp.obs = true;
      observeContext(msg.uiaId, msg.ctxtId, msg.params, false, msg._cp.seq);
    }
    schedulePump();
  });

  function onUserAction(ev) {
    if (reclaiming) {
      return;
    }
    if (!api.agree || !api.agree(ev)) {
      inputCount++;
      stop();
    }
  }

  api.user = onUserAction;
  ["mousedown", "mouseup", "keydown"].forEach(function (eventName) {
    document.addEventListener(eventName, onUserAction, true);
  });

  wrap(fw, "_multicontrollerEventHandler", function (ev) {
    if (!/^(touch|controller)Active$/.test(ev)) {
      onUserAction(ev);
    }
  });

  function pump() {
    if (edge && api.run) {
      api.run(edge, inputCount, focusTrusted, focusList, lastForegroundCtxt);
    }
  }

  api.edge = function () {
    return edge;
  };

  return api;
}(framework, window));
