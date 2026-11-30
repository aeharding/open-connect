/* SPDX-License-Identifier: AGPL-3.0-or-later */
(function (fw, applied) {
  "use strict";
  var initialize = fw._initApp;
  var hidden = "," + applied[1] + ",";

  function invisible() {
    return false;
  }

  function keepHidden() {}

  /* OPEN_CONNECT_AA_BEGIN */
  function disableAndroidAuto(app) {
    var rows = app._masterEntertainmentDataList.items;
    var stale = false;
    var wcp = false;
    var i;

    function guard(methodName, eventName) {
      var orig = app[methodName];
      if (typeof orig !== "function") {
        return;
      }
      function wrapped(msg) {
        var payload = msg && msg.params && msg.params.payload;
        if (
          payload &&
          (payload.appName === "androidauto" ||
            (payload.statusMenu && payload.statusMenu.appName === "androidauto"))
        ) {
          return;
        }
        return orig.apply(this, arguments);
      }
      app[methodName] = wrapped;
      app._messageTable[eventName] = wrapped.bind(app);
    }

    if (hidden.indexOf(",androidauto,") === -1) {
      return;
    }
    for (i = 0; i < rows.length; i++) {
      if (rows[i].appData.appName === "androidauto") {
        stale = rows[i].appData.isVisible;
        rows[i].disabled = true;
      }
      if (rows[i].text1Id === "USB1CarPlay") {
        wcp = rows[i].appData.isVisible;
      }
    }
    if (stale && !wcp && rows[app._USB1EntIndex]) {
      rows[app._USB1EntIndex].appData.isVisible = true;
    }
    guard("_StatusMenuVisibleAndroidAutoMsgHandler", "StatusMenuVisibleAndroidAuto");
    guard("_StatusMenuVisibleMsgHandler", "StatusMenuVisible");
    guard("_StatusMenuMsgHandler", "StatusMenu");
  }
  /* OPEN_CONNECT_AA_END */

  /* OPEN_CONNECT_SO_BEGIN */
  function reorderSources(app) {
    var original = app._buildEntertainmentDataList;
    if (typeof original !== "function") {
      return;
    }
    var rank = {
      CarPlayWifi: 1,
      CarPlay: 2,
      AndroidAuto: 3,
      USB_A: 4,
      USB_B: 5,
      BTAudio: 6
    };
    app._buildEntertainmentDataList = function () {
      var list = original.apply(this, arguments);
      var items, head, tail, i, itemRank;
      if (!list || !list.items || list.items.length < 2) {
        return list;
      }
      items = list.items;
      head = [];
      tail = [];
      for (i = 0; i < items.length; i++) {
        itemRank = items[i] && items[i].appData && rank[items[i].appData.audioSourceId];
        if (itemRank) {
          head.push({rank: itemRank, index: i, item: items[i]});
        } else {
          tail.push(items[i]);
        }
      }
      head.sort(function (a, b) {
        return a.rank - b.rank || a.index - b.index;
      });
      list.items = head
        .map(function (entry) {
          return entry.item;
        })
        .concat(tail);
      list.itemCount = list.items.length;
      return list;
    };
  }
  /* OPEN_CONNECT_SO_END */

  /* OPEN_CONNECT_NAV_BEGIN */
  function installNav() {
    var instantiate = fw.instantiateControl;
    if (typeof instantiate !== "function") {
      return;
    }

    function wrapMainMenu(Ctor) {
      if (!Ctor || !Ctor.prototype || typeof Ctor.prototype._offsetFocus !== "function" || Ctor.prototype._ocMenuLoop) {
        return;
      }
      Ctor.prototype._ocMenuLoop = true;
      Ctor.prototype._offsetFocus = function (dir) {
        var cur = this._getFocus();
        var next;
        if (typeof cur !== "number" || typeof dir !== "number") {
          return;
        }
        next = cur + dir;
        if (next < 0) {
          next = 4;
        } else if (next > 4) {
          next = 0;
        }
        if (next !== cur) {
          this._setFocus(next);
          this._setHighlight(next);
        }
      };
    }

    function wrapList(Ctor) {
      if (!Ctor || !Ctor.prototype || Ctor.prototype._ocListLoop) {
        return;
      }
      var cw = Ctor.prototype._handleMCCW;
      var ccw = Ctor.prototype._handleMCCCW;
      if (
        typeof cw !== "function" ||
        typeof ccw !== "function" ||
        typeof Ctor.prototype._getFocussedIndex !== "function" ||
        typeof Ctor.prototype._showFocus !== "function"
      ) {
        return;
      }
      Ctor.prototype._ocListLoop = true;

      function step(ctrl, dir, orig, args) {
        var dl = ctrl.dataList;
        var count, cur, j, target, item;
        if (
          !ctrl._inLetterIndexMulticontroller &&
          !ctrl._inListReorder &&
          ctrl._hasFocus &&
          ctrl._inputMode === "controller" &&
          ctrl.hasDataList &&
          ctrl.hasDataList() &&
          (!ctrl.properties || ctrl.properties.scrollingDuringLoading || !ctrl._inLoading) &&
          dl &&
          dl.itemCountKnown &&
          dl.items &&
          (count = dl.itemCount) > 1 &&
          dl.items.length >= count
        ) {
          cur = ctrl._getFocussedIndex();
          if (typeof cur === "number" && cur >= 0 && cur < count) {
            for (j = cur + dir; j >= 0 && j < count; j += dir) {
              item = dl.items[j];
              if (!item || item.itemStyle === "empty" || !item.disabled) {
                return orig.apply(ctrl, args);
              }
            }
            for (target = dir > 0 ? 0 : count - 1; target !== cur; target += dir) {
              item = dl.items[target];
              if (!item || item.itemStyle === "empty") {
                return orig.apply(ctrl, args);
              }
              if (!item.disabled) {
                ctrl._showFocus(target);
                return "consumed";
              }
            }
          }
        }
        return orig.apply(ctrl, args);
      }

      Ctor.prototype._handleMCCW = function () {
        return step(this, 1, cw, arguments);
      };
      Ctor.prototype._handleMCCCW = function () {
        return step(this, -1, ccw, arguments);
      };
    }

    fw.instantiateControl = function (uiaId, parentDiv, name, properties) {
      var ctrl = instantiate.apply(this, arguments);
      if (ctrl) {
        if (applied[3] && name === "MainMenuCtrl") {
          wrapMainMenu(ctrl.constructor);
        }
        if (name === "List2Ctrl") {
          if (applied[3]) {
            wrapList(ctrl.constructor);
          }
          if (
            applied[4] &&
            ctrl.properties &&
            ctrl.properties.autoscrollTier1Timeout === 1500 &&
            (!properties || properties.autoscrollTier1Timeout === undefined)
          ) {
            ctrl.properties.autoscrollTier1Timeout = 1000;
          }
        }
      }
      return ctrl;
    };
  }
  /* OPEN_CONNECT_NAV_END */

  function conceal(rows) {
    var i, data;
    if (!applied[1]) {
      return;
    }
    for (i = 0; i < rows.length; i++) {
      data = rows[i].appData;
      if (data && data.appName && hidden.indexOf("," + data.appName + ",") !== -1) {
        Object.defineProperty(data, "isVisible", {
          enumerable: true,
          get: invisible,
          set: keepHidden
        });
      }
    }
  }

  function introEntry() {
    var app = this;
    if (app._openConnectIntroCleanup) {
      app._openConnectIntroCleanup();
    }
    var orig = fw._templateTransitionCompleteCallback;
    var active = true;
    var own = Object.prototype.hasOwnProperty.call(fw, "_templateTransitionCompleteCallback");

    function stop() {
      active = false;
      if (fw._templateTransitionCompleteCallback === complete) {
        if (own) {
          fw._templateTransitionCompleteCallback = orig;
        } else {
          delete fw._templateTransitionCompleteCallback;
        }
      }
      if (app._openConnectIntroCleanup === stop) {
        delete app._openConnectIntroCleanup;
      }
    }

    function complete() {
      var incoming = fw._currTmpltInstance;
      var changing = fw._frameworkState === fw._FWK_STATE_TMPLT_CHANGE;
      var res = orig.apply(this, arguments);
      if (!active || !changing || !incoming || !incoming.contextInfo) {
        return res;
      }
      var info = incoming.contextInfo;
      if (info.uiaId === "system" && (info.ctxtId === "IntroAnimation" || info.ctxtId === "QuickStartLoop")) {
        return res;
      }
      stop();
      if (info.uiaId !== "system" || info.ctxtId !== "Disclaimer") {
        fw.sendEventToMmui("system", "DisposeIntroVideo");
        fw.sendEventToMmui("system", "NotifyDisclaimerEnd");
      }
      return res;
    }

    app._openConnectIntroCleanup = stop;
    fw._templateTransitionCompleteCallback = complete;
  }

  function skipApp(app, id, contexts, callbackName, eventName) {
    var table = app && app._contextTable;
    var callback = app && app[callbackName];
    var timer = null;
    var lastSeq;
    var generation = 0;
    var i;
    if (!table || typeof callback !== "function") {
      return;
    }

    function stop() {
      generation++;
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    }

    function mark() {
      var ctx = app._currentContext;
      if (ctx && ctx.contextSeq !== undefined) {
        lastSeq = ctx.contextSeq;
      }
    }

    function hook(contextName) {
      var entry = table[contextName];
      var origDisplayed, origHidden, dialogProps, origSelect;
      if (!entry) {
        return;
      }
      origDisplayed = entry.displayedFunction;
      origHidden = entry.noLongerDisplayedFunction;
      dialogProps = entry.controlProperties && entry.controlProperties.Dialog3Ctrl;
      origSelect = dialogProps && dialogProps.defaultSelectCallback;
      if (typeof origSelect === "function") {
        dialogProps.defaultSelectCallback = function () {
          stop();
          mark();
          return origSelect.apply(this, arguments);
        };
      }
      entry.displayedFunction = function () {
        var ctx, seq, gen, result;
        if (typeof origDisplayed === "function") {
          result = origDisplayed.apply(app, arguments);
        }
        stop();
        ctx = app._currentContext;
        seq = ctx ? ctx.contextSeq : undefined;
        if (!ctx || ctx.ctxtId !== contextName || (seq !== undefined && seq === lastSeq)) {
          return result;
        }
        gen = ++generation;
        timer = setTimeout(function () {
          var cur = app._currentContext;
          var focusStack = fw._focusStack;
          timer = null;
          if (gen !== generation || !cur || cur.ctxtId !== contextName || cur.contextSeq !== seq) {
            return;
          }
          if (fw._appInstances && fw._appInstances[id] !== app) {
            return;
          }
          if (typeof fw.getCurrentApp === "function" && fw.getCurrentApp() !== id) {
            return;
          }
          if (typeof fw.getCurrCtxtId === "function" && fw.getCurrCtxtId() !== contextName) {
            return;
          }
          if (focusStack && focusStack[0] && focusStack[0].id !== id) {
            return;
          }
          if (fw._FWK_STATE_IDLE !== undefined && fw._frameworkState !== fw._FWK_STATE_IDLE) {
            return;
          }
          if (seq !== undefined) {
            lastSeq = seq;
          }
          callback.call(app, null, eventName, null);
        }, 0);
        return result;
      };
      entry.noLongerDisplayedFunction = function () {
        stop();
        if (typeof origHidden === "function") {
          return origHidden.apply(app, arguments);
        }
      };
    }

    for (i = 0; i < contexts.length; i++) {
      hook(contexts[i]);
    }
  }

  /* OPEN_CONNECT_SPEED_BEGIN */
  function unlockSpeed() {
    var commonLoaded = fw._commonFinishedLoading;

    function patchCommon(common) {
      if (!common) {
        return;
      }
      common._atSpeed = false;
      common._AtSpeedMsgHandler = keepHidden;
      if (common._messageTable) {
        delete common._messageTable["Global.AtSpeed"];
      }
    }

    if (fw.common) {
      patchCommon(fw.common);
    }
    if (typeof commonLoaded === "function") {
      fw._commonFinishedLoading = function () {
        var result = commonLoaded.apply(this, arguments);
        patchCommon(this.common);
        return result;
      };
    }
  }
  /* OPEN_CONNECT_SPEED_END */

  /* OPEN_CONNECT_WAA_BEGIN */
  function patchNetmgmt(app) {
    if (!app || app._ocWaaPatched) { return; }
    app._ocWaaPatched = true;
    function rewrite(list) {
      var items = list && list.items, i, hit = false;
      for (i = 0; items && i < items.length; i += 1) {
        if (items[i] && items[i].text1Id === "Apple-CarPlay") {
          delete items[i].text1Id;
          items[i].text1 = "CarPlay / Android Auto";
          hit = true;
        }
      }
      return hit;
    }
    function wrap(name) {
      var orig = app[name];
      if (typeof orig !== "function") { return; }
      app[name] = function () {
        var r = orig.apply(this, arguments);
        var ctrl = this._currentContextTemplate && this._currentContextTemplate.netmgmtList2Ctrl;
        if (ctrl && rewrite(ctrl.dataList) && typeof ctrl.updateItems === "function") {
          ctrl.updateItems(0, ctrl.dataList.itemCount - 1);
        }
        return r;
      };
    }
    var tbl = app._contextTable;
    ["WifiMode2", "WifiMode3"].forEach(function (k) {
      var cp = tbl && tbl[k] && tbl[k].controlProperties;
      if (cp && cp.List2Ctrl) { rewrite(cp.List2Ctrl.dataList); }
    });
    wrap("_updateMode2");
    wrap("_updateMode3");
    if (typeof app._updateNetworkOptionsOffAPWiFiSwitch === "function") {
      var origSw = app._updateNetworkOptionsOffAPWiFiSwitch;
      app._updateNetworkOptionsOffAPWiFiSwitch = function () {
        var r = origSw.apply(this, arguments);
        var ctrl = this._currentContextTemplate && this._currentContextTemplate.netmgmtList2Ctrl;
        var row = ctrl && ctrl.dataList && ctrl.dataList.items && ctrl.dataList.items[0];
        if (row) {
          var chg = false;
          if (row.label1Id === "AppleCarPlay") { delete row.label1Id; row.label1 = "CarPlay / AA"; chg = true; }
          else if (row.label1 === "CarPlay / AA") { delete row.label1; chg = true; }
          if (chg && typeof ctrl.updateItems === "function") { ctrl.updateItems(0, 0); }
        }
        return r;
      };
    }
  }
  function installWaa() {
    fw._ocAaWireless = 1;
    if (fw._appInstances && fw._appInstances.netmgmt) { patchNetmgmt(fw._appInstances.netmgmt); }
  }
  /* OPEN_CONNECT_WAA_END */

  if (applied[3] || applied[4]) { installNav(); } /* OPEN_CONNECT_NAV_CALL */
  if (applied[5]) { unlockSpeed(); } /* OPEN_CONNECT_SPEED_CALL */
  installWaa(); /* OPEN_CONNECT_WAA_CALL */
  fw._initApp = function (id) {
    var result = initialize.apply(this, arguments);
    var app;
    if (id === "system") {
      app = this._appInstances[id];
      disableAndroidAuto(app); /* OPEN_CONNECT_AA_CALL */
      conceal(app._masterEntertainmentDataList.items);
      conceal(app._masterApplicationDataList.items);
      if (applied[2]) { reorderSources(app); } /* OPEN_CONNECT_SO_CALL */
      if (applied[0]) {
        app._contextTable.IntroAnimation.contextInFunction = introEntry.bind(app);
        skipApp(app, id, ["Disclaimer"], "_selectCallbackDisclaimer", "Global.Yes");
      }
    }
    if (id === "netmgmt") { patchNetmgmt(this._appInstances[id]); } /* OPEN_CONNECT_WAA_CALL */
    return result;
  };
}(framework, [/*OPEN_CONNECT_APPLIED*/]));
