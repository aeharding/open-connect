/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Boot-selected Settings. */
var OpenConnect = (function () {
  "use strict";

  function meta(name) {
    return document.querySelector('meta[name="open-connect-' + name + '"]');
  }

  function attr(name, key) {
    var el = meta(name);
    return el && el.getAttribute(key || "content");
  }

  var TOK = /^[a-f0-9]{32}$/;
  var VER = /^[0-9]+(?:\.[0-9]+){1,3}(?:[-.][a-zA-Z0-9.-]+)?$/;
  var VUI = /^(Playing Prompt|Listening|Processing|Playing Terminating Prompt)$/;

  function ctrl(body, done, ms) {
    var xhr = new XMLHttpRequest();
    var answered = false;
    var deadline = setTimeout(function () {
      finish(null, 0);
      xhr.abort();
    }, ms || 185000);

    function finish(answer, code) {
      if (answered) {
        return;
      }
      answered = true;
      clearTimeout(deadline);
      done(answer, code);
    }

    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) {
        return;
      }
      var answer = null;
      var code = 0;
      try {
        code = xhr.status;
        if (code === 200) {
          answer = JSON.parse(xhr.responseText);
        }
      } catch (ignore) {}
      finish(answer, code);
    };

    try {
      xhr.open("POST", "http://127.0.0.1:15555/control", true);
      xhr.setRequestHeader("Content-Type", "text/plain");
      xhr.send(body);
    } catch (error) {
      finish(null, 0);
    }

    return function () {
      finish(null, 0);
      xhr.abort();
    };
  }

  var api = (function () {
    if (window.OpenConnect) {
      return window.OpenConnect;
    }
    var token = attr("token");
    var version = attr("version");
    if (!TOK.test(token) || !VER.test(version)) {
      return null;
    }

    var base = "file:///tmp/open-connect/feature/";
    var state = null;
    var known = false;
    var busy = false;
    var saving = false;
    var pending = false;
    var epoch = 0;
    var timer;
    var dialog;
    var view;
    var app;
    var detach;
    var sysApp;
    var detachSys;
    var ui;
    var menus;
    var job;
    var queued = null;
    var refresh = null;
    var openIntent = null;
    var openTimer;

    function valid(answer) {
      return menus && menus.validStatus(answer);
    }

    function receive(answer) {
      known = !!valid(answer);
      if (known) {
        state = answer;
      }
    }

    function advance() {
      refresh = null;
      epoch++;
    }

    function values() {
      return known && state.installed && !state.pending && !state.conflict ? state : null;
    }

    function held() {
      return !!job || pending || !!refresh || !!(menus && menus.blocked());
    }

    function claim() {
      return !(job && (!saving || job.phase === "unresolved")) && ui.claim(framework);
    }

    function release() {
      if (!job && !pending && ui) {
        ui.release(framework);
      }
    }

    function autoshow() {
      return openIntent || held() || dialog || view ? 2 : !menus || (state && !known) ? 1 : 0;
    }

    function post(op, args, done, ms, intent) {
      intent = intent === undefined ? epoch : intent;
      var rev = op === "status" || !state ? "-" : state.revision;
      var payload = [token, rev, op].concat(args || ["-", "-", "-"]).join("|");
      ctrl(
        payload,
        function (answer, code) {
          if (intent !== epoch) {
            return;
          }
          if (op !== "restart") {
            receive(answer);
          }
          done(answer, code);
        },
        ms
      );
    }

    function read(done, until, intent, fast) {
      intent = intent === undefined ? epoch : intent;
      if (intent !== epoch) {
        return;
      }
      var left = until - Date.now();
      if (left <= 0) {
        done(null);
        return;
      }
      post(
        "status",
        fast ? ["settings", "-", "-"] : null,
        function (answer, code) {
          if (fast && code === 400) {
            read(done, until, intent, false);
            return;
          }
          if ((answer && answer.error === "busy") || !answer) {
            var wait = until - Date.now();
            if (wait <= 0) {
              done(null);
              return;
            }
            setTimeout(function () {
              read(done, until, intent, fast);
            }, Math.min(500, wait));
          } else {
            done(answer);
          }
        },
        left,
        intent
      );
    }

    function closeUI() {
      var close = dialog;
      dialog = null;
      if (close) {
        close();
      }
    }

    function endView() {
      var old = view;
      view = null;
      if (old) {
        old.close();
      }
    }

    function message(title, text) {
      queued = function () {
        return ui.message(
          framework,
          title,
          text,
          {button1: {label: "OK", appData: "done"}},
          function () {
            dialog = null;
          }
        );
      };
      wake();
    }

    function paint() {
      var action =
        job.phase === "restart" || job.op === "restart"
          ? "Restarting Mazda Connect"
          : job.phase === "checking"
            ? "Checking Open Connect"
            : "Removing Open Connect";
      var warning = "Do not turn off the car.";
      if (view && !view.update(action, warning)) {
        view = null;
      }
      if (!view) {
        view = ui.progress(framework, action, warning, function () {
          view = null;
        });
      }
      return !!view;
    }

    function end(actual, unacked) {
      var reply = job.reply;
      job = null;
      busy = saving = false;
      endView();
      release();
      if (reply) {
        reply(actual, unacked);
      }
    }

    function refuse(lost, restartRequired) {
      if (lost) {
        known = false;
      }
      var reply = job.reply;
      endView();
      if (lost) {
        job.phase = "unresolved";
        job.reply = null;
      } else {
        job = null;
        busy = saving = false;
        release();
      }
      if (reply) {
        reply(null, lost || restartRequired ? "restart" : true);
        return;
      }
      message(
        lost ? "Unable to confirm the change" : "Unable to finish",
        lost
          ? "Restart Mazda Connect before making more changes."
          : "Check your settings before trying again."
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
      if (job.op === "set") {
        var key = job.args[0];
        var wanted = Number(job.args[2]);
        var camel = key.replace(/-([a-z])/g, function (_, ch) {
          return ch.toUpperCase();
        });
        var value = answer[camel];
        (answer.services || []).forEach(function (row) {
          if (row.id === key) {
            value = row.saved;
          }
        });
        return answer.installed && answer.revision !== old.revision && value === wanted;
      }
      if (job.op === "import") {
        return job.args
          ? answer.installed && answer.revision !== old.revision
          : /^[a-f0-9]{64}$/.test(answer.key) && answer.key !== old.key && answer.revision !== old.revision;
      }
      return false;
    }

    function reconcile(answer) {
      job.phase = "checking";
      if (!saving) {
        paint();
      }
      read(function (fresh) {
        if (answer && answer.ok === false) {
          refuse(!valid(fresh) || fresh.pending, answer.error === "restart_required");
        } else if (answer === null && !job.restartSent && changed(fresh)) {
          if (saving) {
            end(values(), "reconciled");
          } else {
            restart();
          }
        } else {
          refuse(true);
        }
      }, budget());
    }

    function drive() {
      if (!job || job.phase !== "waiting") {
        return;
      }
      if (state.revision !== job.before.revision || state.version !== job.target) {
        end(null);
        return;
      }
      if (!saving && !paint()) {
        return;
      }
      if (job.op === "restart") {
        restart();
        return;
      }
      job.phase = "writing";
      post(job.op, job.args, function (answer) {
        if (!valid(answer)) {
          reconcile(answer);
          return;
        }
        if (saving) {
          end(values());
        } else if (job.op === "uninstall" || answer.restart) {
          restart();
        } else {
          end(null);
        }
      });
    }

    function run(op, args, reply, leave) {
      if (busy || !state || !claim()) {
        if (reply) {
          reply(null);
        }
        return false;
      }
      busy = true;
      saving = !!reply;
      openIntent = null;
      clearTimeout(openTimer);
      advance();
      job = {
        op: op,
        args: args,
        before: state,
        target: state.version,
        reply: reply,
        phase: "waiting",
        restartSent: false
      };
      queued = null;
      closeUI();
      if (leave) {
        leave();
      }
      drive();
      wake();
      return true;
    }

    var store = {
      version: version,
      read: values,
      pending: function (value) {
        if (value && !claim()) {
          return false;
        }
        pending = value;
        release();
        return true;
      },
      refresh: function (reply, until) {
        if (busy || pending) {
          reply(saving && !!values());
          return;
        }
        if (refresh) {
          refresh.push(reply);
          return;
        }
        advance();
        var waits = (refresh = [reply]);
        var intent = epoch;
        read(
          function () {
            if (intent !== epoch) {
              return;
            }
            refresh = null;
            waits.forEach(function (fn) {
              if (intent === epoch) {
                fn(!!values());
              }
            });
          },
          until || Date.now() + 12000,
          intent,
          true
        );
      },
      unavailable: function () {
        if (dialog || queued || menus.blocked()) {
          return;
        }
        dialog = ui.message(
          framework,
          "Settings unavailable",
          job && job.phase === "unresolved"
            ? "Restart Mazda Connect before making more changes."
            : "Open Connect could not be reached. Try again.",
          {button1: {label: "OK", appData: "done"}},
          function () {
            dialog = null;
          }
        );
      },
      write: function (key, from, to, reply) {
        run("set", [key, String(from), String(to)], reply);
      },
      importKey: function (reply) {
        run("import", null, reply);
      },
      exportPrefs: function (reply) {
        run("export", ["prefs", "-", "-"], reply);
      },
      exportDiag: function (reply) {
        run("export", ["diag", "-", "-"], reply);
      },
      importPrefs: function (reply) {
        run("import", ["prefs", "-", "-"], reply);
      },
      uninstall: function (leave) {
        return run("uninstall", null, null, leave);
      },
      busy: function () {
        return busy || pending;
      },
      aaDevices: function (reply) {
        if (typeof reply !== "function") {
          return null;
        }
        return ctrl(
          token + "|-|aa|devices|-|-",
          function (answer) {
            reply(answer && answer.ok === true && Array.isArray(answer.devices) ? answer : null);
          },
          10000
        );
      },
      aaConnect: function (id, reply) {
        if (typeof reply !== "function") {
          return null;
        }
        if (typeof id !== "number" || Math.floor(id) !== id || !(id > 0 && id < 100)) {
          reply(null);
          return null;
        }
        return ctrl(
          token + "|-|aa|connect|" + id + "|-",
          function (answer) {
            reply(answer && answer.ok === true ? answer : null);
          },
          28000
        );
      },
      aaDisconnect: function (id, reply) {
        if (typeof reply !== "function") {
          return null;
        }
        if (typeof id !== "number" || Math.floor(id) !== id || !(id > 0 && id < 100)) {
          reply(null);
          return null;
        }
        return ctrl(
          token + "|-|aa|disconnect|" + id + "|-",
          function (answer) {
            reply(answer && answer.ok === true ? answer : null);
          },
          8000
        );
      },
      restart: function (leave) {
        return values() && state.restart && !pending && run("restart", null, null, leave);
      }
    };

    function openSettings() {
      if (openIntent) {
        return true;
      }
      if (!homeAvailable() || held()) {
        return false;
      }
      var host = framework._currTmpltInstance;
      var intent = (openIntent = {
        host: host,
        seq: host.contextInfo && host.contextInfo.contextSeq,
        until: Date.now() + 12000
      });
      openTimer = setTimeout(function () {
        if (openIntent === intent) {
          openIntent = null;
        }
      }, 12000);
      openWhenReady();
      return true;
    }

    function homeAvailable() {
      var common = framework.common;
      return (
        framework._browserShown &&
        framework._frameworkState === framework._FWK_STATE_IDLE &&
        framework._currTmpltInstance &&
        framework.getCurrentApp() === "system" &&
        framework.getCurrCtxtId() === "HomeScreen" &&
        common &&
        !common._openConnectDialog &&
        !common._openConnectPage &&
        !common._openConnectOperation &&
        !common._vuiHelpDialog &&
        !common._vuiExamplesDialog &&
        !VUI.test(common._cachedVuiState) &&
        !document.querySelector(".Dialog3Ctrl_Style19_NoTemplateInstance")
      );
    }

    function openWhenReady() {
      var intent = openIntent;
      if (!intent || !menus) {
        return;
      }

      function current(timed) {
        return (
          openIntent === intent &&
          (!timed || Date.now() <= intent.until) &&
          homeAvailable() &&
          framework._currTmpltInstance === intent.host &&
          (!intent.host.contextInfo || intent.host.contextInfo.contextSeq === intent.seq)
        );
      }

      if (!current(true) || held()) {
        openIntent = null;
        clearTimeout(openTimer);
        return;
      }

      function open(ok) {
        var active = current(false);
        if (openIntent === intent) {
          openIntent = null;
          clearTimeout(openTimer);
        }
        if (!active) {
          return;
        }
        if (ok) {
          if (Date.now() <= intent.until) {
            menus.fromHome(framework, store, function () {});
          }
        } else {
          store.unavailable();
        }
      }

      if (values()) {
        open(true);
      } else {
        clearTimeout(openTimer);
        openTimer = setTimeout(function () {
          if (openIntent === intent) {
            openIntent = null;
          }
        }, Math.max(1, intent.until - Date.now()) + 250);
        store.refresh(open, intent.until);
      }
    }

    function bind() {
      var current = framework.getAppInstance("syssettings");
      if (current && current._contextTable && current._contextTable.SystemTab && current !== app) {
        if (detach) {
          detach();
        }
        app = current;
        detach = menus.attach(framework, app, store);
      }
      var sys = framework.getAppInstance("system");
      if (
        sys &&
        sys._contextTable &&
        sys._contextTable.Applications &&
        sys !== sysApp &&
        typeof menus.attachSystem === "function"
      ) {
        if (detachSys) {
          detachSys();
        }
        sysApp = sys;
        detachSys = menus.attachSystem(framework, sysApp, store);
      }
    }

    function wake() {
      clearTimeout(timer);
      if (!window.framework || !framework._browserShown) {
        timer = setTimeout(wake, 250);
        return;
      }
      if (job) {
        if (job.phase === "waiting") {
          drive();
        } else if (job.phase === "restart" && !job.restartSent) {
          restart();
        } else if (!saving && job.phase !== "unresolved") {
          paint();
        }
      }
      if (queued && !dialog) {
        var opened = queued();
        if (opened) {
          queued = null;
          dialog = opened;
        }
      }
      clearTimeout(timer);
      if (queued || (job && job.phase !== "unresolved")) {
        timer = setTimeout(wake, 250);
      }
    }

    function load(name, next) {
      utility.loadScript(base + name + ".js", null, next);
    }

    load("dialog", function () {
      ui = OpenConnectInstaller;
      load("settings", function () {
        menus = OpenConnectSettings;
        var initialize = framework._initApp;
        if (initialize) {
          framework._initApp = function (id) {
            var result = initialize.apply(this, arguments);
            if (id === "syssettings" || id === "system") {
              bind();
            }
            return result;
          };
        }
        bind();
        if (window.ocCarPlay) {
          ocCarPlay.pump();
        }
        openWhenReady();
      });
    });

    return {
      protected: held,
      autoshowState: autoshow,
      openSettings: openSettings
    };
  }());

  /* OC_USB_OFFER_V1: USB entry observes Mazda's existing connection callback.
   * This bootstrap never inspects or changes the installed Settings client. */
  (function () {
    var token = attr("token");
    var fw = window.framework;
    if (!fw || !TOK.test(token) || window.__ocUSBReceiver) {
      return;
    }
    window.__ocUSBReceiver = true;

    var generation = 0;
    var until = 0;
    var retry = 500;
    var timer;
    var abort;
    var bound;
    var lastToken;
    var loading;

    function stop() {
      clearTimeout(timer);
      if (abort) {
        var old = abort;
        abort = null;
        old();
      }
    }

    function start(wait) {
      generation++;
      stop();
      retry = 500;
      until = wait ? Date.now() + 65000 : 0;
      read(generation);
    }

    function launch(media) {
      if (media.token === lastToken) {
        return false;
      }
      lastToken = media.token;
      var loaderId = "oc-maintenance-loader";
      function removeNode(node) {
        if (node && node.parentNode) {
          node.parentNode.removeChild(node);
        }
      }
      removeNode(loading);
      removeNode(document.getElementById(loaderId));
      var node;
      var done = false;
      var deadline = setTimeout(function () {
        done = true;
        removeNode(node);
      }, 65000);
      utility.loadScript(
        "file:///tmp/open-connect/sessions/" + media.session + "/loader.js",
        {id: loaderId, ocToken: media.token, ocPort: 15557},
        function () {
          clearTimeout(deadline);
          if (
            !done &&
            loading === node &&
            node === document.getElementById(loaderId) &&
            typeof window.OpenConnectUSBStart === "function"
          ) {
            OpenConnectUSBStart(node);
          } else {
            removeNode(node);
          }
        }
      );
      node = document.getElementById(loaderId);
      loading = node;
      return true;
    }

    function read(intent) {
      var left = until ? until - Date.now() : 3000;
      if (left <= 0) {
        return;
      }
      var settled = false;
      var cancel = ctrl(
        token + "|-|status|media|-|-",
        function (answer) {
          settled = true;
          if (intent !== generation) {
            return;
          }
          abort = null;
          var media = answer && answer.ok === true && answer.media;
          if (
            media &&
            typeof media.session === "string" &&
            typeof media.token === "string" &&
            /^session-[a-zA-Z0-9]{6}$/.test(media.session) &&
            TOK.test(media.token)
          ) {
            if (launch(media)) {
              until = 0;
              return;
            }
          }
          if (Date.now() < until) {
            timer = setTimeout(function () {
              read(intent);
            }, Math.min(retry, until - Date.now()));
            retry = Math.min(retry * 2, 2000);
          }
        },
        Math.min(3000, left)
      );
      if (!settled && intent === generation) {
        abort = cancel;
      }
    }

    function bind() {
      var app = fw.getAppInstance("usbaudio");
      var table = app && app._messageTable;
      if (!table || app === bound || typeof table.TimedSbn_ConnectionStatus !== "function") {
        return;
      }
      bound = app;
      var original = table.TimedSbn_ConnectionStatus;
      table.TimedSbn_ConnectionStatus = function (message) {
        var result = original.apply(this, arguments);
        var payload = message && message.params && message.params.payload;
        if (payload && payload.status === "Connected" && payload.type === "UMASS" && /^[AB]$/.test(payload.usb)) {
          start(true);
        }
        return result;
      };
      var devices = app._connectedDevs;
      if (
        devices &&
        [devices.A, devices.B].some(function (dev) {
          return dev && dev.deviceId && dev.type === "UMASS";
        })
      ) {
        start(true);
      }
    }

    var initialize = fw._initApp;
    fw._initApp = function (id) {
      var result = initialize.apply(this, arguments);
      if (id === "usbaudio") {
        bind();
      }
      return result;
    };
    bind();
    if (!generation) {
      start(false);
    }
  }());

  /* Native CarPlay / Android Auto SBN transport differentiation (#392). */
  (function () {
    var fw = typeof framework !== "undefined" && framework;
    if (!fw || window.__ocToastTransport) {
      return;
    }
    window.__ocToastTransport = true;

    var ICON_USB = "apps/carplay/images/IcnSbnUSB.png";
    var ICON_WIFI = "common/images/icons/IcnListWifi_04.png";
    var token = attr("token");
    var hasToken = TOK.test(token);

    var cpTransport = null;
    var lastCpTransport = null;
    var pendingCpType = null;
    var liveCpSbn = null;
    var lastAaTransport = null;
    var aaPending = {};
    var aaSeq = 0;
    var rawStartSbn = null;

    function cloneProps(props) {
      var out = {};
      var key;
      for (key in props) {
        if (Object.prototype.hasOwnProperty.call(props, key)) {
          out[key] = props[key];
        }
      }
      return out;
    }

    function isEnglishLocale() {
      var loc = fw.localize;
      var lang = "";
      if (!loc) {
        return true;
      }
      try {
        lang = typeof loc.getCurrentLanguage === "function" ? loc.getCurrentLanguage() : loc._currentLang;
      } catch (ignore) {
        return true;
      }
      return !lang || /^en(?:[_-]|$)/i.test(lang);
    }

    function transportSuffix(transport) {
      if (isEnglishLocale()) {
        return transport === "wireless" ? " (Wireless)" : " (Wired)";
      }
      return transport === "wireless" ? " (Wi-Fi)" : " (USB)";
    }

    function formatProps(uiaId, props, transport, withIcon) {
      if (!props || (transport !== "wired" && transport !== "wireless")) {
        return props;
      }
      var out = cloneProps(props);
      var base = "";
      if (props.text1Id && fw.localize && typeof fw.localize.getLocStr === "function") {
        try {
          base = fw.localize.getLocStr(uiaId, props.text1Id, props.text1SubMap);
        } catch (ignore) {
          base = "";
        }
        if (typeof base === "string" && base.length > 0 && base !== props.text1Id) {
          /* Empty string (not delete) overwrites cached text1Id during live setSbnConfig updates. */
          out.text1Id = "";
          out.text1 = base + transportSuffix(transport);
        }
      } else if (!props.text1Id && typeof props.text1 === "string" && props.text1.length > 0) {
        out.text1 = props.text1 + transportSuffix(transport);
      }
      if (withIcon) {
        out.imagePath1 = transport === "wireless" ? ICON_WIFI : ICON_USB;
      }
      return out;
    }

    function parseCpType(msg) {
      var payload = msg && msg.params && msg.params.payload;
      if (!payload) {
        return null;
      }
      if (payload.type === 0 || payload.type === "0") {
        return "wired";
      }
      if (payload.type === 1 || payload.type === "1") {
        return "wireless";
      }
      return null;
    }

    function cpSbnStillLive(common) {
      if (!liveCpSbn || Date.now() - liveCpSbn.at > 5000) {
        return false;
      }
      var hasQueue = !!(common && common._sbnQueue && typeof common._sbnQueue.indexOf === "function");
      if (common && (typeof common._displayedSbnId !== "undefined" || hasQueue)) {
        return (
          common._displayedSbnId === "CarPlay_ConnectionStatus_Sbn" ||
          (hasQueue && common._sbnQueue.indexOf("CarPlay_ConnectionStatus_Sbn") !== -1)
        );
      }
      return true;
    }

    function setCpTransport(tr) {
      cpTransport = tr;
      lastCpTransport = tr;
      if (liveCpSbn && rawStartSbn && fw.common) {
        var saved = liveCpSbn;
        var stillLive = cpSbnStillLive(fw.common);
        liveCpSbn = null;
        if (stillLive) {
          rawStartSbn.call(
            fw.common,
            "carplay",
            "CarPlay_ConnectionStatus_Sbn",
            saved.type,
            formatProps("carplay", saved.props, tr, true)
          );
        }
      }
    }

    function cancelAaQuery(sbnId) {
      var prev = aaPending[sbnId];
      if (!prev) {
        return;
      }
      delete aaPending[sbnId];
      if (typeof prev.abort === "function") {
        prev.abort();
      }
    }

    function wrapAfter(obj, key, after) {
      var orig = obj && obj[key];
      if (typeof orig !== "function") {
        return;
      }
      obj[key] = function () {
        var result = orig.apply(this, arguments);
        try {
          after.apply(this, arguments);
        } catch (ignore) {}
        return result;
      };
    }

    function wrapCpConnected(obj, key) {
      var orig = obj && obj[key];
      if (typeof orig !== "function") {
        return;
      }
      obj[key] = function (msg) {
        var parsed = parseCpType(msg);
        var prev = pendingCpType;
        if (parsed) {
          cpTransport = parsed;
          lastCpTransport = parsed;
          pendingCpType = parsed;
        }
        try {
          return orig.apply(this, arguments);
        } finally {
          pendingCpType = prev;
        }
      };
    }

    function observeApp(id, app) {
      if (!app || app._ocToastObserved) {
        return;
      }
      var table = app._messageTable;
      if (id === "system" && table) {
        app._ocToastObserved = true;
        wrapAfter(table, "StatusMenuCarPlayWifi", function (msg) {
          var payload = msg && msg.params && msg.params.payload;
          if (!payload || payload.appName !== "carplay") {
            return;
          }
          if (payload.appStatus === "Available") {
            setCpTransport("wireless");
          } else if (cpTransport === "wireless") {
            cpTransport = null;
          }
        });
        wrapAfter(table, "StatusMenuVisibleCarPlay", function (msg) {
          var payload = msg && msg.params && msg.params.payload;
          if (!payload || payload.appName !== "carplay") {
            return;
          }
          if (payload.state === "Visible") {
            setCpTransport("wired");
          } else if (cpTransport === "wired") {
            cpTransport = null;
          }
        });
        wrapAfter(table, "StatusUpdateAudioSource", function (msg) {
          var audio = msg && msg.params && msg.params.payload && msg.params.payload.statusAudio;
          if (!audio || audio.audioActive !== "Play") {
            return;
          }
          if (audio.audioSource === "CarPlayWifi") {
            setCpTransport("wireless");
          } else if (audio.audioSource === "CarPlay" && !cpTransport) {
            setCpTransport("wired");
          }
        });
        wrapAfter(table, "StatusMenuVisibleAndroidAuto", function (msg) {
          var payload = msg && msg.params && msg.params.payload;
          if (!payload || payload.appName !== "androidauto") {
            return;
          }
          if (payload.state === "Visible" && fw._ocAaWireless !== 1) {
            lastAaTransport = "wired";
          }
        });
      } else if (id === "carplay") {
        app._ocToastObserved = true;
        if (table) {
          wrapAfter(table, "SendCPSessionState", function (msg) {
            var payload = msg && msg.params && msg.params.payload;
            if (payload && payload.state === false) {
              cpTransport = null;
              liveCpSbn = null;
            }
          });
          wrapCpConnected(table, "TimedSbn_CarplayConnected");
        }
        wrapCpConnected(app, "_TimedSbn_CarplayConnectedMsgHandler");
      }
    }

    function patchCommon(common) {
      if (!common || common._ocToastPatched || typeof common.startTimedSbn !== "function") {
        return;
      }
      common._ocToastPatched = true;
      var origStart = common.startTimedSbn;
      var origCancel = common.cancelTimedSbn;
      rawStartSbn = origStart;

      common.startTimedSbn = function (uiaId, sbnId, sbnType, props) {
        if (uiaId === "carplay" && sbnId === "CarPlay_ConnectionStatus_Sbn") {
          var cpTr = pendingCpType || cpTransport;
          if (cpTr) {
            liveCpSbn = null;
            return origStart.call(this, uiaId, sbnId, sbnType, formatProps(uiaId, props, cpTr, true));
          }
          liveCpSbn = props ? {type: sbnType, props: cloneProps(props), at: Date.now()} : null;
          return origStart.apply(this, arguments);
        }

        if (uiaId === "carplay" && sbnId === "Carplay_NotResponding_Sbn") {
          var lostTr = cpTransport || lastCpTransport;
          if (lostTr) {
            return origStart.call(this, uiaId, sbnId, sbnType, formatProps(uiaId, props, lostTr, false));
          }
          return origStart.apply(this, arguments);
        }

        if (uiaId === "androidauto" && (sbnId === "AndroidAutoConnected" || sbnId === "NotResponding")) {
          var withIcon = sbnId === "AndroidAutoConnected";
          if (fw._ocAaWireless !== 1) {
            lastAaTransport = "wired";
            return origStart.call(this, uiaId, sbnId, sbnType, formatProps(uiaId, props, "wired", withIcon));
          }
          if (!withIcon && lastAaTransport) {
            return origStart.call(
              this,
              uiaId,
              sbnId,
              sbnType,
              formatProps(uiaId, props, lastAaTransport, false)
            );
          }
          if (!hasToken) {
            return origStart.apply(this, arguments);
          }
          cancelAaQuery(sbnId);
          var self = this;
          var savedProps = props ? cloneProps(props) : props;
          var entry = {seq: ++aaSeq, abort: null};
          aaPending[sbnId] = entry;
          var abortFn = ctrl(
            token + "|-|aa|transport|-|-",
            function (answer) {
              if (aaPending[sbnId] !== entry) {
                return;
              }
              delete aaPending[sbnId];
              var tr =
                answer &&
                answer.ok === true &&
                (answer.transport === "wired" || answer.transport === "wireless")
                  ? answer.transport
                  : null;
              if (tr) {
                lastAaTransport = tr;
              }
              origStart.call(
                self,
                uiaId,
                sbnId,
                sbnType,
                tr ? formatProps(uiaId, savedProps, tr, withIcon) : savedProps
              );
            },
            250
          );
          if (aaPending[sbnId] === entry) {
            entry.abort = abortFn;
          }
          return;
        }

        return origStart.apply(this, arguments);
      };

      if (typeof origCancel === "function") {
        common.cancelTimedSbn = function (uiaId, sbnId) {
          if (uiaId === "carplay" && sbnId === "CarPlay_ConnectionStatus_Sbn") {
            liveCpSbn = null;
          } else if (
            uiaId === "androidauto" &&
            (sbnId === "AndroidAutoConnected" || sbnId === "NotResponding")
          ) {
            cancelAaQuery(sbnId);
          }
          return origCancel.apply(this, arguments);
        };
      }
    }

    if (fw.common) {
      patchCommon(fw.common);
    }
    if (typeof fw._commonFinishedLoading === "function") {
      var origCommonLoaded = fw._commonFinishedLoading;
      fw._commonFinishedLoading = function () {
        var result = origCommonLoaded.apply(this, arguments);
        patchCommon(this.common);
        return result;
      };
    }

    if (fw._appInstances) {
      if (fw._appInstances.system) {
        observeApp("system", fw._appInstances.system);
      }
      if (fw._appInstances.carplay) {
        observeApp("carplay", fw._appInstances.carplay);
      }
    }
    if (typeof fw._initApp === "function") {
      var origInitApp = fw._initApp;
      fw._initApp = function (id) {
        var result = origInitApp.apply(this, arguments);
        if (id === "system" || id === "carplay") {
          observeApp(id, (this._appInstances && this._appInstances[id]) || result);
        }
        return result;
      };
    }
  }());

  (function (autoshow) {
    if (!autoshow || (autoshow.loaded & 1)) {
      return;
    }
    var fw = framework;

    autoshow.voice = function (state, common) {
      return (common && (common._vuiHelpDialog || common._vuiExamplesDialog)) || VUI.test(state);
    };

    var gesture;
    var confirmed;
    var releasing;

    function button() {
      var host = fw._currTmpltInstance;
      return (
        host &&
        host.contextInfo &&
        host.contextInfo.uiaId === "system" &&
        host.contextInfo.ctxtId === "Disclaimer" &&
        host.dialog3Ctrl &&
        host.dialog3Ctrl.buttonCtrl_0
      );
    }

    function releaseAgree() {
      releasing = true;
      setTimeout(function () {
        releasing = false;
        autoshow.holding = false;
        gesture = null;
        if (!confirmed) {
          autoshow.user("cancelAgree");
        } else {
          autoshow.pump();
        }
      }, 0);
    }

    autoshow.held = function () {
      if (autoshow.holding && !releasing && !button()) {
        autoshow.holding = false;
        gesture = null;
      }
      return !!autoshow.holding;
    };

    autoshow.agree = function (event) {
      var btn = button();
      var type = typeof event === "string" ? event : event.type;
      if (!btn || !btn._isEnabled) {
        autoshow.holding = false;
        gesture = null;
        return false;
      }
      if ((type === "mousedown" && btn.divElt && btn.divElt.contains(event.target)) || (type === "selectStart" && btn._hasFocus)) {
        gesture = btn;
        confirmed = false;
        autoshow.holding = true;
        return true;
      }
      if (type === "keydown" && event.keyCode === 13 && btn._hasFocus) {
        gesture = btn;
        confirmed = false;
        autoshow.holding = true;
        releaseAgree();
        return true;
      }
      if (gesture === btn && (type === "mouseup" || type === "select")) {
        releaseAgree();
        return true;
      }
      return false;
    };

    function bind(id) {
      if (id !== "system") {
        return;
      }
      var inst = fw.getAppInstance(id);
      var disc = inst && inst._contextTable && inst._contextTable.Disclaimer;
      var props = disc && disc.controlProperties && disc.controlProperties.Dialog3Ctrl;
      if (!props) {
        return;
      }
      function agree(control, action) {
        if (
          action === "Global.Yes" &&
          fw._currTmpltInstance &&
          fw._currTmpltInstance.dialog3Ctrl === control &&
          gesture === button()
        ) {
          confirmed = true;
        }
      }
      autoshow.wrap(props, "defaultSelectCallback", agree);
      var host = fw._currTmpltInstance;
      var live = button() && host.dialog3Ctrl.properties;
      if (live && live !== props) {
        autoshow.wrap(live, "defaultSelectCallback", agree);
      }
    }

    autoshow.wrap(fw, "_initApp", null, bind);
    if (fw.getAppInstance("system")) {
      bind("system");
    }
    autoshow.loaded |= 1;
    autoshow.pump();
  }(window.ocCarPlay));

  /* Independent boot completion entry. */
  (function () {
    if (attr("notice") === "installed") {
      var token = attr("token");
      var version = attr("version");
      var bootId = attr("token", "data-boot");
      if (!TOK.test(token) || !VER.test(version) || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(bootId)) {
        return;
      }
      var state = {};
      var node;
      var stopped = false;
      window.__ocCompletionLoading = state;
      window.__ocCompletionGeneration = state;

      var finish = function () {
        stopped = true;
        clearTimeout(timer);
        if (window.__ocCompletionLoading === state) {
          delete window.__ocCompletionLoading;
        }
        if (node && node.parentNode) {
          node.parentNode.removeChild(node);
        }
      };

      var timer = setTimeout(function () {
        if (window.__ocCompletionGeneration === state) {
          delete window.__ocCompletionGeneration;
        }
        finish();
        if (window.ocCarPlay) {
          ocCarPlay.cancel();
          ocCarPlay.pump();
        }
      }, 35000);

      utility.loadScript("file:///tmp/open-connect/feature/maintenance.js", {id: "oc-completion"}, function () {
        if (!stopped && window.__ocCompletionLoading === state && typeof window.OpenConnectMaintenanceStart === "function") {
          OpenConnectMaintenanceStart({
            token: token,
            port: 15555,
            role: "completion",
            boot: {
              notice: "installed",
              version: version,
              id: bootId
            },
            current: function () {
              return window.__ocCompletionGeneration === state;
            }
          });
        }
        finish();
      });
      node = document.getElementById("oc-completion");
    }
  }());

  return api;
}());
