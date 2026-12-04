/* SPDX-License-Identifier: AGPL-3.0-or-later */
var OpenConnectInstaller = (function () {
  "use strict";
  var active = null;
  var own = Object.prototype.hasOwnProperty;
  var owner = {};

  function foreign(fw) {
    return !!(fw.common._openConnectOperation && fw.common._openConnectOperation !== owner);
  }

  function claim(fw) {
    var common = fw.common;
    if (!common || (common._openConnectOperation && common._openConnectOperation !== owner) || window.__ocUSBLoading) {
      return false;
    }
    common._openConnectOperation = owner;
    return true;
  }

  function release(fw) {
    if (fw.common._openConnectOperation === owner) {
      delete fw.common._openConnectOperation;
    }
  }

  function show(fw, title, text, buttons, done, settings, mode, initialFocus) {
    var progress = mode === true || mode === "progress";
    var connecting = mode === "connecting";
    var spinner = progress || connecting;
    var host = fw._currTmpltInstance;
    var app = fw.getCurrentApp();
    var context = fw.getCurrCtxtId();
    var common = fw.common;

    function eligible() {
      return (
        fw._currTmpltInstance === host &&
        fw._frameworkState === fw._FWK_STATE_IDLE &&
        fw.getCurrentApp() === app &&
        fw.getCurrCtxtId() === context &&
        !common._vuiHelpDialog &&
        !common._vuiExamplesDialog &&
        !/^(Playing Prompt|Listening|Processing|Playing Terminating Prompt)$/.test(common._cachedVuiState)
      );
    }

    if (
      active ||
      !host ||
      !common ||
      !eligible() ||
      (common._openConnectOperation && common._openConnectOperation !== owner) ||
      common._openConnectDialog ||
      window.__ocUSBLoading ||
      (document.querySelector && document.querySelector(".Dialog3Ctrl_Style19_NoTemplateInstance")) ||
      (settings
        ? (!/^(syssettings|audiosettings|vehsettings)$/.test(app) || !/Tab$/.test(context)) &&
          !(app === "system" && context === "Applications" && common._openConnectPage)
        : app !== "system" || context !== "HomeScreen")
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
      finish("cancel");
      return previousTransition.apply(this, arguments);
    }

    function input(event, first) {
      if (!eligible()) {
        finish("cancel");
        return previousInput.apply(this, arguments);
      }
      if (
        progress &&
        /^(touchActive|controllerActive|cw|ccw|lostFocus|(?:goBack|select|left|right|up|down)(?:Start|Hold)?)$/.test(event)
      ) {
        return;
      }
      if (progress) {
        finish("cancel");
        return previousInput.apply(this, arguments);
      }
      if (connecting) {
        if (event === "goBack") {
          finish("cancel");
          return;
        }
        if (/^(touchActive|controllerActive|cw|ccw|lostFocus|(?:select|left|right|up|down)(?:Start|Hold)?|goBack(?:Start|Hold))$/.test(event)) {
          return;
        }
        finish("cancel");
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
      finish("cancel");
      return previousInput.apply(this, arguments);
    }

    var props = connecting
      ? {
          contentStyle: "style14",
          fullScreen: false,
          text1: title,
          meter: {
            meterType: "indeterminate",
            meterPath: "common/images/IndeterminateMeter_2.png"
          }
        }
      : progress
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
          initialFocus:
            typeof initialFocus === "number" &&
            isFinite(initialFocus) &&
            initialFocus >= 0 &&
            Math.floor(initialFocus) === initialFocus
              ? initialFocus
              : 0,
          buttonConfig: buttons,
          defaultSelectCallback: function (control, action) {
            if (control !== dialog) {
              return;
            }
            if (!eligible()) {
              finish("cancel");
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
    dialog.divElt.classList.add("Dialog3Ctrl_Style19_NoTemplateInstance");
    dialog.divElt.classList.add("Transitions_fadeIn_0_200");

    var previousInput = replace(common, "handleControllerEvent", input);
    var previousTransition = replace(common, "getCommonTransitionData", transition);

    if (spinner) {
      if (progress) {
        dialog.divElt.style.top = "0px";
      }
      var downInStatusBar = false;
      var capture = function (event) {
        if (!eligible()) {
          finish("cancel");
          return;
        }
        if (connecting && event) {
          var y = typeof event.clientY === "number" ? event.clientY : null;
          if (event.type === "mousedown") {
            downInStatusBar = y !== null && y < 64;
            if (downInStatusBar) {
              return;
            }
          } else if (event.type === "mouseup") {
            var wasDown = downInStatusBar;
            downInStatusBar = false;
            if (wasDown || (y !== null && y < 64)) {
              return;
            }
          } else if (y !== null && y < 64) {
            return;
          }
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
      // Release pre-armed Home holds without firing callbacks for blocking progress only.
      if (progress && home) {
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
          if (progress && text !== warning) {
            dialog.setText2((text = warning));
          }
          return true;
        }
      };
    }

    dialog.handleControllerEvent(fw.multicontroller.getMode());
    return function (action) {
      finish(action || "closed");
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

  function hostOverlay(fw) {
    var app = fw.getCurrentApp();
    return (
      /settings$/.test(app) ||
      (app === "system" &&
        fw.getCurrCtxtId() === "Applications" &&
        !!(fw.common && fw.common._openConnectPage))
    );
  }

  function message(fw, title, text, buttons, done, initialFocus) {
    return show(fw, title, text, buttons, done, hostOverlay(fw), false, initialFocus);
  }

  return {
    claim: claim,
    release: release,
    foreign: foreign,
    message: message,
    connecting: function (fw, text, done) {
      return show(fw, text, "", null, done, hostOverlay(fw), "connecting");
    },
    progress: function (fw, action, warning, suspended) {
      return show(fw, action, warning, null, suspended, hostOverlay(fw), "progress");
    },
    about: function (fw, version, done) {
      return message(
        fw,
        "About",
        version === undefined ? "Installed version unavailable." : "Open Connect " + versionText(version),
        {button1: {label: "OK", appData: "done"}},
        done
      );
    },
    confirmUninstall: function (fw, pending, done) {
      return message(
        fw,
        "Uninstall Open Connect?",
        "Open Connect will be removed.\nMazda Connect will restart.",
        {
          button1: {label: "Cancel", appData: "cancel"},
          button2: {label: "Uninstall", appData: "uninstall"}
        },
        done
      );
    }
  };
})();

(function (autoshow) {
  if (!autoshow || (autoshow.loaded & 2)) {
    return;
  }
  var fw = framework;
  var create = fw.instantiateControl;
  var destroy = fw.destroyControl;

  autoshow.wrap(fw, "sendEventToMmui", function (id, event) {
    if (/^Global\.(Intent|GoBack|MenuUp)/.test(event) || (/^Select/.test(event) && event !== "SelectCarPlay")) {
      autoshow.user(event);
    }
  });

  autoshow.dialogs = 0;

  fw.instantiateControl = function (id, parent, kind, props) {
    var ctrl = create.apply(this, arguments);
    if (ctrl && id === "system" && parent === document.body && kind === "Dialog3Ctrl") {
      autoshow.cancel();
      autoshow.dialogs++;
      ctrl._oc107 = 1;
    }
    return ctrl;
  };

  fw.destroyControl = function (ctrl) {
    var tagged = ctrl && ctrl._oc107;
    if (tagged) {
      delete ctrl._oc107;
    }
    try {
      return destroy.apply(this, arguments);
    } finally {
      if (tagged) {
        if (autoshow.dialogs > 0) {
          autoshow.dialogs--;
        }
        setTimeout(function () {
          autoshow.pump();
        }, 0);
      }
    }
  };

  autoshow.loaded |= 2;
  autoshow.pump();
}(typeof ocCarPlay === "undefined" ? null : ocCarPlay));
