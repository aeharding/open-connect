/* SPDX-License-Identifier: AGPL-3.0-or-later */
var OpenConnectSettings = (function () {
  "use strict";
  var active = false;
  var waiting = null;
  var session = null;
  var aaStatusListener = null;
  var aaCachedState = null;
  var dialogs = OpenConnectInstaller;

  var entries = [
    {key: "touch", title: "Touchscreen", choices: ["Factory behavior", "Always enabled", "Always disabled", "Always enabled (menus & nav)"]},
    {key: "warning", title: "Startup disclaimer", choices: ["Show", "Skip"]},
    {key: "carplayAutoshow", title: "Show CarPlay on connection", choices: ["Factory behavior", "Automatically show"]},
    {key: "sourceOrder", title: "Source order", choices: ["Factory order", "Phone & media first"]},
    {key: "preferWireless", title: "USB phone projection", choices: ["Wired priority", "Prefer wireless", "Wireless only"]},
    {key: "aaDensity", title: "Display density", choices: ["Factory (141 DPI)", "Compact (120 DPI)", "Extra compact (110 DPI)"]}
  ];

  var own = Object.prototype.hasOwnProperty;
  var optKeys = ["aaDensity", "aaTouch", "aaWireless", "carplayAutoshow", "carplayEnhanced", "carplayHd", "sourceOrder", "menuLoop", "holdScroll", "hudNav", "preferWireless"];
  var verRE = /^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/;

  function isBit(value) {
    return value === 0 || value === 1;
  }

  function isUsbPolicy(value) {
    return isBit(value) || value === 2;
  }

  function isAaDensity(value) {
    return isBit(value) || value === 2;
  }

  function has(obj, key) {
    return obj[key] !== undefined;
  }

  function isFn(fn) {
    return typeof fn === "function";
  }

  function optBit(value) {
    return value === undefined || isBit(value);
  }

  function validServices(rows) {
    if (rows === undefined) {
      return true;
    }
    if (!Array.isArray(rows) || rows.length < 1 || rows.length > 16) {
      return false;
    }
    var prev = "";
    return rows.every(function (row) {
      if (
        !row ||
        !/^[a-z][a-z0-9-]{0,31}$/.test(row.id) ||
        row.id <= prev ||
        /^(aa-(?:density|touch|wireless)|hud-nav|prefer-wireless|touch|warning|base|wireless|uart|ssh|carplay-(?:autoshow|enhanced|hd)|source-order|menu-loop|hold-scroll)$/.test(row.id) ||
        !isBit(row.saved) ||
        (row.current !== null && !isBit(row.current))
      ) {
        return false;
      }
      prev = row.id;
      return ["label", "enable", "disable"].every(function (field) {
        return (
          typeof row[field] === "string" &&
          row[field].length > 0 &&
          row[field].length <= (field === "label" ? 64 : 256) &&
          !/[\x00-\x1f\x7f]/.test(row[field])
        );
      });
    });
  }

  function bitPair(status, key) {
    return !has(status, key) || (isBit(status[key]) && isBit(status[key + "Current"]));
  }

  function usbPolicyPair(status, key) {
    return !has(status, key) || (isUsbPolicy(status[key]) && isUsbPolicy(status[key + "Current"]));
  }

  function aaDensityPair(status, key) {
    return !has(status, key) || (isAaDensity(status[key]) && isAaDensity(status[key + "Current"]));
  }

  function valid(values) {
    return (
      values &&
      validServices(values.services) &&
      (isBit(values.touch) || values.touch === 2 || values.touch === 3) &&
      isBit(values.warning) &&
      optBit(values.pandora) &&
      optBit(values.base) &&
      optKeys.every(function (key) {
        return key === "preferWireless"
          ? usbPolicyPair(values, key)
          : key === "aaDensity"
            ? aaDensityPair(values, key)
            : bitPair(values, key);
      }) &&
      optBit(values.wireless) &&
      (!has(values, "wirelessFactory") || typeof values.wirelessFactory === "boolean")
    );
  }

  function validStatus(status) {
    return (
      status &&
      status.ok === true &&
      valid(status) &&
      /^(?:-|[a-f0-9]{32}|[a-f0-9]{64})$/.test(status.revision) &&
      ["installed", "retained", "conflict", "restart", "pending"].every(function (key) {
        return typeof status[key] === "boolean";
      }) &&
      (!has(status, "wireless") || isBit(status.wirelessCurrent)) &&
      (!has(status, "developer") ||
        (typeof status.developer === "boolean" &&
          isBit(status.uart) &&
          isBit(status.ssh) &&
          isBit(status.uartCurrent) &&
          isBit(status.sshCurrent) &&
          /^(?:-|[a-f0-9]{64})$/.test(status.key) &&
          /^(?:-|[a-f0-9:]{47})$/.test(status.fingerprint))) &&
      verRE.test(status.version) &&
      (!has(status, "installedVersion") || status.installedVersion === "-" || verRE.test(status.installedVersion))
    );
  }

  function findService(values, key) {
    var rows = values && values.services;
    var i;
    for (i = 0; rows && i < rows.length; i++) {
      if (rows[i].id === key) {
        return rows[i];
      }
    }
    return null;
  }

  function readPref(values, key) {
    var row = findService(values, key);
    return row ? row.saved : values[key];
  }

  function toggleItem(label, on, key) {
    return {
      text1: label,
      itemStyle: "styleOnOff",
      value: on ? 1 : 2,
      hasCaret: false,
      appData: key
    };
  }

  function slide(fromTmplt, toTmplt, back, done, display, parent) {
    var fromEl = fromTmplt.divElt;
    var toEl = toTmplt.divElt;
    var timer;
    var finished = false;
    var prefix = "Transitions_";
    var suffix = "TmpltWithStatusLeftBtn_0_400";
    var initClass = prefix + "Init_Offscreen" + (back ? "Left" : "Right");
    var outClass = prefix + "slideOut" + (back ? "Right" : "Left") + suffix;
    var inClass = prefix + "slideIn" + (back ? "Left" : "Right") + suffix;

    function finish(ev) {
      if (finished || (ev && ev !== true && ev.target !== toEl)) {
        return;
      }
      finished = true;
      clearTimeout(timer);
      toEl.removeEventListener("animationend", finish, false);
      fromEl.classList.remove(outClass);
      toEl.classList.remove(inClass);
      toEl.classList.remove(initClass);
      if (toTmplt.endTransitionTo) {
        toTmplt.endTransitionTo();
      }
      done(ev === true);
    }

    toEl.addEventListener("animationend", finish, false);
    toEl.classList.add(initClass);
    parent.appendChild(toEl);
    if (display !== undefined) {
      toEl.style.display = display;
    }
    if (fromTmplt.startTransitionFrom) {
      fromTmplt.startTransitionFrom();
    }
    fromEl.classList.add(outClass);
    toEl.classList.add(inClass);
    timer = setTimeout(finish, 900);
    return finish;
  }

  function replace(obj, key, fn) {
    var prev = obj[key];
    var isOwn = own.call(obj, key);
    obj[key] = fn;
    return function () {
      if (obj[key] !== fn) {
        return;
      }
      if (isOwn) {
        obj[key] = prev;
      } else {
        delete obj[key];
      }
    };
  }

  function settingsApp(id) {
    return /^(sys|veh|audio)settings$/.test(id);
  }

  function voiceActive(fw) {
    var common = fw.common;
    return (
      common._vuiHelpDialog ||
      common._vuiExamplesDialog ||
      /^(Playing Prompt|Listening|Processing|Playing Terminating Prompt)$/.test(common._cachedVuiState)
    );
  }

  function discardTmplt(t) {
    if (t) {
      t.cleanUp();
      if (t.divElt.parentNode) {
        t.divElt.parentNode.removeChild(t.divElt);
      }
    }
  }

  function msgOk(fw, title, text, done) {
    return dialogs.message(fw, title, text, {button1: {label: "OK", appData: "done"}}, done);
  }

  function msgAsk(fw, title, text, label, actionData, done, initialFocus) {
    return dialogs.message(
      fw,
      title,
      text,
      {button1: {label: "Cancel", appData: "cancel"}, button2: {label: label, appData: actionData}},
      done,
      initialFocus
    );
  }

  function inTab(fw) {
    return (
      settingsApp(fw.getCurrentApp()) &&
      /Tab$/.test(fw.getCurrCtxtId()) &&
      fw._frameworkState === fw._FWK_STATE_IDLE &&
      !voiceActive(fw) &&
      !dialogs.foreign(fw)
    );
  }

  function preferences(store) {
    function readStore() {
      try {
        return store.read();
      } catch (e) {
        return null;
      }
    }

    var saved = readStore();
    var keys = Object.keys;
    if (!valid(saved) || saved.pending || saved.conflict) {
      return null;
    }
    if (session && session.owner === store) {
      return session;
    }

    var wanted = {};
    var busy = false;
    var queuedFn = null;
    var queueDrop = false;
    var prefs = {owner: store, failure: null, changed: null};

    function setPending(value) {
      return !store.pending || store.pending(value);
    }

    function differs(values, key) {
      var curKey = key + "Current";
      return has(saved, curKey) && values[key] !== saved[curKey];
    }

    function needsRestart(values) {
      if (!has(saved, "touchCurrent")) {
        return !!(
          saved.restart ||
          keys(wanted).some(function (key) {
            return readPref(saved, key) !== wanted[key];
          })
        );
      }
      if (
        saved.restartFixed ||
        values.touch !== saved.touchCurrent ||
        differs(values, "warning") ||
        (has(values, "base") && differs(values, "base")) ||
        (has(values, "wireless") && !values.wirelessFactory && differs(values, "wireless")) ||
        optKeys.some(function (key) {
          return has(values, key) && differs(values, key);
        }) ||
        (values.developer && (differs(values, "uart") || differs(values, "ssh")))
      ) {
        return true;
      }
      return !!(
        values.services &&
        values.services.some(function (row) {
          return row.current !== null && row.saved !== row.current;
        })
      );
    }

    prefs.values = function () {
      if (!busy && !keys(wanted).length) {
        var current = readStore();
        if (!valid(current)) {
          return null;
        }
        saved = current;
      }
      var result = {};
      keys(saved).forEach(function (key) {
        result[key] = own.call(wanted, key) ? wanted[key] : saved[key];
      });
      if (saved.services) {
        result.services = saved.services.map(function (row) {
          return {
            id: row.id,
            label: row.label,
            saved: own.call(wanted, row.id) ? wanted[row.id] : row.saved,
            current: row.current,
            enable: row.enable,
            disable: row.disable
          };
        });
      }
      result.restart = needsRestart(result);
      return result;
    };

    function drain(ok) {
      var next = queuedFn;
      queuedFn = null;
      queueDrop = false;
      if (next) {
        next(ok);
      }
    }

    function flush() {
      var pendingKeys = keys(wanted);
      if (busy) {
        return;
      }
      if (!pendingKeys.length) {
        setPending(false);
        drain(!prefs.failure);
        return;
      }
      var key = pendingKeys[0];
      var requested = wanted[key];
      if (readPref(saved, key) === requested) {
        delete wanted[key];
        flush();
        if (prefs.changed) {
          prefs.changed(false);
        }
        return;
      }
      busy = true;
      var answered = false;

      function onWrite(actual, outcome) {
        if (answered) {
          return;
        }
        answered = true;
        busy = false;
        if (outcome === "restart") {
          wanted = {};
        } else if (!valid(actual)) {
          actual = readStore();
        }
        if (valid(actual)) {
          saved = actual;
        }
        var reconciled = outcome === "reconciled";
        var failed = (!!outcome && !reconciled) || !valid(actual) || readPref(actual, key) !== requested;
        if (failed) {
          wanted = {};
          prefs.failure = outcome === "restart" ? "restart" : key;
          setPending(false);
          if (prefs.changed) {
            prefs.changed(true);
          }
          drain(false);
          return;
        }
        if (reconciled && queueDrop) {
          drain(false);
        }
        if (wanted[key] === requested) {
          delete wanted[key];
        }
        flush();
        if (prefs.changed) {
          prefs.changed(reconciled ? "sync" : false);
        }
      }

      try {
        var wireKey = key.replace(/[A-Z]/g, function (ch) {
          return "-" + ch.toLowerCase();
        });
        store.write(wireKey, readPref(saved, key), requested, onWrite);
      } catch (e) {
        onWrite(null);
      }
    }

    prefs.pending = function () {
      return busy || keys(wanted).length > 0;
    };

    prefs.select = function (key, value) {
      if (!setPending(true)) {
        if (prefs.revert) {
          prefs.revert();
        }
        return;
      }
      prefs.failure = null;
      wanted[key] = value;
      if (prefs.changed) {
        prefs.changed(false);
      }
      flush();
    };

    prefs.queue = function (fn, drop) {
      if (drop) {
        wanted = {};
      }
      if (!prefs.pending()) {
        fn(!prefs.failure);
        return;
      }
      queuedFn = fn;
      queueDrop = !!drop;
      flush();
    };

    prefs.cancelQueue = function () {
      queuedFn = null;
      queueDrop = false;
    };

    prefs.task = function (call, done) {
      if (prefs.pending() || !isFn(call) || !setPending(true)) {
        done(null);
        return;
      }
      busy = true;
      var answered = false;

      function onTask(actual, failure) {
        if (answered) {
          return;
        }
        answered = true;
        busy = false;
        var reconciled = failure === "reconciled";
        var ok = valid(actual) && (!failure || reconciled);
        if (valid(actual)) {
          saved = actual;
        }
        if (!ok) {
          wanted = {};
          setPending(false);
          if (failure === "restart") {
            prefs.failure = failure;
            if (prefs.changed) {
              prefs.changed(true);
            }
            drain(false);
          } else {
            drain(false);
            if (!done(null, failure) && prefs.changed) {
              prefs.changed("sync");
            }
          }
          return;
        }
        if (reconciled && queueDrop) {
          drain(false);
        }
        if (!done(actual) && prefs.changed) {
          prefs.changed("sync");
        }
        flush();
      }

      try {
        call.call(store, onTask);
      } catch (e) {
        onTask(null);
      }
    };

    return (session = prefs);
  }

  function open(fw, store) {
    var host = fw._currTmpltInstance;
    if (active || !inTab(fw) || !host || !host.list2Ctrl) {
      return false;
    }
    var prefs = preferences(store);
    if (!prefs) {
      return false;
    }

    var page;
    var choice;
    var entryParent = null;
    var dismiss = null;
    var wait = null;
    var moving = null;
    var closed = false;
    var leaving = false;
    var needsSync = false;
    var undo = [];
    var parent = host.divElt.parentNode;
    var oldDisplay = host.divElt.style.display;
    var tab = fw.getCurrCtxtId();

    function okMsg(title, text, done) { return msgOk(fw, title, text, done); }

    function current() {
      return !closed && !leaving && fw._currTmpltInstance === host && inTab(fw) && fw.getCurrCtxtId() === tab;
    }

    function endWait(target) {
      if (target && wait !== target) {
        return;
      }
      target = wait;
      wait = null;
      if (target) {
        target.close();
      }
    }

    var discard = discardTmplt;

    function close() {
      if (closed) {
        return;
      }
      closed = true;
      prefs.cancelQueue();
      if (moving) {
        moving(true);
      }
      endWait();
      if (dismiss) {
        dismiss();
      }
      prefs.changed = prefs.revert = null;
      while (undo.length) {
        undo.pop()();
      }
      discard(page);
      host.divElt.style.display = oldDisplay;
      if (fw.common._openConnectPage === close) {
        delete fw.common._openConnectPage;
      }
      active = false;
    }

    function ask(title, text, confirmLabel, actionData, done) {
      return msgAsk(fw, title, text, confirmLabel, actionData, done);
    }

    function render(index, focus, back) {
      if (moving) {
        moving(true);
      }
      needsSync = false;
      var values = prefs.failure ? null : prefs.values();
      if (!values) {
        index = "unknown";
        focus = 0;
      }
      var rows = [];
      var title = "Open Connect";
      var i;
      var row;

      function addAction(label, appData, caret, disabled) {
        rows.push({
          text1: label,
          itemStyle: "style01",
          hasCaret: !!caret,
          appData: appData,
          disabled: !!disabled
        });
      }

      function addToggle(label, key, disabled) {
        if (has(values, key)) {
          var itemRow = toggleItem(label, values[key], key);
          if (disabled) {
            itemRow.disabled = true;
          }
          rows.push(itemRow);
        }
      }

      function addEntry(entryIndex, disabled) {
        var entry = entries[entryIndex];
        if (has(values, entry.key)) {
          var summary =
            entryIndex === 0 && values.touch === 3
              ? "Unrestricted"
              : entryIndex === 2
                ? ["Factory", "Auto"][values.carplayAutoshow]
                : entryIndex === 3
                  ? ["Factory", "Phone first"][values.sourceOrder]
                  : entryIndex === 4
                    ? ["Wired", "Wireless", "Wireless only"][values.preferWireless]
                    : entryIndex === 5
                      ? ["Factory", "120 DPI", "110 DPI"][values.aaDensity]
                      : entry.choices[values[entry.key]];
          var itemRow = {
            text1: entry.title,
            label1: summary,
            itemStyle: "style06",
            labelWidth: entryIndex === 0 || entryIndex === 4 ? "wide" : "normal",
            hasCaret: true,
            appData: entryIndex
          };
          if (disabled) {
            itemRow.disabled = true;
          }
          rows.push(itemRow);
        }
      }

      function addIntegrations(forPhone) {
        if (values.services) {
          values.services.forEach(function (svc) {
            if ((svc.id === "android-auto") === forPhone) {
              var suffix =
                svc.current === null
                  ? " (startup unknown)"
                  : svc.current !== svc.saved
                    ? " (restart needed)"
                    : "";
              rows.push(toggleItem(svc.label + suffix, svc.saved, svc.id));
            }
          });
        } else if (!forPhone) {
          addToggle("Pandora", "pandora");
        }
      }

      if (index === null) {
        addEntry(0);
        addEntry(1);
        addToggle("Startup optimizations", "base");
        if (
          has(values, "wireless") ||
          has(values, "carplayAutoshow") ||
          has(values, "carplayEnhanced") ||
          has(values, "carplayHd") ||
          has(values, "hudNav") ||
          has(values, "preferWireless")
        ) {
          addAction("Apple CarPlay", "carplay", true);
        }
        if (
          findService(values, "android-auto") ||
          has(values, "aaWireless") ||
          has(values, "aaTouch") ||
          has(values, "aaDensity") ||
          has(values, "hudNav") ||
          has(values, "preferWireless")
        ) {
          addAction("Android Auto", "androidAuto", true);
        }
        if (values.services || has(values, "pandora") || has(values, "sourceOrder")) {
          addAction("Audio sources", "sources", true);
        }
        if (has(values, "menuLoop") || has(values, "holdScroll")) {
          addAction("Commander Dial", "dial", true);
        }
        if (isFn(store.exportPrefs) || isFn(store.importPrefs)) {
          addAction("Backup & restore", "backup", true);
        }
        if (values.developer) {
          addAction("Developer options", "developer", true);
        }
        addAction("Apply changes", "restart", false, !canRestart());
        addAction("Uninstall", "uninstall", false, !isFn(store.uninstall));
        addAction("About", "about");
      } else if (index === "carplay") {
        title = "Apple CarPlay";
        if (has(values, "wireless")) {
          rows.push({
            text1: "Wireless CarPlay" + (values.wirelessFactory ? " (factory enabled)" : ""),
            itemStyle: "styleOnOff",
            value: values.wirelessFactory || values.wireless ? 1 : 2,
            disabled: values.wirelessFactory === true,
            hasCaret: false,
            appData: "wireless"
          });
        }
        addEntry(4);
        addEntry(2);
        addToggle("Enhanced CarPlay", "carplayEnhanced");
        addToggle("High-resolution CarPlay", "carplayHd");
        addToggle("HUD navigation", "hudNav");
      } else if (index === "androidAuto") {
        title = "Android Auto";
        row = findService(values, "android-auto");
        var aaOff = !!(row && !row.saved);
        addIntegrations(true);
        addToggle("Wireless Android Auto", "aaWireless", aaOff);
        addEntry(4, aaOff);
        addToggle("Touchscreen", "aaTouch", aaOff);
        addEntry(5, aaOff);
        addToggle("HUD navigation", "hudNav", aaOff);
      } else if (index === "unknown") {
        title = prefs.failure === "restart" ? "Restart Mazda Connect" : "Change could not be confirmed";
        addAction("Return to Mazda Settings", 0);
      } else if (index === "sources") {
        title = "Audio sources";
        addEntry(3);
        addIntegrations(false);
      } else if (index === "dial") {
        title = "Commander Dial";
        addToggle("Wrap-around menus & lists", "menuLoop");
        addToggle("Faster hold-scroll", "holdScroll");
      } else if (index === "backup") {
        title = "Backup & restore";
        addAction("Export preferences", "exportPrefs", false, !isFn(store.exportPrefs));
        addAction("Import preferences", "importPrefs", false, !isFn(store.importPrefs));
      } else if (index === "developer") {
        title = "Developer options";
        rows.push(toggleItem("UART", values.uart, "uart"));
        row = toggleItem("SSH", values.ssh, "ssh");
        row.disabled = values.key === "-";
        rows.push(row);
        addAction("Import public key", "import", false, !isFn(store.importKey));
        addAction("Export diagnostic log", "exportDiag", false, !isFn(store.exportDiag));
      } else {
        row = entries[index];
        title = row.title;
        for (i = 0; i < row.choices.length; i++) {
          rows.push({
            text1: row.choices[i],
            image1: "radio",
            checked: i === values[row.key],
            itemStyle: "style03",
            hasCaret: false,
            appData: i
          });
        }
      }

      for (i = 0; i < rows.length; i++) {
        if (rows[i].appData === focus) {
          break;
        }
      }

      var listProps = {
        dataList: {itemCountKnown: true, itemCount: rows.length, items: rows},
        titleConfiguration: "listTitle",
        title: {text1: title, titleStyle: "style02"},
        smallItemText: true,
        focussedItem: i < rows.length ? i : 0,
        selectCallback: select
      };
      listProps[typeof index === "number" ? "checkMinChangeInterval" : "toggleMinChangeInterval"] = 0;

      var offscreen = fw._offscreenTemplateParent;
      var next = fw.instantiateTemplate("syssettings", offscreen || parent, "List2Tmplt", {List2Ctrl: listProps});
      if (!next) {
        return false;
      }

      var old = page || host;
      var animate = !!offscreen && (!page || choice !== index);
      page = next;
      choice = index;

      function focusPage() {
        next.handleControllerEvent("acceptFocusInit");
        next.handleControllerEvent(fw.multicontroller.getMode());
      }

      if (animate) {
        moving = slide(
          old,
          next,
          back,
          function (cancelled) {
            moving = null;
            if (old === host) {
              host.divElt.style.display = "none";
            } else {
              discard(old);
            }
            if (!cancelled && !closed && page === next) {
              focusPage();
            }
          },
          undefined,
          parent
        );
      } else {
        if (next.divElt.parentNode !== parent) {
          parent.appendChild(next.divElt);
        }
        if (old === host) {
          host.divElt.style.display = "none";
        } else {
          discard(old);
        }
        focusPage();
      }
      return true;
    }

    function canRestart() {
      var values = prefs.values();
      return values && values.restart === true && isFn(store.restart) && !(store.busy && store.busy() && !prefs.pending());
    }

    function showWait(title) {
      endWait();
      wait = dialogs.progress(fw, title, "Do not turn off the car.", function () {
        wait = null;
        prefs.cancelQueue();
        if (needsSync) {
          prefs.changed("sync");
        }
      });
      return wait;
    }

    function runAction(action) {
      if (action === "restart" && !canRestart()) {
        prefs.changed(false);
        return;
      }
      if (store[action](close)) {
        return;
      }
      dismiss = okMsg("Try again in a moment.", "Another action is finishing.", function (result) {
        dismiss = null;
        if (result !== "closed" && current()) {
          prefs.changed(false);
        }
      });
    }

    function maintain(action) {
      dismiss = null;
      if (!current() || (action !== "restart" && action !== "uninstall")) {
        return;
      }
      if (action === "restart" && !canRestart()) {
        prefs.changed(false);
        return;
      }
      if (!prefs.pending()) {
        runAction(action);
        return;
      }
      var handle = showWait(action === "restart" ? "Applying changes" : "Removing Open Connect");
      if (!handle) {
        return;
      }
      prefs.queue(function (ok) {
        if (!ok) {
          needsSync = false;
        }
        endWait(handle);
        if (ok && current()) {
          runAction(action);
        }
      }, action === "uninstall");
    }

    function confirmToggle(ownerPage, key, label, text, enabling, desired, actionData) {
      actionData = actionData || "apply";
      dismiss = ask((enabling ? "Enable " : "Disable ") + label + "?", text, enabling ? "Enable" : "Disable", actionData, function (result) {
        dismiss = null;
        if (result === actionData && current()) {
          prefs.select(key, desired);
        }
        if (result !== "closed" && current() && choice === ownerPage) {
          render(ownerPage, key);
        }
      });
    }

    function runUsbTask(ownerPage, key, call, promptTitle, promptText, confirmLabel, actionData, waitTitle, doneMessage) {
      dismiss = ask(promptTitle, promptText, confirmLabel, actionData, function (action) {
        dismiss = null;
        if (action !== actionData || !current()) {
          return;
        }
        var handle = showWait(waitTitle);
        if (!handle) {
          return;
        }
        prefs.queue(function (ok) {
          if (!ok || !current()) {
            if (!ok) {
              needsSync = false;
            }
            endWait(handle);
            return;
          }
          prefs.task(call, function (actual) {
            if (current() && choice === ownerPage && (!wait || wait === handle)) {
              needsSync = false;
            }
            endWait(handle);
            if (!current() || choice !== ownerPage || wait) {
              return false;
            }
            if (dismiss) {
              dismiss();
            }
            render(ownerPage, key);
            if (choice !== ownerPage) {
              return true;
            }
            var msg = doneMessage(actual);
            dismiss = okMsg(msg[0], msg[1], function () {
              dismiss = null;
            });
            return true;
          });
        });
      });
    }

    function select(control, item, params) {
      if (!current() || dismiss || wait || !page || control !== page.list2Ctrl) {
        return;
      }
      if (moving) {
        moving(false);
      }
      var toggleVal = params && params.additionalData;
      var values, enabling, desired, row, label, text;

      if (choice === null && /^(developer|carplay|androidAuto|sources|dial|backup)$/.test(item)) {
        render(item, 0);
        return;
      }
      if (
        (choice === "carplay" && (item === 2 || item === 4)) ||
        (choice === "androidAuto" && (item === 4 || item === 5)) ||
        (choice === "sources" && item === 3)
      ) {
        values = prefs.values();
        if (values) {
          if (choice === "androidAuto" && (item === 4 || item === 5)) {
            row = findService(values, "android-auto");
            if (row && !row.saved) {
              return;
            }
          }
          entryParent = choice;
          render(item, values[entries[item].key]);
        }
        return;
      }
      if (choice === "backup") {
        if (item === "exportPrefs" && isFn(store.exportPrefs)) {
          runUsbTask(
            "backup",
            item,
            store.exportPrefs,
            "Export preferences?",
            "Save your settings to open-connect.prefs on the USB drive.",
            "Export",
            "export",
            "Exporting preferences",
            function (actual) {
              return actual
                ? ["Preferences exported", "Saved to open-connect.prefs on the USB drive."]
                : ["Export failed", "Insert one FAT32 USB drive and try again."];
            }
          );
        } else if (item === "importPrefs" && isFn(store.importPrefs)) {
          runUsbTask(
            "backup",
            item,
            store.importPrefs,
            "Import preferences?",
            "Load settings from open-connect.prefs on the USB drive. Changes apply after restarting Mazda Connect.",
            "Import",
            "import",
            "Importing preferences",
            function (actual) {
              return actual
                ? [
                    "Preferences imported",
                    actual.restart ? "Changes apply after restarting Mazda Connect." : "Preferences already match."
                  ]
                : ["Import failed", "Use one FAT32 USB drive with a valid open-connect.prefs file."];
            }
          );
        }
        return;
      }

      if (
        choice === "carplay" ||
        choice === "androidAuto" ||
        choice === "sources" ||
        (choice === "dial" && (item === "menuLoop" || item === "holdScroll")) ||
        (choice === null && item === "base")
      ) {
        if (toggleVal !== 1 && toggleVal !== 2) {
          return;
        }
        enabling = toggleVal === 1;
        desired = enabling ? 1 : 0;
        values = prefs.values();
        if (!values) {
          render("unknown", 0);
          return;
        }
        if (item === "wireless") {
          if (values.wirelessFactory === true || !has(values, "wireless") || values.wireless === desired) {
            return;
          }
          label = "Wireless CarPlay";
          text = enabling
            ? "Changes apply after restarting Mazda Connect. Then select Apple CarPlay in Mazda's Wi-Fi settings and pair your iPhone over Bluetooth." +
              (values.base ? " Delays Mazda Navigation about 20 s." : "")
            : "Restores the original CarPlay behavior after restarting Mazda Connect.";
        } else if (item === "aaTouch" || item === "aaWireless") {
          row = findService(values, "android-auto");
          if ((row && !row.saved) || !has(values, item) || values[item] === desired) {
            return;
          }
          label = item === "aaTouch" ? "Android Auto touchscreen" : "Wireless Android Auto";
          text =
            item === "aaTouch"
              ? enabling
                ? "Enables tap, drag and pinch-to-zoom in Android Auto (follows Touchscreen mode). Applies after restarting Mazda Connect."
                : "Restores stock Commander-only Android Auto input after restarting Mazda Connect."
              : enabling
                ? "Enables Wireless Android Auto over Bluetooth and Wi-Fi after restarting Mazda Connect."
                : "Restores wired-only Android Auto after restarting Mazda Connect.";
        } else if (item === "hudNav") {
          if (!has(values, item) || values[item] === desired) {
            return;
          }
          if (choice === "androidAuto") {
            row = findService(values, "android-auto");
            if (row && !row.saved) {
              return;
            }
          }
          label = "HUD navigation";
          text = enabling
            ? "Shows CarPlay and Android Auto turn-by-turn directions on Mazda's HUD after restarting Mazda Connect."
            : "Stops sending CarPlay and Android Auto turn-by-turn directions to Mazda's HUD after restarting Mazda Connect.";
        } else if (item === "carplayEnhanced" || item === "carplayHd") {
          if (!has(values, item) || values[item] === desired) {
            return;
          }
          label = item === "carplayEnhanced" ? "Enhanced CarPlay" : "High-resolution CarPlay";
          text =
            item === "carplayEnhanced"
              ? enabling
                ? "Direct touch drag, pinch-to-zoom, and lower CPU use for wired and wireless CarPlay. Applies after restarting Mazda Connect."
                : "Restores stock CarPlay touch and service behavior after restarting Mazda Connect."
              : enabling
                ? "Renders CarPlay at 1024x608 for sharper scaling. Older iOS may show smaller UI. Applies after restarting Mazda Connect."
                : "Restores stock 800x480 CarPlay resolution after restarting Mazda Connect.";
        } else if (choice === "dial") {
          if (!has(values, item) || values[item] === desired) {
            return;
          }
          label = item === "menuLoop" ? "Wrap-around menus & lists" : "Faster hold-scroll";
          text =
            item === "menuLoop"
              ? enabling
                ? "Wraps Commander Dial focus across menu and list ends. Applies after restarting Mazda Connect."
                : "Restores factory stop-at-ends navigation after restarting Mazda Connect."
              : enabling
                ? "Starts list hold-scroll sooner (1.0 s instead of 1.5 s). Applies after restarting Mazda Connect."
                : "Restores the factory 1.5 s hold-scroll delay after restarting Mazda Connect.";
        } else {
          row = findService(values, item);
          if (item !== "base" && !row && !(item === "pandora" && !values.services)) {
            return;
          }
          if (readPref(values, item) === undefined || readPref(values, item) === desired) {
            return;
          }
          label = item === "base" ? "Startup optimizations" : row ? row.label : "Pandora";
          text =
            item === "base"
              ? enabling
                ? values.services
                  ? "Reduces background logging and unused services. Applies after restart."
                  : "Reduces native diagnostic logging. Applies after restart."
                : values.services
                  ? "Restores original logging and startup behavior after restarting Mazda Connect."
                  : "Restores original native logging after restarting Mazda Connect."
              : row
                ? enabling
                  ? row.enable
                  : row.disable
                : "Changes apply after restarting Mazda Connect.";
          if (item === "base" && enabling && values.wireless) {
            text += " Wireless CarPlay delays Mazda Navigation about 20 s.";
          }
        }
        confirmToggle(choice, item, label, text, enabling, desired);
        return;
      }

      if (choice === "developer") {
        if ((item === "uart" || item === "ssh") && (toggleVal === 1 || toggleVal === 2)) {
          values = prefs.values();
          if (!values) {
            render("unknown", 0);
            return;
          }
          if (item === "ssh" && values.key === "-") {
            return;
          }
          if (toggleVal === 1 && values[item] === 0) {
            confirmToggle(
              "developer",
              item,
              item === "uart" ? "UART" : "SSH",
              item === "uart"
                ? "Passwordless root access over UART. Changes apply after restart."
                : "Changes apply after restarting Mazda Connect.",
              true,
              1,
              "enable"
            );
            return;
          }
          prefs.select(item, toggleVal === 1 ? 1 : 0);
        } else if (item === "import" && isFn(store.importKey)) {
          runUsbTask(
            "developer",
            "import",
            store.importKey,
            "Import public key?",
            "Put open-connect.pub on the USB drive. RSA and ECDSA public keys are supported. The imported key will be replaced.",
            "Import",
            "import",
            "Importing public key",
            function (actual) {
              return actual
                ? [
                    "Public key imported",
                    "Fingerprint (MD5):\n" +
                      actual.fingerprint.slice(0, 23) +
                      "\n" +
                      actual.fingerprint.slice(24) +
                      "\nEnable SSH when ready."
                  ]
                : [
                    "Key could not be imported",
                    "Use one USB drive with open-connect.pub: an RSA key of at least 2048 bits or an ECDSA public key. Private keys and Ed25519 are not supported."
                  ];
            }
          );
        } else if (item === "exportDiag" && isFn(store.exportDiag)) {
          runUsbTask(
            "developer",
            "exportDiag",
            store.exportDiag,
            "Export diagnostic log?",
            "Save system logs and runtime state to open-connect-diagnostics.txt on the USB drive.",
            "Export",
            "export",
            "Exporting diagnostic log",
            function (actual) {
              return actual
                ? ["Diagnostic log exported", "Saved to open-connect-diagnostics.txt on the USB drive."]
                : ["Export failed", "Insert one FAT32 USB drive and try again."];
            }
          );
        }
        return;
      }

      if (choice === null && item === "about") {
        dismiss = dialogs.about(fw, store.version, function (result) {
          dismiss = null;
          if (result !== "closed" && current()) {
            prefs.changed(false);
          }
        });
        return;
      }
      if (choice === null && item === "restart") {
        if (canRestart()) {
          dismiss = ask("Apply changes?", "Restart Mazda Connect to apply your saved changes.", "Restart", "restart", maintain);
        }
        return;
      }
      if (choice === null && item === "uninstall" && isFn(store.uninstall)) {
        dismiss = dialogs.confirmUninstall(fw, prefs.pending(), maintain);
        return;
      }
      if (choice === "unknown") {
        if (item === 0) {
          prefs.failure = null;
          close();
        }
        return;
      }
      if (typeof item !== "number" || item < 0 || item >= (choice === null ? entries.length : entries[choice].choices.length)) {
        return;
      }
      if (choice === null) {
        if (item !== 0 && item !== 1) {
          return;
        }
        values = prefs.values();
        if (values && has(values, entries[item].key)) {
          render(item, values[entries[item].key]);
        }
        return;
      }
      if (choice === 2 && item === 1) {
        values = prefs.values();
        if (!values) {
          render("unknown", 0);
          return;
        }
        if (readPref(values, "carplayAutoshow") === 0) {
          dismiss = ask(
            "Automatically show CarPlay?",
            "Opens CarPlay when your phone connects. Applies after restarting Mazda Connect.",
            "Enable",
            "apply",
            function (action) {
              dismiss = null;
              if (current()) {
                if (action === "apply") {
                  prefs.select("carplayAutoshow", 1);
                } else if (action !== "closed") {
                  render(choice, 0);
                }
              }
            }
          );
          return;
        }
      }
      prefs.select(entries[choice].key, item);
    }

    if (!render(null, 0)) {
      return false;
    }
    active = true;
    fw.common._openConnectPage = close;
    if (store.opened) {
      store.opened();
    }
    if (typeof ocCarPlay !== "undefined" && ocCarPlay) {
      ocCarPlay.cancel();
    }

    prefs.revert = function () {
      if (current()) {
        render(choice, 0);
      }
    };

    prefs.changed = function (failed) {
      if (failed === "sync") {
        if (dismiss) {
          dismiss();
        }
        if (!current()) {
          close();
          return;
        }
        if (wait) {
          needsSync = true;
          return;
        }
        var ctrl = page && page.list2Ctrl;
        var focussed = ctrl && ctrl.dataList.items[ctrl.focussedItem];
        render(choice, focussed ? focussed.appData : 0);
        return;
      }
      if (!failed) {
        if (needsSync && !wait) {
          prefs.changed("sync");
          return;
        }
        if (current() && choice === null && !dismiss && !wait) {
          page.list2Ctrl.dataList.items.forEach(function (row, idx) {
            if (row.appData === "restart") {
              row.disabled = !canRestart();
              page.list2Ctrl.updateItems(idx, idx);
            }
          });
        }
        return;
      }
      needsSync = false;
      endWait();
      if (dismiss) {
        dismiss();
      }
      if (current()) {
        render("unknown", 0);
      } else {
        close();
      }
    };

    var transition = fw.common.getCommonTransitionData;
    undo.push(
      replace(fw.common, "getCommonTransitionData", function () {
        close();
        return transition.apply(this, arguments);
      })
    );

    var input = host.handleControllerEvent;
    undo.push(
      replace(host, "handleControllerEvent", function (event) {
        if (leaving && event === "goBack") {
          return;
        }
        if (!current()) {
          close();
          return input.apply(this, arguments);
        }
        return page.handleControllerEvent.apply(page, arguments);
      })
    );

    var send = fw.sendEventToMmui;
    undo.push(
      replace(fw, "sendEventToMmui", function (appId, event) {
        if (leaving || /^(Global.Intent|SelectHome|SelectNavigation)/.test(event)) {
          close();
        }
        if (current() && appId === "common" && (event === "Global.GoBack" || event === "Global.MenuUp")) {
          if (wait) {
            return;
          }
          if (dismiss) {
            dismiss("cancel");
          } else if (choice !== null && choice !== "unknown") {
            render(
              choice === 2
                ? "carplay"
                : choice === 3
                  ? "sources"
                  : choice === 4
                    ? entryParent || "carplay"
                    : choice === 5
                      ? "androidAuto"
                      : null,
              choice,
              true
            );
          } else {
            if (choice === "unknown") {
              prefs.failure = null;
            }
            if (moving) {
              moving(true);
            }
            leaving = true;
            if (fw._offscreenTemplateParent) {
              moving = slide(page, host, true, close, oldDisplay, parent);
            } else {
              close();
            }
          }
          return;
        }
        return send.apply(this, arguments);
      })
    );

    return close;
  }

  function openAaDevices(fw, hostInfo, store, onSync) {
    var hostAppId = hostInfo && hostInfo.appId ? hostInfo.appId : "syssettings";
    var hostCtxtId = hostInfo && hostInfo.ctxtId ? hostInfo.ctxtId : fw.getCurrCtxtId();
    var hostApp = hostInfo && hostInfo.app ? hostInfo.app : null;
    var host = fw._currTmpltInstance;
    function hostIdle() {
      return (
        !!fw.common &&
        fw._frameworkState === fw._FWK_STATE_IDLE &&
        !voiceActive(fw) &&
        !dialogs.foreign(fw)
      );
    }
    var validHost =
      hostIdle() &&
      !fw.common._openConnectDialog &&
      ((hostAppId === "syssettings" && inTab(fw)) ||
        (hostAppId === "system" && fw.getCurrentApp() === "system" && fw.getCurrCtxtId() === "Applications"));
    if (active || !validHost || !host || !host.list2Ctrl || !isFn(store.aaDevices)) {
      return false;
    }
    if (typeof ocCarPlay !== "undefined" && ocCarPlay) {
      ocCarPlay.cancel();
    }

    var page = null;
    var viewKey = null;
    var viewTitle = null;
    var selectedDevId = null;
    var dismiss = null;
    var wait = null;
    var moving = null;
    var closed = false;
    var leaving = false;
    var needRender = false;
    var needReload = false;
    var busy = false;
    var state = aaCachedState;
    var stateFresh = false;
    var gen = 0;
    var refreshTimer = null;
    var connectCheck = null;
    var abortReq = null;
    var listFocusData = null;
    var devFocusData = null;
    var undo = [];
    var parent = host.divElt.parentNode;
    var oldDisplay = host.divElt.style.display;
    var hostCtxt = hostApp && hostApp._contextTable && hostApp._contextTable[hostCtxtId];
    var hostSbNameId =
      hostCtxt && hostCtxt.sbNameId
        ? hostCtxt.sbNameId
        : hostAppId === "system"
          ? "Applications"
          : "Settings";
    var hostSbSubMap = hostCtxt && hostCtxt.sbNameSubMap ? hostCtxt.sbNameSubMap : null;
    var sbChanged = false;

    function getSysSettings() {
      if (hostInfo && hostInfo.syssettings) {
        return hostInfo.syssettings;
      }
      if (hostAppId === "syssettings" && hostApp) {
        return hostApp;
      }
      return isFn(fw.getAppInstance) ? fw.getAppInstance("syssettings") : null;
    }

    function isSpeedRestricted() {
      if (fw.common && isFn(fw.common.getAtSpeedValue)) {
        return !!fw.common.getAtSpeedValue();
      }
      var ss = getSysSettings();
      return !!(ss && ss._disableSpeedRestricted);
    }

    function current() {
      return (
        !closed &&
        !leaving &&
        hostIdle() &&
        fw._currTmpltInstance === host &&
        fw.getCurrentApp() === hostAppId &&
        fw.getCurrCtxtId() === hostCtxtId
      );
    }

    function setSb(name) {
      if (fw.common && isFn(fw.common.setSbName)) {
        fw.common.setSbName(name);
        sbChanged = true;
      }
    }

    function restoreSb() {
      if (!sbChanged || !fw.common) {
        return;
      }
      sbChanged = false;
      if (fw.getCurrentApp() !== hostAppId || fw.getCurrCtxtId() !== hostCtxtId) {
        return;
      }
      if (hostSbNameId && isFn(fw.common.setSbNameId)) {
        if (hostSbSubMap) {
          fw.common.setSbNameId(hostAppId, hostSbNameId, hostSbSubMap);
        } else {
          fw.common.setSbNameId(hostAppId, hostSbNameId);
        }
      } else if (hostSbNameId && isFn(fw.common.setSbName)) {
        fw.common.setSbName(hostSbNameId);
      }
    }

    function clearRefresh() {
      if (refreshTimer) {
        clearTimeout(refreshTimer);
        refreshTimer = null;
      }
      connectCheck = null;
    }

    function cancelReq() {
      if (abortReq) {
        var fn = abortReq;
        abortReq = null;
        fn();
      }
    }

    function endWait(handle) {
      var target = handle || wait;
      if (!target) {
        return;
      }
      if (!handle || wait === handle) {
        wait = null;
      }
      target.close();
    }

    function showWait(text) {
      endWait();
      var openSpinner =
        dialogs && isFn(dialogs.connecting)
          ? function (onCancel) {
              return dialogs.connecting(fw, text, onCancel);
            }
          : dialogs && isFn(dialogs.progress)
            ? function (onCancel) {
                return dialogs.progress(fw, text, "", onCancel);
              }
            : null;
      if (!openSpinner) {
        return null;
      }
      var handle = openSpinner(function () {
        if (wait === handle) {
          wait = null;
          if (busy) {
            gen += 1;
            clearRefresh();
            cancelReq();
            busy = false;
            if (current()) {
              render(false);
              flushDeferred();
            }
          }
        }
      });
      if (handle) {
        wait = handle;
      }
      return handle || null;
    }

    function flushDeferred() {
      if (closed || leaving || busy || wait || dismiss || !current()) {
        return;
      }
      if (needReload) {
        needReload = false;
        needRender = false;
        load(true);
      } else if (needRender) {
        needRender = false;
        render(false);
      }
    }

    function onStatusChange(appName, isAvailable) {
      if (closed || leaving) {
        return;
      }
      if (appName === "androidauto" && connectCheck && isAvailable === true) {
        connectCheck();
        return;
      }
      if (busy || wait || dismiss || !current()) {
        stateFresh = false;
        needReload = true;
        return;
      }
      load(true);
    }

    function close() {
      if (closed) {
        return;
      }
      closed = true;
      gen += 1;
      clearRefresh();
      cancelReq();
      if (aaStatusListener === onStatusChange) {
        aaStatusListener = null;
      }
      if (isFn(onSync)) {
        onSync(null);
      }
      if (moving) {
        moving(true);
      }
      endWait();
      if (dismiss) {
        dismiss();
      }
      while (undo.length) {
        undo.pop()();
      }
      discardTmplt(page);
      page = null;
      host.divElt.style.display = oldDisplay;
      restoreSb();
      if (fw.common._openConnectPage === close) {
        delete fw.common._openConnectPage;
      }
      active = false;
    }

    function listDevs() {
      if (!state || !Array.isArray(state.devices)) {
        return [];
      }
      var connected = [];
      var others = [];
      state.devices.forEach(function (d) {
        if (!d || d.wcp) {
          return;
        }
        if (d.connected) {
          connected.push(d);
        } else {
          others.push(d);
        }
      });
      return connected.concat(others);
    }

    function findDev(id) {
      var list = listDevs();
      for (var i = 0; i < list.length; i += 1) {
        if (list[i].id === id) {
          return list[i];
        }
      }
      return null;
    }

    function devLabel(dev) {
      var label = String((dev && (dev.name || dev.mac)) || "Device " + (dev ? dev.id : ""));
      return label.length > 36 ? label.slice(0, 33) + "..." : label;
    }

    function aaRowsEqual(a, b) {
      if (!a || !b || a.length !== b.length) {
        return false;
      }
      for (var k = 0; k < a.length; k += 1) {
        var x = a[k];
        var y = b[k];
        if (
          x.text1 !== y.text1 ||
          x.itemStyle !== y.itemStyle ||
          x.image1 !== y.image1 ||
          !!x.hasCaret !== !!y.hasCaret ||
          !!x.disabled !== !!y.disabled ||
          x.value !== y.value ||
          x.appData !== y.appData
        ) {
          return false;
        }
      }
      return true;
    }

    function render(back) {
      if (closed || leaving) {
        return false;
      }
      needRender = false;
      var ss = getSysSettings();
      var speedLocked = isSpeedRestricted();
      var selectedDev = selectedDevId !== null ? findDev(selectedDevId) : null;
      if (selectedDevId !== null && !selectedDev) {
        selectedDevId = null;
      }
      var nextKey = selectedDev ? "dev:" + selectedDev.id : "list";
      var sameView = !!(
        page &&
        viewKey === nextKey &&
        page.list2Ctrl &&
        isFn(page.list2Ctrl.setDataList) &&
        isFn(page.list2Ctrl.updateItems)
      );
      if (!sameView && moving) {
        moving(true);
      }
      if (closed || leaving) {
        return false;
      }
      var rows = [];
      var i;
      var focus = 0;

      if (selectedDev) {
        rows.push({
          text1: "Connect",
          itemStyle: "style02",
          image1: "",
          hasCaret: false,
          disabled: !!selectedDev.connected || busy,
          appData: "connect"
        });
        if (selectedDev.connected) {
          rows.push({
            text1: "Disconnect",
            itemStyle: "style02",
            image1: "",
            hasCaret: false,
            disabled: busy,
            appData: "disconnect"
          });
        }
        if (hostAppId === "syssettings" && ss && ss._cachedAndroidAutoDisable === false) {
          rows.push({
            text1: "Enable Android Auto",
            itemStyle: "styleOnOff",
            value: ss._cachedAndroidAutoChecked === 1 ? 1 : 2,
            hasCaret: false,
            disabled: !!ss._cachedAndroidAutoCheckedDisable || speedLocked || busy,
            appData: "stockToggle"
          });
        }
      } else {
        var list = listDevs();
        var aaActive = !!(
          state &&
          !state.error &&
          (state.aaActive || list.some(function (d) { return !!d.connected; }))
        );
        rows.push({
          text1: "Show Android Auto",
          itemStyle: "style01",
          image1: "",
          hasCaret: false,
          disabled: !aaActive || busy,
          appData: "show"
        });
        if (!state) {
          rows.push({
            text1: "Loading devices...",
            itemStyle: "style01",
            image1: "",
            hasCaret: false,
            disabled: true,
            appData: "none"
          });
        } else if (state.error) {
          rows.push({
            text1: "Unable to load devices",
            itemStyle: "style01",
            image1: "",
            hasCaret: false,
            disabled: true,
            appData: "none"
          });
          rows.push({
            text1: "Retry",
            itemStyle: "style01",
            image1: "",
            hasCaret: false,
            disabled: busy,
            appData: "retry"
          });
        } else {
          list.forEach(function (d) {
            rows.push({
              text1: d.name || d.mac || "Device " + d.id,
              itemStyle: "style02",
              image1: d.connected ? "apps/system/images/Android_Auto_Active.png" : "",
              hasCaret: true,
              disabled: busy,
              appData: "dev:" + d.id
            });
          });
          if (!list.length && hostAppId === "syssettings" && ss && ss._cachedAndroidAutoDisable === false) {
            rows.push({
              text1: "Enable Android Auto",
              itemStyle: "styleOnOff",
              value: ss._cachedAndroidAutoChecked === 1 ? 1 : 2,
              hasCaret: false,
              disabled: !!ss._cachedAndroidAutoCheckedDisable || speedLocked || busy,
              appData: "stockToggle"
            });
          }
          rows.push({
            text1: "Add New Device",
            itemStyle: "style01",
            image1: "",
            hasCaret: false,
            disabled: speedLocked || busy,
            appData: "addDevice"
          });
        }
      }

      var targetFocus = selectedDev ? devFocusData : listFocusData;
      if (sameView) {
        var curCtrl = page.list2Ctrl;
        var curList = curCtrl.dataList && curCtrl.dataList.items;
        var curIdx = isFn(curCtrl._getFocussedIndex) ? curCtrl._getFocussedIndex() : curCtrl.focussedItem;
        if (curList && typeof curIdx === "number" && curList[curIdx] && curList[curIdx].appData) {
          targetFocus = curList[curIdx].appData;
        }
      }
      var keptFocus = -1;
      if (targetFocus) {
        for (i = 0; i < rows.length; i += 1) {
          if (rows[i].appData === targetFocus && !rows[i].disabled) {
            keptFocus = i;
            break;
          }
        }
      }
      if (keptFocus >= 0) {
        focus = keptFocus;
      } else {
        for (i = 0; i < rows.length; i += 1) {
          if (!rows[i].disabled) {
            focus = i;
            break;
          }
        }
      }

      var nextTitle = selectedDev
        ? selectedDev.name || selectedDev.mac || "Device " + selectedDev.id
        : null;

      if (sameView) {
        var liveCtrl = page.list2Ctrl;
        var prevItems = liveCtrl.dataList && liveCtrl.dataList.items;
        var unchanged = !!(prevItems && aaRowsEqual(prevItems, rows) && viewTitle === nextTitle);
        if (!unchanged) {
          if (selectedDev && viewTitle !== nextTitle) {
            viewTitle = nextTitle;
            if (liveCtrl.properties && liveCtrl.properties.title) {
              liveCtrl.properties.title.text1 = nextTitle;
            }
            if (isFn(liveCtrl.setTitle)) {
              liveCtrl.setTitle({ text1: nextTitle, titleStyle: "style02" });
            }
          }
          if (liveCtrl.properties) {
            liveCtrl.properties.focussedItem = focus;
          }
          liveCtrl.setDataList({ itemCountKnown: true, itemCount: rows.length, items: rows });
          if (rows.length) {
            liveCtrl.updateItems(0, rows.length - 1);
          }
          liveCtrl.focussedItem = focus;
        }
        if (!moving) {
          var mode =
            fw.multicontroller && isFn(fw.multicontroller.getMode)
              ? fw.multicontroller.getMode()
              : null;
          if (isFn(page.handleControllerEvent)) {
            if (!liveCtrl._hasFocus && rows.some(function (r) { return !r.disabled; })) {
              page.handleControllerEvent("acceptFocusInit");
            }
            if (mode) {
              page.handleControllerEvent(mode);
            }
          }
          if (
            !unchanged &&
            rows[focus] &&
            !rows[focus].disabled &&
            mode === "controllerActive" &&
            isFn(liveCtrl._showFocus)
          ) {
            liveCtrl._showFocus(focus);
          }
        }
        return true;
      }

      var listProps = {
        titleConfiguration: selectedDev ? "listTitle" : "noTitle",
        focussedItem: focus,
        toggleMinChangeInterval: 0,
        dataList: { itemCountKnown: true, itemCount: rows.length, items: rows },
        selectCallback: select
      };
      if (selectedDev) {
        listProps.title = {
          text1: nextTitle,
          titleStyle: "style02"
        };
      }

      var offscreen = fw._offscreenTemplateParent;
      var next;
      try {
        next = fw.instantiateTemplate(hostAppId, offscreen || parent, "List2Tmplt", {
          List2Ctrl: listProps
        });
      } catch (e) {
        return false;
      }
      if (!next) {
        return false;
      }
      var old = page || host;
      var animate = !!offscreen && (!page || viewKey !== nextKey);
      page = next;
      viewKey = nextKey;
      viewTitle = nextTitle;

      function focusPage() {
        next.handleControllerEvent("acceptFocusInit");
        next.handleControllerEvent(fw.multicontroller.getMode());
      }

      if (animate) {
        moving = slide(
          old,
          next,
          !!back,
          function (cancelled) {
            moving = null;
            if (old === host) {
              host.divElt.style.display = "none";
            } else {
              discardTmplt(old);
            }
            if (!cancelled && !closed && page === next) {
              focusPage();
            }
          },
          undefined,
          parent
        );
      } else {
        if (next.divElt.parentNode !== parent) {
          parent.appendChild(next.divElt);
        }
        if (old === host) {
          host.divElt.style.display = "none";
        } else {
          discardTmplt(old);
        }
        focusPage();
      }
      return true;
    }

    function load(keepOnErr) {
      var g = ++gen;
      clearRefresh();
      cancelReq();
      var done = false;
      var req = store.aaDevices(function (res) {
        done = true;
        if (abortReq === req) {
          abortReq = null;
        }
        if (closed || leaving || g !== gen) {
          return;
        }
        if (res && res.ok === true && Array.isArray(res.devices)) {
          state = res;
          aaCachedState = res;
          stateFresh = true;
        } else if (!keepOnErr || !state || !Array.isArray(state.devices)) {
          state = { error: true };
          stateFresh = false;
        }
        if (!dismiss && !wait && current()) {
          render(false);
        } else {
          needRender = true;
        }
      });
      if (!done) {
        abortReq = isFn(req) ? req : null;
      }
    }

    function showConnectError() {
      if (closed || leaving || !current()) {
        return;
      }
      dismiss = msgOk(
        fw,
        "Unable to connect",
        "Could not start Wireless Android Auto. Try again.",
        function () {
          dismiss = null;
          flushDeferred();
        }
      );
    }

    function startConnect(dev) {
      if (!isFn(store.aaConnect)) {
        return;
      }
      var handle = showWait("Connecting " + devLabel(dev));
      if (!handle) {
        return;
      }
      var g = ++gen;
      var wasAaActive = !!(state && state.aaActive);
      var sawAvail = false;
      var connectDone = false;
      var pollInFlight = false;
      var nextAttempt = 1;
      var deadline = 0;
      clearRefresh();
      cancelReq();
      busy = true;

      function pollActivation(attempt) {
        if (closed || leaving || g !== gen) {
          return;
        }
        if (!current()) {
          busy = false;
          clearRefresh();
          endWait(handle);
          needReload = true;
          return;
        }
        if (refreshTimer) {
          clearTimeout(refreshTimer);
          refreshTimer = null;
        }
        sawAvail = false;
        pollInFlight = true;
        nextAttempt = attempt + 1;
        var done2 = false;
        var req2 = store.aaDevices(function (res2) {
          done2 = true;
          pollInFlight = false;
          if (abortReq === req2) {
            abortReq = null;
          }
          if (closed || leaving || g !== gen) {
            return;
          }
          if (!current()) {
            busy = false;
            clearRefresh();
            endWait(handle);
            needReload = true;
            return;
          }
          if (res2 && res2.ok === true && Array.isArray(res2.devices)) {
            state = res2;
            aaCachedState = res2;
            stateFresh = true;
            var targetConnected = res2.devices.some(function (d) {
              return d && d.id === dev.id && !!d.connected;
            });
            var otherConnected = res2.devices.some(function (d) {
              return d && d.id !== dev.id && !!d.connected;
            });
            var hfpMatches = !res2.hfpDeviceId || res2.hfpDeviceId === dev.id;
            var activeNow =
              targetConnected || (!wasAaActive && !!res2.aaActive && !otherConnected && hfpMatches);
            if (activeNow) {
              gen += 1;
              busy = false;
              clearRefresh();
              endWait(handle);
              selectedDevId = null;
              listFocusData = "dev:" + dev.id;
              render(true);
              flushDeferred();
              return;
            }
          }
          if (attempt >= 10 || (deadline > 0 && Date.now() >= deadline)) {
            gen += 1;
            busy = false;
            clearRefresh();
            endWait(handle);
            render(false);
            showConnectError();
            return;
          }
          if (sawAvail) {
            pollActivation(attempt + 1);
            return;
          }
          refreshTimer = setTimeout(function () {
            refreshTimer = null;
            pollActivation(attempt + 1);
          }, 1500);
        });
        if (!done2) {
          abortReq = isFn(req2) ? req2 : null;
        }
      }

      connectCheck = function () {
        sawAvail = true;
        if (connectDone && !pollInFlight) {
          pollActivation(nextAttempt);
        }
      };

      var done = false;
      var req = store.aaConnect(dev.id, function (res) {
        done = true;
        if (abortReq === req) {
          abortReq = null;
        }
        if (closed || leaving || g !== gen) {
          endWait(handle);
          return;
        }
        if (!current()) {
          busy = false;
          clearRefresh();
          endWait(handle);
          needReload = true;
          return;
        }
        if (!res || res.ok !== true) {
          busy = false;
          clearRefresh();
          endWait(handle);
          stateFresh = false;
          needReload = true;
          render(false);
          showConnectError();
          return;
        }
        connectDone = true;
        deadline = Date.now() + 15000;
        if (sawAvail) {
          pollActivation(1);
          return;
        }
        /* Keep translucent Connecting overlay open until AA actually activates or times out. */
        refreshTimer = setTimeout(function () {
          refreshTimer = null;
          pollActivation(1);
        }, 1500);
      });
      if (!done) {
        abortReq = isFn(req) ? req : null;
      }
    }

    function promptOrConnect(dev) {
      if (!dev || dev.connected) {
        return;
      }
      if (state && state.carplayActive) {
        dismiss = msgAsk(
          fw,
          "Switch to Android Auto?",
          "Disconnects Apple CarPlay and connects " + devLabel(dev) + ".",
          "Connect",
          "apply",
          function (act) {
            dismiss = null;
            if (act !== "apply" || !current()) {
              flushDeferred();
              return;
            }
            var latest = findDev(dev.id);
            if (!latest || latest.connected) {
              render(false);
              flushDeferred();
              return;
            }
            startConnect(latest);
          },
          1
        );
      } else {
        startConnect(dev);
      }
    }

    function startDisconnect(dev) {
      if (!isFn(store.aaDisconnect)) {
        return;
      }
      var handle = showWait("Disconnecting " + devLabel(dev));
      if (!handle) {
        return;
      }
      var g = ++gen;
      clearRefresh();
      cancelReq();
      busy = true;
      var done = false;
      var req = store.aaDisconnect(dev.id, function (res) {
        done = true;
        if (abortReq === req) {
          abortReq = null;
        }
        if (closed || leaving || g !== gen) {
          endWait(handle);
          return;
        }
        busy = false;
        endWait(handle);
        if (!current()) {
          needReload = true;
          return;
        }
        if (!res || res.ok !== true) {
          render(false);
          if (!closed && !leaving) {
            dismiss = msgOk(
              fw,
              "Unable to disconnect",
              "Could not disconnect Android Auto. Try again.",
              function () {
                dismiss = null;
                if (current()) {
                  load(true);
                }
              }
            );
          }
          return;
        }
        if (state && Array.isArray(state.devices)) {
          state.aaActive = false;
          state.devices.forEach(function (d) {
            if (d && d.id === dev.id) {
              d.connected = false;
            }
          });
          aaCachedState = state;
          render(false);
        }
        load(true);
      });
      if (!done) {
        abortReq = isFn(req) ? req : null;
      }
    }

    function select(ctrl, item, params) {
      if (!current() || !page || ctrl !== page.list2Ctrl || dismiss || wait || busy) {
        return;
      }
      if (moving) {
        moving(false);
      }
      if (typeof item === "string") {
        if (selectedDevId !== null) {
          devFocusData = item;
        } else {
          listFocusData = item;
        }
      }
      if (item === "show") {
        close();
        fw.sendEventToMmui("system", "SelectAndroidAuto");
        return;
      }
      if (item === "addDevice") {
        close();
        if (hostAppId === "syssettings") {
          fw.sendEventToMmui("syssettings", "SelectBluetooth");
        } else {
          fw.sendEventToMmui("common", "Global.IntentSettingsTab", { payload: { settingsTab: "Devices" } });
        }
        return;
      }
      if (item === "retry") {
        state = null;
        render(false);
        load();
        return;
      }
      if (item === "stockToggle") {
        if (hostAppId !== "syssettings") {
          return;
        }
        var ss = getSysSettings();
        if (ss && ss._cachedAndroidAutoDisable === false) {
          var v = params && params.additionalData === 1 ? 1 : 2;
          ss._cachedAndroidAutoChecked = v;
          ss._cachedAndroidAutoCheckedDisable = true;
          fw.sendEventToMmui("syssettings", "SetAndroidAuto", { payload: { enable: v === 1 ? "On" : "Off" } });
          render(false);
        }
        return;
      }
      if (selectedDevId === null && typeof item === "string" && item.indexOf("dev:") === 0) {
        var id = parseInt(item.slice(4), 10);
        var chosen = findDev(id);
        if (!chosen) {
          return;
        }
        selectedDevId = chosen.id;
        devFocusData = chosen.connected ? "disconnect" : "connect";
        render(false);
        return;
      }
      var dev = selectedDevId !== null ? findDev(selectedDevId) : null;
      if (!dev) {
        return;
      }
      if (item === "connect" && !dev.connected) {
        if (!stateFresh && isFn(store.aaDevices)) {
          var devId = dev.id;
          var fg = ++gen;
          clearRefresh();
          cancelReq();
          busy = true;
          render(false);
          var doneF = false;
          var reqF = store.aaDevices(function (resF) {
            doneF = true;
            if (abortReq === reqF) {
              abortReq = null;
            }
            if (closed || leaving || fg !== gen) {
              return;
            }
            busy = false;
            if (resF && resF.ok === true && Array.isArray(resF.devices)) {
              state = resF;
              aaCachedState = resF;
              stateFresh = true;
            } else {
              if (current()) {
                render(false);
                showConnectError();
              } else {
                needReload = true;
              }
              return;
            }
            if (!current()) {
              needRender = true;
              return;
            }
            render(false);
            if (selectedDevId !== devId) {
              flushDeferred();
              return;
            }
            var latestF = findDev(devId);
            if (latestF && !latestF.connected) {
              promptOrConnect(latestF);
            } else {
              flushDeferred();
            }
          });
          if (!doneF) {
            abortReq = isFn(reqF) ? reqF : null;
          }
          return;
        }
        promptOrConnect(dev);
        return;
      }
      if (item === "disconnect" && dev.connected) {
        startDisconnect(dev);
      }
    }

    active = true;
    fw.common._openConnectPage = close;
    aaStatusListener = onStatusChange;
    setSb("Android Auto");
    if (isFn(onSync)) {
      onSync(function () {
        if (!closed && !leaving && !busy && !wait && current()) {
          if (dismiss) {
            needRender = true;
          } else {
            render(false);
          }
        }
      });
    }
    if (!render(false)) {
      close();
      return false;
    }

    var transition = fw.common.getCommonTransitionData;
    var input = host.handleControllerEvent;
    var send = fw.sendEventToMmui;
    undo.push(
      replace(fw.common, "getCommonTransitionData", function () {
        close();
        return transition.apply(this, arguments);
      })
    );
    undo.push(
      replace(host, "handleControllerEvent", function (event) {
        if (leaving && event === "goBack") {
          return;
        }
        if (!current()) {
          close();
          return input.apply(this, arguments);
        }
        return page.handleControllerEvent.apply(page, arguments);
      })
    );
    undo.push(
      replace(fw, "sendEventToMmui", function (appId, event) {
        if (leaving || /^(Global.Intent|SelectHome|SelectNavigation)/.test(event)) {
          close();
        }
        if (current() && appId === "common" && (event === "Global.GoBack" || event === "Global.MenuUp")) {
          if (wait) {
            wait.close();
            return;
          }
          if (dismiss) {
            dismiss("cancel");
          } else if (selectedDevId !== null) {
            if (busy) {
              gen += 1;
              clearRefresh();
              cancelReq();
              busy = false;
            }
            listFocusData = "dev:" + selectedDevId;
            selectedDevId = null;
            render(true);
          } else {
            if (moving) {
              moving(true);
            }
            leaving = true;
            gen += 1;
            clearRefresh();
            cancelReq();
            if (fw._offscreenTemplateParent) {
              moving = slide(page, host, true, close, oldDisplay, parent);
            } else {
              close();
            }
          }
          return;
        }
        return send.apply(this, arguments);
      })
    );
    load();
    return close;
  }

  function attach(fw, app, store) {
    function currentTemplate() {
      return app._currentContextTemplate;
    }

    var systemTab = app._contextTable.SystemTab;
    var origReady = systemTab.readyFunction;
    var listCtrl = null;
    var releaseList = null;
    var closePage = null;
    var rowId = "open-connect-settings";

    function bind() {
      var host = currentTemplate();
      if (!host || !host.list2Ctrl || host.list2Ctrl === listCtrl) {
        return;
      }
      if (releaseList) {
        releaseList(false);
      }
      listCtrl = host.list2Ctrl;
      var ctrl = listCtrl;
      var origSetDataList = ctrl.setDataList;
      var origSelect = ctrl.properties.selectCallback;

      var undoSelect = replace(ctrl.properties, "selectCallback", function (sender, value) {
        if (sender === ctrl && value === rowId) {
          var hostAtClick = currentTemplate();
          var showPage = function (fresh) {
            if (listCtrl !== ctrl || fw._currTmpltInstance !== hostAtClick || currentTemplate() !== hostAtClick) {
              return;
            }
            if (!fresh) {
              if (store.unavailable) {
                store.unavailable();
              }
              return;
            }
            var opened = open(fw, store);
            if (opened) {
              closePage = opened;
            }
          };
          var cached;
          try {
            cached = store.read();
          } catch (e) {}
          if (valid(cached) && !cached.pending && !cached.conflict) {
            showPage(true);
          } else if (store.refresh) {
            store.refresh(showPage);
          }
          return;
        }
        return origSelect.apply(this, arguments);
      });

      function withEntry(dataList) {
        var count = dataList && dataList.itemCount;
        var items = dataList && dataList.items;
        if (
          !items ||
          !count ||
          items.length < count ||
          items[count - 1].appData !== "SelectAbout" ||
          items.some(function (row) {
            return row && row.appData === rowId;
          })
        ) {
          return origSetDataList.apply(this, arguments);
        }
        var copy = {};
        var key;
        for (key in dataList) {
          if (own.call(dataList, key)) {
            copy[key] = dataList[key];
          }
        }
        copy.items = items.slice(0, count);
        copy.items.splice(count - 1, 0, {
          text1: "Open Connect",
          itemStyle: "style01",
          hasCaret: true,
          appData: rowId
        });
        copy.itemCount = count + 1;
        return origSetDataList.call(ctrl, copy);
      }

      var undoDataList = replace(ctrl, "setDataList", withEntry);

      releaseList = function (visible) {
        if (closePage) {
          closePage();
          closePage = null;
        }
        undoSelect();
        undoDataList();
        if (!visible) {
          return;
        }
        var dataList = ctrl.dataList;
        var items = dataList && dataList.items;
        if (!items) {
          return;
        }
        var remaining = items.filter(function (row) {
          return row.appData !== rowId;
        });
        if (remaining.length !== dataList.itemCount) {
          origSetDataList.call(ctrl, {
            itemCountKnown: true,
            itemCount: remaining.length,
            items: remaining,
            vuiSupport: dataList.vuiSupport
          });
          if (remaining.length) {
            ctrl.updateItems(0, remaining.length - 1);
          }
        }
      };
    }

    function repaint() {
      var dataList = listCtrl && listCtrl.dataList;
      if (dataList && dataList.itemCount) {
        listCtrl.updateItems(0, dataList.itemCount - 1);
      }
    }

    if (fw.getCurrCtxtId() === "SystemTab" && fw._currTmpltInstance === currentTemplate()) {
      bind();
      var dataList = listCtrl && listCtrl.dataList;
      if (dataList && dataList.items) {
        if (
          !dataList.items.some(function (row) {
            return row.appData === rowId;
          })
        ) {
          listCtrl.setDataList(dataList);
        }
        repaint();
      }
    }

    var undoReady = replace(systemTab, "readyFunction", function () {
      bind();
      var result = origReady.apply(this, arguments);
      repaint();
      return result;
    });

    var aaRowId = "oc_aa_devices";
    var closeAaPage = null;
    var syncAaPage = null;
    var undoDevReady = null;
    var undoDevStatus = null;
    var relDevList = null;
    var devCtrl = null;
    var origAaRow = null;
    var devTab = app._contextTable && app._contextTable.DevicesTab;

    function restoreAaRow(repaintRow) {
      if (!origAaRow) {
        return;
      }
      var snap = origAaRow;
      origAaRow = null;
      var row = snap.item;
      row.appData = snap.appData;
      row.itemStyle = snap.itemStyle;
      if (snap.hasCaretOwn) {
        row.hasCaret = snap.hasCaret;
      } else {
        delete row.hasCaret;
      }
      row.disabled = snap.disabled;
      if (repaintRow && snap.ctrl && isFn(snap.ctrl.updateItems)) {
        snap.ctrl.updateItems(snap.idx, snap.idx);
      }
    }

    function bindDevList() {
      var host = currentTemplate();
      if (!host || !host.list2Ctrl || host.list2Ctrl === devCtrl) {
        return;
      }
      if (relDevList) {
        relDevList();
      }
      devCtrl = host.list2Ctrl;
      var ctrl = devCtrl;
      var origSel = ctrl.properties && ctrl.properties.selectCallback;
      var undoSel = isFn(origSel)
        ? replace(ctrl.properties, "selectCallback", function (s, v) {
            if (s === ctrl && v === aaRowId) {
              if (!app._disableSpeedRestricted) {
                var c = openAaDevices(
                  fw,
                  { appId: "syssettings", ctxtId: "DevicesTab", app: app, syssettings: app },
                  store,
                  function (fn) {
                    syncAaPage = fn;
                  }
                );
                if (c) {
                  closeAaPage = c;
                }
              }
              return;
            }
            return origSel.apply(this, arguments);
          })
        : null;
      relDevList = function () {
        if (closeAaPage) {
          closeAaPage();
          closeAaPage = null;
        }
        syncAaPage = null;
        if (undoSel) {
          undoSel();
          undoSel = null;
        }
        devCtrl = null;
        relDevList = null;
      };
    }

    function applyAaRow() {
      var tmplt = currentTemplate();
      var ctrl = tmplt && tmplt.list2Ctrl;
      var items = ctrl && ctrl.dataList && ctrl.dataList.items;
      var idx = app._IndexOfAndroidAuto;
      if (!items || !app._currentContext || app._currentContext.ctxtId !== "DevicesTab" || !(idx >= 0) || !items[idx]) {
        return;
      }
      bindDevList();
      var row = items[idx];
      if (!origAaRow || origAaRow.item !== row) {
        if (origAaRow) {
          restoreAaRow(false);
        }
        origAaRow = {
          item: row,
          ctrl: ctrl,
          idx: idx,
          appData: row.appData,
          itemStyle: row.itemStyle,
          hasCaretOwn: Object.prototype.hasOwnProperty.call(row, "hasCaret"),
          hasCaret: row.hasCaret,
          disabled: row.disabled
        };
      } else {
        origAaRow.ctrl = ctrl;
        origAaRow.idx = idx;
      }
      row.appData = aaRowId;
      row.itemStyle = "style01";
      row.hasCaret = false;
      row.disabled = !!app._disableSpeedRestricted;
      if (isFn(ctrl.updateItems)) {
        ctrl.updateItems(idx, idx);
      }
    }

    if (fw._ocAaWireless && isFn(store.aaDevices) && devTab) {
      if (isFn(devTab.readyFunction)) {
        var origDevReady = devTab.readyFunction;
        undoDevReady = replace(devTab, "readyFunction", function () {
          var r = origDevReady.apply(this, arguments);
          applyAaRow();
          return r;
        });
      }
      if (isFn(app._SetDevicesTabStatus)) {
        var origDevStatus = app._SetDevicesTabStatus;
        undoDevStatus = replace(app, "_SetDevicesTabStatus", function () {
          var r = origDevStatus.apply(this, arguments);
          applyAaRow();
          if (syncAaPage) {
            syncAaPage();
          }
          return r;
        });
      }
      if (fw.getCurrCtxtId() === "DevicesTab" && fw._currTmpltInstance === currentTemplate()) {
        applyAaRow();
      }
    }

    return function detach() {
      undoReady();
      if (relDevList) {
        relDevList();
      }
      if (undoDevReady) {
        undoDevReady();
        undoDevReady = null;
      }
      if (undoDevStatus) {
        undoDevStatus();
        undoDevStatus = null;
      }
      var onDevices = fw.getCurrCtxtId() === "DevicesTab" && fw._currTmpltInstance === currentTemplate();
      restoreAaRow(onDevices);
      if (onDevices && isFn(app._SetDevicesTabStatus)) {
        app._SetDevicesTabStatus();
      }
      if (releaseList) {
        releaseList(currentTemplate() && currentTemplate().list2Ctrl === listCtrl);
      }
      listCtrl = releaseList = null;
    };
  }

  function attachSystem(fw, app, store) {
    var appsCtxt = app && app._contextTable && app._contextTable.Applications;
    var master = app && app._masterApplicationDataList && app._masterApplicationDataList.items;
    if (!fw._ocAaWireless || !isFn(store.aaDevices) || !appsCtxt || !Array.isArray(master)) {
      return function () {};
    }

    var masterItem = null;
    for (var i = 0; i < master.length; i += 1) {
      if (master[i] && master[i].appData && master[i].appData.appName === "androidauto") {
        masterItem = master[i];
        break;
      }
    }
    if (!masterItem) {
      return function () {};
    }
    var visDesc = Object.getOwnPropertyDescriptor(masterItem.appData, "isVisible");
    if (visDesc && visDesc.get) {
      return function () {};
    }

    var stockDisabled = !!masterItem.disabled;
    var appsCtrl = null;
    var relAppsList = null;
    var closeAppsAaPage = null;
    var undoReady = null;
    var undoEnable = null;
    var undoStatus = null;
    var undoMsgTable = null;

    function currentTemplate() {
      return app._currentContextTemplate;
    }

    function bindAppsList() {
      var host = currentTemplate();
      if (!host || !host.list2Ctrl || host.list2Ctrl === appsCtrl) {
        return;
      }
      if (relAppsList) {
        relAppsList();
      }
      appsCtrl = host.list2Ctrl;
      var ctrl = appsCtrl;
      var origSel = ctrl.properties && ctrl.properties.selectCallback;
      var undoSel = isFn(origSel)
        ? replace(ctrl.properties, "selectCallback", function (s, v) {
            if (s === ctrl && v && v.appName === "androidauto") {
              if (!stockDisabled) {
                return origSel.apply(this, arguments);
              }
              var c = openAaDevices(fw, { appId: "system", ctxtId: "Applications", app: app }, store);
              if (c) {
                closeAppsAaPage = c;
              }
              return;
            }
            return origSel.apply(this, arguments);
          })
        : null;
      relAppsList = function () {
        if (closeAppsAaPage) {
          closeAppsAaPage();
          closeAppsAaPage = null;
        }
        if (undoSel) {
          undoSel();
          undoSel = null;
        }
        appsCtrl = null;
        relAppsList = null;
      };
    }

    function applyAppsAaRow() {
      masterItem.disabled = false;
      var tmplt = currentTemplate();
      var ctrl = tmplt && tmplt.list2Ctrl;
      var items = ctrl && ctrl.dataList && ctrl.dataList.items;
      if (!items || !app._currentContext || app._currentContext.ctxtId !== "Applications") {
        return;
      }
      bindAppsList();
      for (var j = 0; j < items.length; j += 1) {
        if (items[j] && items[j].appData && items[j].appData.appName === "androidauto") {
          items[j].disabled = false;
          if (isFn(ctrl.updateItems)) {
            ctrl.updateItems(j, j);
          }
          break;
        }
      }
    }

    if (isFn(appsCtxt.readyFunction)) {
      var origReady = appsCtxt.readyFunction;
      undoReady = replace(appsCtxt, "readyFunction", function () {
        masterItem.disabled = false;
        var r = origReady.apply(this, arguments);
        applyAppsAaRow();
        return r;
      });
    }

    if (isFn(app._enableAppListItem)) {
      var origEnable = app._enableAppListItem;
      undoEnable = replace(app, "_enableAppListItem", function (appName, isDisabled, dataList) {
        if (appName === "androidauto" && dataList === app._masterApplicationDataList) {
          stockDisabled = !!isDisabled;
          return origEnable.call(this, appName, false, dataList);
        }
        return origEnable.apply(this, arguments);
      });
    }

    var inStatus = false;
    var cpWifiAvail = false;
    var cpWiredAvail = false;
    var undoCpWifi = null;
    var undoCpWired = null;
    function notifyCarPlayStatus() {
      var activeCp = cpWifiAvail || cpWiredAvail;
      if (aaCachedState) {
        aaCachedState.carplayActive = activeCp;
      }
      if (isFn(aaStatusListener)) {
        aaStatusListener("carplay", activeCp);
      }
    }
    function wrapStatus(orig) {
      return function (msg) {
        if (inStatus) {
          return orig.apply(this, arguments);
        }
        inStatus = true;
        try {
          var sm = msg && msg.params && msg.params.payload && msg.params.payload.statusMenu;
          if (sm && sm.appName === "androidauto") {
            var isAvail = sm.appStatus === "Available";
            stockDisabled = !isAvail;
            if (aaCachedState) {
              aaCachedState.aaActive = isAvail;
              if (!isAvail && Array.isArray(aaCachedState.devices)) {
                aaCachedState.devices.forEach(function (d) {
                  if (d) {
                    d.connected = false;
                  }
                });
              }
            }
          }
          var r = orig.apply(this, arguments);
          if (sm && sm.appName === "androidauto") {
            applyAppsAaRow();
            if (isFn(aaStatusListener)) {
              aaStatusListener("androidauto", sm.appStatus === "Available");
            }
          }
          return r;
        } finally {
          inStatus = false;
        }
      };
    }

    if (isFn(app._StatusMenuMsgHandler)) {
      undoStatus = replace(app, "_StatusMenuMsgHandler", wrapStatus(app._StatusMenuMsgHandler));
    }
    if (app._messageTable && isFn(app._messageTable.StatusMenu)) {
      undoMsgTable = replace(app._messageTable, "StatusMenu", wrapStatus(app._messageTable.StatusMenu));
    }
    if (app._messageTable && isFn(app._messageTable.StatusMenuCarPlayWifi)) {
      var origCpWifi = app._messageTable.StatusMenuCarPlayWifi;
      undoCpWifi = replace(app._messageTable, "StatusMenuCarPlayWifi", function (msg) {
        var r = origCpWifi.apply(this, arguments);
        var p = msg && msg.params && msg.params.payload;
        if (p && p.appName === "carplay") {
          cpWifiAvail = p.appStatus === "Available";
          notifyCarPlayStatus();
        }
        return r;
      });
    }
    if (app._messageTable && isFn(app._messageTable.StatusMenuVisibleCarPlay)) {
      var origCpWired = app._messageTable.StatusMenuVisibleCarPlay;
      undoCpWired = replace(app._messageTable, "StatusMenuVisibleCarPlay", function (msg) {
        var r = origCpWired.apply(this, arguments);
        var p = msg && msg.params && msg.params.payload;
        if (p && p.appName === "carplay") {
          cpWiredAvail = p.state === "Visible";
          notifyCarPlayStatus();
        }
        return r;
      });
    }

    applyAppsAaRow();

    return function detachSystem() {
      if (relAppsList) {
        relAppsList();
      }
      if (undoReady) {
        undoReady();
        undoReady = null;
      }
      if (undoEnable) {
        undoEnable();
        undoEnable = null;
      }
      if (undoStatus) {
        undoStatus();
        undoStatus = null;
      }
      if (undoMsgTable) {
        undoMsgTable();
        undoMsgTable = null;
      }
      if (undoCpWifi) {
        undoCpWifi();
        undoCpWifi = null;
      }
      if (undoCpWired) {
        undoCpWired();
        undoCpWired = null;
      }
      masterItem.disabled = stockDisabled;
      var tmplt = currentTemplate();
      var ctrl = tmplt && tmplt.list2Ctrl;
      var items = ctrl && ctrl.dataList && ctrl.dataList.items;
      if (items && app._currentContext && app._currentContext.ctxtId === "Applications") {
        for (var k = 0; k < items.length; k += 1) {
          if (items[k] && items[k].appData && items[k].appData.appName === "androidauto") {
            items[k].disabled = stockDisabled;
            if (isFn(ctrl.updateItems)) {
              ctrl.updateItems(k, k);
            }
            break;
          }
        }
      }
    };
  }

  function fromHome(fw, store, done) {
    if (
      active ||
      waiting ||
      fw._frameworkState !== fw._FWK_STATE_IDLE ||
      voiceActive(fw) ||
      fw.common._openConnectDialog ||
      dialogs.foreign(fw) ||
      fw.getCurrentApp() !== "system" ||
      fw.getCurrCtxtId() !== "HomeScreen"
    ) {
      return false;
    }

    var attempts = 0;
    var timer = setInterval(function () {
      var appId = fw.getCurrentApp();
      if (inTab(fw) && open(fw, store)) {
        cancel();
        done(true);
      } else if (
        ++attempts >= 40 ||
        (appId !== "system" && !settingsApp(appId)) ||
        (appId === "system" && fw.getCurrCtxtId() !== "HomeScreen") ||
        (settingsApp(appId) && fw._frameworkState === fw._FWK_STATE_IDLE && !inTab(fw))
      ) {
        cancel();
        done(false);
      }
    }, 200);

    function cancel() {
      clearInterval(timer);
      if (waiting === cancel) {
        waiting = null;
      }
    }

    waiting = cancel;
    try {
      fw.sendEventToMmui("system", "SelectSettings");
    } catch (e) {
      cancel();
      throw e;
    }
    return cancel;
  }

  return {
    open: open,
    fromHome: fromHome,
    attach: attach,
    attachSystem: attachSystem,
    validStatus: validStatus,
    blocked: function () {
      return active || waiting || (session && session.pending());
    }
  };
}());

