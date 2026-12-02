/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Transient maintenance only. Never loads, binds or replaces installed Settings. */
// Delivery only defines this factory; the captured requesting loader starts it.
var OpenConnectMaintenanceStart = function (entry) {
  "use strict";
  if (!entry || typeof entry.current !== "function" || !entry.current()) {
    return null;
  }

  var token = entry.token;
  var port = entry.port;
  var usb = entry.role === "usb";
  if (!/^[a-f0-9]{32}$/.test(token) || (usb ? port !== 15557 : entry.role !== "completion" || port !== 15555)) {
    return null;
  }

  var boot = usb ? null : entry.boot;
  var discovery = usb && entry.discovery;
  if (
    !usb &&
    (!boot ||
      boot.notice !== "installed" ||
      !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(boot.id) ||
      !/^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/.test(boot.version))
  ) {
    return null;
  }

  var slot = usb ? "OpenConnectMaintenance" : "OpenConnectCompletion";
  var previous = window[slot];
  if (previous) {
    previous.cancel(previous.token, true);
  }

  // Dev.22 can cancel this temporary claim for a deliberate Settings write.
  // It carries no shared read/client handoff and ends at first display or close.
  function releaseDiscovery() {
    var hold = discovery;
    discovery = null;
    if (hold) {
      hold.stop = null;
      hold.cancel();
    }
  }

  if (previous && window[slot] === previous) {
    releaseDiscovery();
    return null;
  }
  if (discovery) {
    discovery.stop = close;
  }

  var ui = (function () {
    "use strict";
    var active = null;
    var own = Object.prototype.hasOwnProperty;
    var owner = {};

    function available(fw) {
      var common = fw.common;
      return (
        common &&
        fw._browserShown &&
        fw._frameworkState === fw._FWK_STATE_IDLE &&
        fw.getCurrentApp() === "system" &&
        fw.getCurrCtxtId() === "HomeScreen" &&
        !common._vuiHelpDialog &&
        !common._vuiExamplesDialog &&
        !/^(Playing Prompt|Listening|Processing|Playing Terminating Prompt)$/.test(common._cachedVuiState)
      );
    }

    function foreign(fw) {
      return (
        (fw.common._openConnectOperation && fw.common._openConnectOperation !== owner) ||
        (window.__ocUSBLoading && window.__ocUSBLoading !== owner && window.__ocUSBLoading !== discovery)
      );
    }

    function claim(fw) {
      var common = fw.common;
      if (!available(fw) || foreign(fw)) {
        return false;
      }
      common._openConnectOperation = owner;
      return true;
    }

    function release(fw) {
      if (fw.common._openConnectOperation === owner) {
        delete fw.common._openConnectOperation;
      }
      if (window.__ocUSBLoading === owner) {
        delete window.__ocUSBLoading;
      }
    }

    function show(fw, title, text, buttons, done, progress) {
      var host = fw._currTmpltInstance;
      var common = fw.common;

      function eligible() {
        return fw._currTmpltInstance === host && available(fw);
      }

      if (
        active ||
        !host ||
        !eligible() ||
        foreign(fw) ||
        common._openConnectDialog ||
        common._openConnectPage ||
        (document.querySelector && document.querySelector(".Dialog3Ctrl_Style19_NoTemplateInstance"))
      ) {
        return false;
      }

      if (typeof ocCarPlay !== "undefined" && ocCarPlay) {
        ocCarPlay.cancel();
      }

      var restores = [];
      var home = common.statusBar && common.statusBar.homeBtn;

      function replace(object, key, fn) {
        var before = object[key];
        var local = own.call(object, key);
        object[key] = fn;
        restores.push(function () {
          if (object[key] === fn) {
            if (local) {
              object[key] = before;
            } else {
              delete object[key];
            }
          }
        });
        return before;
      }

      function finish(action) {
        if (active !== dialog) {
          return;
        }
        active = null;
        if (common._openConnectDialog === dialog) {
          delete common._openConnectDialog;
        }
        while (restores.length) {
          restores.pop()();
        }
        fw.destroyControl(dialog);
        try {
          done(action);
        } catch (error) {
          log.error("Open Connect dialog: " + error);
        }
      }

      function transition() {
        finish("suspend");
        return previousTransition.apply(this, arguments);
      }

      function input(event, first) {
        if (!eligible()) {
          finish("suspend");
          return previousInput.apply(this, arguments);
        }
        if (
          progress &&
          /^(touchActive|controllerActive|cw|ccw|lostFocus|(?:goBack|select|left|right|up|down)(?:Start|Hold)?)$/.test(event)
        ) {
          return;
        }
        if (progress) {
          finish("suspend");
          return previousInput.apply(this, arguments);
        }
        if (event === "goBack") {
          finish("cancel");
          return;
        }
        if (/^(left|right|up|down)Start$/.test(event)) {
          return;
        }
        if (/^(touchActive|controllerActive|cw|ccw|select|selectStart|left|right|up|down|lostFocus)$/.test(event)) {
          if (!first) {
            dialog.handleControllerEvent(event);
          }
          return;
        }
        finish("suspend");
        return previousInput.apply(this, arguments);
      }

      var props = progress
        ? {
            contentStyle: "style27",
            fullScreen: true,
            text1: title,
            text2: text,
            meter: {
              meterType: "indeterminate",
              meterPath: "common/images/IndeterminateMeter_2.png"
            }
          }
        : {
            contentStyle: "style02",
            titleStyle: "titleStyle01",
            title: title,
            text1: text,
            initialFocus: 0,
            buttonConfig: buttons,
            defaultSelectCallback: function (control, action) {
              if (control !== dialog) {
                return;
              }
              if (!eligible()) {
                finish("suspend");
                return;
              }
              for (var key in buttons) {
                if (own.call(buttons, key) && buttons[key].appData === action) {
                  finish(action);
                  return;
                }
              }
            }
          };

      var dialog = fw.instantiateControl("system", document.body, "Dialog3Ctrl", props);
      if (!dialog) {
        return false;
      }
      active = dialog;
      common._openConnectDialog = dialog;
      releaseDiscovery();
      dialog.divElt.classList.add("Dialog3Ctrl_Style19_NoTemplateInstance");
      dialog.divElt.classList.add("Transitions_fadeIn_0_200");

      var previousInput = replace(common, "handleControllerEvent", input);
      var previousTransition = replace(common, "getCommonTransitionData", transition);

      if (progress) {
        dialog.divElt.style.top = "0px";
        var capture = function (event) {
          if (!eligible()) {
            finish("cancel");
            return;
          }
          event.preventDefault();
          event.stopImmediatePropagation();
        };
        ["mousedown", "mouseup", "click"].forEach(function (key) {
          document.addEventListener(key, capture, true);
          restores.push(function () {
            document.removeEventListener(key, capture, true);
          });
        });
        // Release pre-armed Home holds without firing callbacks.
        if (home) {
          ["selectCallback", "holdStartCallback", "holdStopCallback"].forEach(function (key) {
            replace(home.properties, key, function () {});
          });
          clearTimeout(home._holdTimeoutId);
          home._holdTimeoutId = null;
          var enabled = home._isEnabled;
          try {
            home._isEnabled = true;
            home.finishPartialActivity();
          } finally {
            home._isEnabled = enabled;
          }
        }
        ["Global.StartHelp", "Global.StartExamples"].forEach(function (key) {
          if (!common._messageTable || !common._messageTable[key]) {
            return;
          }
          var before = replace(common._messageTable, key, function () {
            finish("cancel");
            return before.apply(this, arguments);
          });
        });
        return {
          close: function () {
            finish("cancel");
          },
          update: function (action, warning) {
            if (active !== dialog) {
              return false;
            }
            if (!eligible()) {
              finish("cancel");
              return false;
            }
            if (title !== action) {
              dialog.setText1((title = action));
            }
            if (text !== warning) {
              dialog.setText2((text = warning));
            }
            return true;
          }
        };
      }

      dialog.handleControllerEvent(fw.multicontroller.getMode());
      return function () {
        finish("closed");
      };
    }

    function versionText(version) {
      if (version === undefined || version === "-") {
        return "Unavailable";
      }
      if (!/^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/.test(version)) {
        throw new TypeError("Expected a package version");
      }
      return version;
    }

    function choose(fw, installed, done, version, retained, from) {
      if (typeof installed !== "boolean") {
        throw new TypeError("Expected verified install state");
      }
      var label = installed && from && from !== "-" ? (from === version ? "Reinstall" : "Update") : "Install";
      var buttons = {
        button1: {label: "Cancel", appData: "cancel"},
        button2: {label: label, appData: "install"}
      };
      if (installed || retained) {
        buttons.button3 = {label: "Uninstall", appData: "uninstall"};
      }
      var body =
        (installed
          ? "From: " + versionText(from) + "\nTo: " + versionText(version)
          : "Version " + versionText(version) + ".") + "\nMazda Connect will restart.";
      return show(fw, label + " Open Connect?", body, buttons, done);
    }

    function message(fw, title, text, buttons, done) {
      return show(fw, title, text, buttons, done);
    }

    return {
      claim: claim,
      release: release,
      admit: function () {
        window.__ocUSBLoading = owner;
      },
      choose: choose,
      message: message,
      progress: function (fw, action, warning, suspended) {
        return show(fw, action, warning, null, suspended, true);
      },
      complete: function (fw, version, done) {
        return show(
          fw,
          "Open Connect installed",
          "Version " + versionText(version) + ".\nYou can now remove the USB drive.",
          {
            button1: {label: "Done", appData: "done"},
            button2: {label: "Open settings", appData: "settings"}
          },
          done
        );
      }
    };
  })();

  var dead = false;
  var state = null;
  var known = false;
  var busy = false;
  var feedback = false;
  var acking = false;
  var epoch = 0;
  var job;
  var dialog;
  var view;
  var timer;
  var queued = null;
  var shown = false;
  var probing = false;
  var ready = false;
  var lastReclaim = null;
  var originUSB = usb;
  var requests = [];

  function valid(answer, metadata) {
    return (
      answer &&
      answer.ok === true &&
      /^(?:-|[a-f0-9]{32}|[a-f0-9]{64})$/.test(answer.revision) &&
      ["installed", "retained", "restart", "pending"].every(function (k) {
        return typeof answer[k] === "boolean";
      }) &&
      (metadata || typeof answer.conflict === "boolean") &&
      /^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/.test(answer.version) &&
      (answer.installedVersion === undefined ||
        answer.installedVersion === "-" ||
        /^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/.test(answer.installedVersion))
    );
  }

  function proof(answer) {
    return (
      answer &&
      answer.ok === true &&
      /^[a-f0-9]{64}$/.test(answer.revision) &&
      /^[a-f0-9]{64}$/.test(answer.package) &&
      /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(answer.boot) &&
      /^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/.test(answer.installedVersion) &&
      /^(?:-|installed)$/.test(answer.notice) &&
      answer.completionReady === (answer.notice === "installed")
    );
  }

  function sameProof(a, b) {
    return (
      proof(a) &&
      a.revision === b.revision &&
      a.package === b.package &&
      a.boot === b.boot &&
      a.installedVersion === b.installedVersion
    );
  }

  function receive(answer, metadata, completion) {
    known = !!(completion ? proof(answer) : valid(answer, metadata));
    if (known) {
      state = answer;
    }
  }

  function advance() {
    epoch++;
    probing = false;
  }

  function held() {
    return !!job || feedback || acking;
  }

  function claim() {
    return !dead && !feedback && !acking && !framework.common._openConnectPage && ui.claim(framework);
  }

  function release() {
    if (!held()) {
      ui.release(framework);
    }
  }

  function close() {
    if (dead) {
      return;
    }
    dead = true;
    advance();
    clearTimeout(timer);
    queued = null;
    releaseDiscovery();
    requests.slice().forEach(function (cancelRequest) {
      cancelRequest();
    });
    closeUI();
    endView();
    job = null;
    feedback = acking = false;
    ui.release(framework);
    if (window[slot] === client) {
      window[slot] = null;
    }
    lastReclaim = null;
    if (window.ocCarPlay) {
      ocCarPlay.pump();
    }
  }

  function cancel(value, replace) {
    if (value !== token) {
      return;
    }
    if ((job && job.sent && !(job.phase === "unresolved" && (replace || !entry.current()))) || feedback || acking) {
      return;
    }
    close();
  }

  function closeUSB() {
    if (held()) {
      return;
    }
    post(
      "dismiss",
      ["usb", "-", "-"],
      function () {
        close();
      },
      3000
    );
  }

  function session(done) {
    post(
      "status",
      ["session", "-", "-"],
      function (answer) {
        done(answer && answer.ok === true && typeof answer.closed === "boolean" ? !answer.closed : null);
      },
      3000
    );
  }

  function post(op, args, done, ms, intent) {
    if (dead) {
      return;
    }
    intent = intent === undefined ? epoch : intent;
    var xhr = new XMLHttpRequest();
    var answered = false;

    function cancelRequest() {
      finish(null);
      xhr.abort();
    }

    requests.push(cancelRequest);
    var deadline = setTimeout(cancelRequest, ms || 185000);

    function finish(answer) {
      if (answered) {
        return;
      }
      answered = true;
      clearTimeout(deadline);
      var index = requests.indexOf(cancelRequest);
      if (index !== -1) {
        requests.splice(index, 1);
      }
      if (dead || intent !== epoch) {
        return;
      }
      if (op !== "restart" && op !== "dismiss" && !(op === "status" && args && args[0] === "session")) {
        receive(
          answer,
          originUSB && op === "status" && args && args[0] === "settings",
          op === "status" && args && args[0] === "completion"
        );
      }
      done(answer);
    }

    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) {
        return;
      }
      var answer = null;
      try {
        if (xhr.status === 200) {
          answer = JSON.parse(xhr.responseText);
        }
      } catch (ignore) {}
      finish(answer);
    };

    try {
      xhr.open("POST", "http://127.0.0.1:" + port + "/control", true);
      xhr.setRequestHeader("Content-Type", "text/plain");
      var rev = op === "status" || !state ? "-" : state.revision;
      xhr.send([token, rev, op].concat(args || ["-", "-", "-"]).join("|"));
    } catch (error) {
      finish(null);
    }
  }

  function read(done, until, intent, purpose) {
    intent = intent === undefined ? epoch : intent;
    if (intent !== epoch || dead) {
      return;
    }
    var left = until - Date.now();
    if (left <= 0) {
      done(null);
      return;
    }
    post(
      "status",
      purpose ? [purpose, "-", "-"] : null,
      function (answer) {
        if ((answer && answer.error === "busy") || !answer) {
          setTimeout(function () {
            read(done, until, intent, purpose);
          }, Math.min(500, Math.max(0, until - Date.now())));
        } else {
          done(answer);
        }
      },
      left,
      intent
    );
  }

  function later() {
    clearTimeout(timer);
    if (!dead) {
      timer = setTimeout(wake, 1000);
    }
  }

  function closeUI() {
    var closeDialog = dialog;
    dialog = null;
    if (closeDialog) {
      closeDialog();
    }
  }

  function endView() {
    var old = view;
    view = null;
    if (old) {
      old.close();
    }
  }

  function message(title, text, hold, defer) {
    if (hold) {
      feedback = true;
    }
    queued = function () {
      if (!job && (framework.getCurrentApp() !== "system" || framework.getCurrCtxtId() !== "HomeScreen")) {
        return false;
      }
      return ui.message(
        framework,
        title,
        text,
        {button1: {label: "OK", appData: "done"}},
        function (action) {
          dialog = null;
          if (hold) {
            if (action === "done") {
              feedback = false;
              if (boot) {
                close();
              } else {
                release();
              }
            } else if (action !== "closed") {
              message(title, text, hold, 1);
            }
          } else if ((action === "done" || action === "cancel") && !job) {
            if (originUSB) {
              closeUSB();
            } else if (boot) {
              close();
            }
          } else if (action === "suspend") {
            message(title, text, hold, 1);
          }
        }
      );
    };
    if (defer) {
      later();
    } else {
      wake();
    }
  }

  function dismiss(done) {
    if (acking) {
      return;
    }
    if (!claim()) {
      shown = false;
      return;
    }
    acking = true;
    var intent = epoch;
    var until = Date.now() + 12000;
    var confirmation = state;

    function finish(ok) {
      acking = false;
      if (ok) {
        state.notice = "-";
      } else {
        shown = false;
        if (!complete()) {
          message("Unable to confirm", "Open Mazda Settings again.", true);
        }
      }
      release();
      if (ok) {
        close();
        if (done) {
          done();
        }
      } else {
        wake();
      }
    }

    function send() {
      if (dead || intent !== epoch) {
        return;
      }
      var left = until - Date.now() - 6000;
      if (left <= 0) {
        finish(false);
        return;
      }
      post(
        "dismiss",
        null,
        function (answer) {
          if (answer && answer.ok === true) {
            finish(true);
          } else if (answer && answer.ok === false && answer.error === "busy") {
            var wait = until - Date.now() - 6000;
            if (wait <= 0) {
              finish(false);
            } else {
              setTimeout(send, Math.min(500, wait));
            }
          } else if (answer && answer.ok === false) {
            known = false;
            finish(false);
          } else {
            read(
              function (fresh) {
                var matched = sameProof(fresh, confirmation);
                if (!matched) {
                  known = false;
                }
                finish(!!(matched && fresh.notice === "-"));
              },
              until,
              intent,
              "completion"
            );
          }
        },
        left,
        intent
      );
    }

    send();
  }

  function activeJob() {
    return !!(job && job.phase !== "unresolved");
  }

  function reclaimOverlay(fw) {
    if (!activeJob() || !fw || typeof fw.sendEventToMmui !== "function") {
      return false;
    }
    var app = "";
    try {
      app = typeof fw.getCurrentApp === "function" ? fw.getCurrentApp() : "";
    } catch (e) {
      return false;
    }
    var top = fw._focusStack && fw._focusStack[0] && fw._focusStack[0].id;
    if (
      app === "backupparking" ||
      top === "backupparking" ||
      app === "phone" ||
      top === "phone" ||
      app === "mobile911" ||
      top === "mobile911"
    ) {
      return false;
    }
    if (app === "carplay" || top === "carplay" || app === "androidauto" || top === "androidauto") {
      if (window.ocCarPlay) {
        ocCarPlay.cancel();
      }
      var now = Date.now();
      if (lastReclaim === null || now - lastReclaim >= 1000) {
        lastReclaim = now;
        try {
          fw.sendEventToMmui("common", "Global.IntentHome");
        } catch (e) {
          return false;
        }
      }
      return true;
    }
    return false;
  }

  function paint() {
    var action =
      job.phase === "restart"
        ? "Restarting Mazda Connect"
        : job.phase === "checking"
          ? "Checking Open Connect"
          : job.action;
    var warning = originUSB ? "Do not remove the USB drive\nor turn off the car." : "Do not turn off the car.";
    if (view && !view.update(action, warning)) {
      view = null;
    }
    if (!view) {
      view = ui.progress(framework, action, warning, function (reason) {
        view = null;
        if (reason === "suspend" && !dead && activeJob()) {
          clearTimeout(timer);
          timer = setTimeout(wake, 50);
        }
      });
    }
    return !!view;
  }

  function end() {
    job = null;
    busy = false;
    lastReclaim = null;
    endView();
    release();
  }

  function refuse(lost) {
    if (lost) {
      known = false;
    }
    endView();
    if (lost) {
      job.phase = "unresolved";
    } else {
      job = null;
      busy = false;
      lastReclaim = null;
      release();
    }
    message(
      lost ? "Unable to confirm the change" : "Unable to finish",
      (lost ? "Restart Mazda Connect before making more changes." : "Check your settings before trying again.") +
        (lost && originUSB ? "\nKeep the USB drive connected until restart." : "")
    );
  }

  function budget() {
    if (!job.until) {
      job.until = Date.now() + 12000;
    }
    return job.until;
  }

  function restart() {
    if (job.restartSent) {
      return;
    }
    job.phase = "restart";
    if (!paint()) {
      return;
    }
    job.restartSent = true;
    var current = job;
    // Restart admission starts at this send, independently of prior readback.
    job.until = Date.now() + 12000;
    post(
      "restart",
      null,
      function (answer) {
        if (answer && answer.ok === true && answer.restarting === true) {
          setTimeout(function () {
            if (job === current) {
              refuse(true);
            }
          }, 12000);
        } else {
          reconcile(answer);
        }
      },
      12000
    );
  }

  function changed(answer) {
    if (!valid(answer) || answer.pending || answer.conflict) {
      return false;
    }
    var old = job.before;
    if (job.op === "uninstall") {
      return !answer.installed && !answer.retained && answer.revision === "-";
    }
    if (job.op === "install") {
      return (
        answer.installed &&
        answer.installedVersion === job.target &&
        answer.notice === "installed" &&
        answer.revision !== old.revision &&
        (!old.installed || (old.installedVersion && old.installedVersion !== "-" && old.installedVersion !== job.target))
      );
    }
    return false;
  }

  function reconcile(answer) {
    job.phase = "checking";
    paint();
    read(function (fresh) {
      if (answer && answer.ok === false) {
        refuse(!valid(fresh) || fresh.pending);
      } else if (answer === null && !job.restartSent && changed(fresh)) {
        restart();
      } else {
        refuse(true);
      }
    }, budget());
  }

  function drive() {
    if (!job || job.phase !== "waiting") {
      return;
    }
    if (job.op !== "recover" && (state.revision !== job.before.revision || state.version !== job.target)) {
      end();
      return;
    }
    if (!paint()) {
      return;
    }
    job.sent = true;
    job.phase = "writing";
    // Dev.22 already honors this foreign claim before sending a Settings write.
    ui.admit();
    post(job.op, null, function (answer) {
      if (answer && answer.error === "session_closed") {
        close();
        return;
      }
      if (!valid(answer)) {
        reconcile(answer);
        return;
      }
      if (job.op === "install" || job.op === "uninstall" || answer.restart) {
        restart();
      } else if (boot) {
        close();
      } else {
        end();
      }
    });
  }

  function run(op) {
    if (busy || !state || !entry.current() || !claim()) {
      return false;
    }
    busy = true;
    advance();
    var verb =
      state.installed && state.installedVersion && state.installedVersion !== "-"
        ? state.installedVersion === state.version
          ? "Reinstalling"
          : "Updating"
        : "Installing";
    job = {
      op: op,
      before: state,
      target: state.version,
      phase: "waiting",
      sent: false,
      restartSent: false,
      action:
        op === "uninstall"
          ? "Removing Open Connect"
          : op === "recover"
            ? "Applying changes"
            : verb + " Open Connect"
    };
    queued = null;
    closeUI();
    drive();
    wake();
    return true;
  }

  function choose() {
    usb = false;
    var revision = state.revision;
    var target = state.version;
    queued = function () {
      return ui.choose(
        framework,
        state.installed,
        function (action) {
          dialog = null;
          if (state.revision !== revision || state.version !== target) {
            return;
          }
          if (action === "install" || action === "uninstall") {
            run(action);
          } else if (action === "cancel") {
            closeUSB();
          } else if (action === "suspend") {
            choose();
            later();
          }
        },
        state.version,
        state.retained,
        state.installedVersion
      );
    };
  }

  function complete() {
    return (
      known &&
      boot &&
      proof(state) &&
      state.boot === boot.id &&
      state.installedVersion === boot.version &&
      state.notice === "installed" &&
      state.completionReady === true
    );
  }

  function wake() {
    clearTimeout(timer);
    if (dead) {
      return;
    }
    if (!entry.current()) {
      cancel(token);
      if (dead) {
        return;
      }
    }
    if (!window.framework) {
      timer = setTimeout(wake, 250);
      return;
    }
    if (reclaimOverlay(framework)) {
      timer = setTimeout(wake, 250);
      return;
    }
    if (!framework._browserShown) {
      timer = setTimeout(wake, 250);
      return;
    }
    if (job) {
      if (job.phase === "waiting") {
        drive();
      } else if (job.phase === "restart" && !job.restartSent) {
        restart();
      } else if (job.phase !== "unresolved") {
        paint();
      }
    }
    if (!job && known && state.pending && !completionWaiting()) {
      run("recover");
    }
    if (boot && /settings$/.test(framework.getCurrentApp()) && !held()) {
      close();
      return;
    }
    if (!job && boot && !shown && complete() && !queued && !dialog) {
      queued = function () {
        if (!complete()) {
          return false;
        }
        return ui.complete(framework, state.installedVersion, function (action) {
          dialog = null;
          if (action === "done" || action === "settings") {
            dismiss(
              action === "settings"
                ? function () {
                    var settings = window.OpenConnect;
                    if (settings && settings.openSettings) {
                      settings.openSettings();
                    }
                  }
                : null
            );
          } else if (action !== "closed") {
            shown = false;
            later();
          }
        });
      };
      shown = true;
    }
    if (usb && !busy && state && !dialog && !queued) {
      choose();
    }
    if (queued && !dialog && (!originUSB || !completionWaiting()) && entry.current()) {
      var opened = queued();
      if (opened) {
        queued = null;
        dialog = opened;
      }
    }
    if (!probing && originUSB && !(job && job.phase === "unresolved")) {
      probing = true;
      session(function (live) {
        probing = false;
        if (live !== true) {
          cancel(token);
        }
      });
    }
    if (queued || !job || job.phase !== "unresolved") {
      later();
    } else {
      clearTimeout(timer);
    }
  }

  function completionWaiting() {
    var settings = window.OpenConnect;
    return (
      originUSB &&
      (window.__ocCompletionLoading ||
        window.OpenConnectCompletion ||
        (settings && settings.openSettings && settings.autoshowState() === 2))
    );
  }

  var client = {
    token: token,
    close: close,
    cancel: cancel,
    busy: function () {
      return !!((job && job.sent && job.phase !== "unresolved") || feedback || acking);
    },
    protected: function () {
      return !!((job && job.sent) || feedback || acking);
    },
    autoshowState: function () {
      return held() || dialog || queued || (!shown && complete()) ? 2 : !ready ? 1 : 0;
    }
  };

  function prepared(answer) {
    if (boot && answer && answer.error === "operation_pending") {
      // Recovery still consumes the full maintenance contract, with visible progress.
      read(
        function (fresh) {
          if (valid(fresh) && fresh.pending) {
            ready = true;
            wake();
          } else {
            close();
          }
        },
        Date.now() + 12000,
        epoch,
        "settings"
      );
      return;
    }
    if (!(boot ? proof(answer) : valid(answer, originUSB))) {
      if (boot) {
        if (window.ocCarPlay) {
          ocCarPlay.cancel();
        }
        close();
      } else {
        message("Unable to finish", "Open Connect could not be reached. Check the connection before trying again.");
      }
      return;
    }
    ready = true;
    if (boot && !complete()) {
      if (window.ocCarPlay) {
        ocCarPlay.cancel();
      }
      close();
      return;
    }
    wake();
  }

  function begin() {
    if (boot) {
      if (!framework._browserShown) {
        timer = setTimeout(begin, 250);
        return;
      }
      read(prepared, Date.now() + 35000, epoch, "completion");
    } else {
      session(function (live) {
        if (live !== true) {
          close();
          return;
        }
        read(
          function (answer) {
            session(function (stillLive) {
              if (stillLive === true) {
                prepared(answer);
              } else {
                close();
              }
            });
          },
          Date.now() + 65000,
          epoch,
          "settings"
        );
      });
    }
  }

  window[slot] = client;
  begin();
  return dead ? null : client;
};