(function (autoshow, fw, win) {
  if (!autoshow || (autoshow.loaded & 4)) {
    return;
  }
  var camera;
  var cameraShown;
  var displayOff;

  function ownerState(client) {
    return (client && client.autoshowState()) || 0;
  }

  autoshow.owner = function () {
    if (
      (fw.common && fw.common._openConnectOperation) ||
      win.__ocCompletionLoading ||
      win.__ocMaintenanceLoading ||
      document.getElementById("oc-maintenance-loader")
    ) {
      return 2;
    }
    return Math.max(
      ownerState(win.OpenConnectCompletion),
      ownerState(win.OpenConnectMaintenance),
      win.OpenConnect ? ownerState(win.OpenConnect) : 1
    );
  };

  function contextKind(id, ctx) {
    if (id === "backupparking" || /^(IntroAnimation|QuickStartLoop|Disclaimer)$/.test(ctx)) {
      return 1;
    }
    if (id === "emnavi" && ctx === "Active") {
      return 0;
    }
    if (id === "system") {
      return /^(HomeScreen|Entertainment)$/.test(ctx) ? 0 : 2;
    }
    return /^(fmradio|amradio|usbaudio|btaudio|auxin|satradio|xmaudio|cd|dvd|tv|stitcher|aharadio|pandora|dab)$/.test(id)
      ? 0
      : 2;
  }

  autoshow.check = function (focus, next) {
    var gate = autoshow.owner();
    var host = fw._currTmpltInstance;
    var id = fw.getCurrentApp();
    var common = fw.common;
    var settings = OpenConnectSettings;
    var edge = autoshow.edge();
    var ctxInfo = host && host.contextInfo;

    if (
      gate === 2 ||
      autoshow.dialogs ||
      (settings.blocked && settings.blocked()) ||
      displayOff ||
      (common && autoshow.voice(common._cachedVuiState, common))
    ) {
      return 2;
    }
    if (
      gate ||
      camera ||
      !host ||
      !ctxInfo ||
      !common ||
      !focus ||
      fw._focusStack !== focus ||
      !focus[0] ||
      focus[0].id !== id ||
      ctxInfo.uiaId !== id ||
      fw._frameworkState !== fw._FWK_STATE_IDLE ||
      !fw._browserShown
    ) {
      return 1;
    }
    var ctx = ctxInfo.ctxtId;
    var app = fw.getAppInstance(id);
    if (
      !app ||
      !app._currentContext ||
      app._currentContext.ctxtId !== ctx ||
      (next &&
        edge &&
        next._cp.seq > Math.max(edge.seq, autoshow.focus || 0) &&
        next._cp.ctx &&
        (next.uiaId !== id || next.contextSeq !== ctxInfo.contextSeq))
    ) {
      return 1;
    }
    var kind = contextKind(id, ctx);
    var old = edge && edge.origin;
    if (
      edge &&
      !kind &&
      old &&
      contextKind(old[0], old[1]) !== 1 &&
      (old[0] !== id || old[1] !== ctx || (!edge.reverse && old[2] !== ctxInfo.contextSeq))
    ) {
      return 2;
    }
    if (edge && !kind && (!old || contextKind(old[0], old[1]) === 1)) {
      edge.origin = autoshow.copy(ctxInfo);
    }
    if (edge && edge.reverse) {
      if (kind || autoshow.focus <= edge.reverse) {
        return 1;
      }
      edge.origin = autoshow.copy(ctxInfo);
      edge.reverse = 0;
    }
    return kind;
  };

  function departed(msg, edge) {
    var cp = msg && msg._cp;
    var ctx = cp && cp.ctx;
    if (!edge || !msg || msg.msgType !== "ctxtChg" || cp.seq <= edge.seq || !ctx) {
      return false;
    }
    if (ctx[0] === "backupparking" || ctx[1] === "Idle" || camera) {
      return false;
    }
    var kind = contextKind(ctx[0], ctx[1]);
    var old = edge.back || edge.origin;
    if (kind === 2) {
      return true;
    }
    if (kind === 1) {
      return false;
    }
    var wasTransient = !old || contextKind(old[0], old[1]) === 1;
    var once = (edge.reverse || wasTransient) && !edge.back;
    if (once) {
      edge.origin = edge.back = ctx;
    }
    if (wasTransient) {
      return false;
    }
    return old[0] !== ctx[0] || old[1] !== ctx[1] || (!once && old[2] !== ctx[2]);
  }

  autoshow.signal = function (msg) {
    var id = msg.msgId;
    var payload = msg.params && msg.params.payload;
    var edge = autoshow.edge();
    var cp = msg._cp;
    var ctx = cp.ctx;

    if (ctx) {
      if (ctx[0] === "backupparking") {
        if (ctx[1] === "Idle") {
          if (!cameraShown) {
            camera = null;
          }
        } else {
          if (!camera) {
            camera = cp;
          }
          if (cp.focus) {
            cameraShown = true;
          }
          if (edge && cp.seq > edge.seq) {
            edge.reverse = camera.seq;
            edge.back = null;
          }
        }
      } else {
        if (cp.focus) {
          if (camera && (cameraShown || String(ctx) !== String(camera.base))) {
            camera = null;
            cameraShown = false;
          }
          displayOff = false;
        }
        if (ctx[1] === "DisplayOff") {
          displayOff = true;
        } else if (ctx[0] === "system" && ctx[1] !== "Idle") {
          displayOff = false;
        }
        if (
          ctx[0] === "phone" &&
          !cp.focus &&
          /^(ActiveCall|IncomingCall|CallWaiting|MultipleCallWaiting|BTMultipleCall|OutgoingCall|Connecting)/.test(ctx[1])
        ) {
          autoshow.busy |= 2;
        }
      }
    }

    if (edge === cp && camera) {
      edge.reverse = camera.seq;
    }
    if (edge && cp.seq > edge.seq && msg.uiaId === "carplay" && id === "TimedSbn_CarplayConnected") {
      edge.ready = msg;
    }
    if (
      edge &&
      cp.seq > edge.seq &&
      msg.uiaId === "system" &&
      payload &&
      payload.appName === "carplay" &&
      /^(StatusMenuVisibleCarPlay|StatusMenuCarPlayWifi)$/.test(id)
    ) {
      if (id === "StatusMenuVisibleCarPlay" ? payload.state === "Visible" : payload.appStatus === "Available") {
        edge.menu = msg;
      } else if (edge.menu && edge.menu.msgId === id) {
        edge.menu = null;
      }
    }

    if (msg.uiaId === "common" && id === "vuiState" && payload) {
      autoshow.busy = (autoshow.busy & ~16) | (autoshow.voice(payload.state) ? 16 : 0);
    }
    if (msg.uiaId === "system") {
      if (id === "StatusPhoneCall" && payload && /^(Connecting|ActiveCall|IncomingCall|NoCall)$/.test(payload.phoneCallStatus)) {
        autoshow.busy = (autoshow.busy & ~1) | (payload.phoneCallStatus !== "NoCall" ? 1 : 0);
      }
      if (id === "ShowStateSBN_SiriActive") {
        autoshow.busy |= 4;
      }
      if (/^(RemoveStateSBN_SiriActive|TimedSBN_SiriError|TimedSBN_VRLoading|TimedSBN_VoiceNotSupported)$/.test(id)) {
        autoshow.busy &= ~4;
      }
    }
    if (msg.uiaId === "phone") {
      if (/^(ActiveCallInfo|ConferenceCallInfo|BTMultipleCallCP)$/.test(id)) {
        autoshow.busy |= 2;
      }
      if (id === "NoCallState") {
        autoshow.busy &= ~2;
      }
    }

    if (departed(msg, edge) || ((autoshow.busy || displayOff) && (!edge || cp.seq >= edge.seq))) {
      autoshow.cancel();
    }
  };

  autoshow.early.forEach(autoshow.signal);
  autoshow.early = null;

  autoshow.run = function (edge, inputCount, trusted, focus, next) {
    if (Date.now() >= edge.end || inputCount !== edge.k || autoshow.busy) {
      autoshow.cancel();
      return;
    }
    if (autoshow.loaded !== 7) {
      return;
    }
    var gate = autoshow.check(focus, next);
    if (gate === 2) {
      autoshow.cancel();
    }
    if (
      gate !== 0 ||
      autoshow.edge() !== edge ||
      !trusted ||
      !edge.menu ||
      !edge.menu._cp.delivered ||
      !edge.delivered ||
      !edge.ready ||
      !edge.ready._cp.delivered ||
      fw.websockets._waitMsgArray.length ||
      (autoshow.held ? autoshow.held() : autoshow.holding)
    ) {
      return;
    }
    autoshow.cancel();
    fw.sendEventToMmui("system", "SelectCarPlay");
  };

  autoshow.wrap(fw, "_processNewFwkState", null, autoshow.pump);
  autoshow.loaded |= 4;
  autoshow.pump();
}(typeof ocCarPlay === "undefined" ? null : ocCarPlay, typeof framework === "undefined" ? null : framework, window));
