# SPDX-License-Identifier: AGPL-3.0-or-later
# Public build: no Python, OEM files, installed oc package or connected CMU.
OUT ?= runs/build
CLANG ?= clang
LLD ?= ld.lld
OBJCOPY ?= llvm-objcopy
NATIVE_DIR ?= cmu/features/disclaimer
ifeq ($(shell uname -s),Darwin)
LLD := $(or $(shell command -v $(LLD)),$(wildcard /opt/homebrew/opt/lld/bin/ld.lld))
OBJCOPY := $(or $(shell command -v $(OBJCOPY)),$(wildcard /opt/homebrew/opt/llvm/bin/llvm-objcopy))
endif

WARN_FLAGS = -Wall -Wextra -Werror -Wshadow -Wformat=2 -Wundef -Wstrict-prototypes \
    -Wold-style-definition -Wnull-dereference -Wimplicit-fallthrough \
    -Wdouble-promotion -Wpointer-arith -Wconditional-uninitialized
ARM_FLAGS = --target=armv7-linux-gnueabi -marm -mfloat-abi=soft -Os -fno-builtin -fno-pic -fvisibility=hidden \
    -ffunction-sections -fdata-sections -ffreestanding -fno-stack-protector \
    -fno-unwind-tables -fno-asynchronous-unwind-tables -ftrivial-auto-var-init=zero \
    -nostdlib -static $(WARN_FLAGS)
THUMB_FLAGS = --target=armv7-linux-gnueabi -march=armv7-a -mthumb -fomit-frame-pointer -mfloat-abi=soft \
    -Oz -mllvm -enable-machine-outliner -fno-builtin -fno-pic -fvisibility=hidden -ffunction-sections -fdata-sections -ffreestanding \
    -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables -ftrivial-auto-var-init=zero -nostdlib -static \
    $(WARN_FLAGS)
LINK_FLAGS = --ld-path=$(LLD) -Wl,-e,_start,--build-id=none,--gc-sections,--icf=all,-z,max-page-size=4096,--strip-all
SHARED_CORE_SRCS = cmu/installer/core/oc-hash.c cmu/installer/core/oc-io.c \
    cmu/installer/core/oc-manifest.c cmu/installer/core/oc-record.c \
    cmu/installer/core/oc-config.c cmu/installer/core/oc-guard.c
CORE_SRCS = $(SHARED_CORE_SRCS) cmu/installer/core/oc-plan.c \
    cmu/installer/core/oc-store.c cmu/installer/core/oc-boot.c
API_SRCS = cmu/installer/api.c $(SHARED_CORE_SRCS) cmu/installer/core/oc-root.c \
    cmu/installer/core/oc-access.c cmu/installer/core/oc-txn.c \
    cmu/installer/core/oc-render.c cmu/installer/core/oc-api.c \
    cmu/installer/core/oc-aa-ctl.c
INSTALL_SRCS = cmu/installer/install.c $(SHARED_CORE_SRCS) cmu/installer/core/oc-root.c \
    cmu/installer/core/oc-access.c cmu/installer/core/oc-txn.c \
    cmu/installer/core/oc-render.c cmu/installer/core/oc-compose.c
IGNITION_SRCS = cmu/installer/ignition.c cmu/installer/core/oc-io.c \
    cmu/installer/core/oc-manifest.c cmu/installer/core/oc-record.c
CORE_HDR = cmu/installer/core/oc-core.h
NATIVE_FLAGS = --target=armv7-none-eabi -march=armv7-a -marm -mfloat-abi=hard \
    -mfpu=vfpv3 -Oz -ffreestanding -fPIC -fvisibility=hidden \
    -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector \
    -ftrivial-auto-var-init=zero $(WARN_FLAGS)
ANALYZE_BASE = --analyze --analyzer-output text -Xanalyzer -analyzer-werror $(WARN_FLAGS)
ANALYZE_ARM_FLAGS = --target=armv7-linux-gnueabi -marm -mfloat-abi=soft -Os \
    -ffreestanding -fno-builtin $(ANALYZE_BASE)
ANALYZE_THUMB_FLAGS = --target=armv7-linux-gnueabi -march=armv7-a -mthumb -mfloat-abi=soft -Oz \
    -ffreestanding -fno-builtin $(ANALYZE_BASE)
ANALYZE_NATIVE_FLAGS = --target=armv7-none-eabi -march=armv7-a -marm -mfloat-abi=hard \
    -mfpu=vfpv3 -Oz -ffreestanding -fno-builtin $(ANALYZE_BASE)
ANALYZE_ARM_SRCS := $(sort $(wildcard cmu/startup/*.c))
ANALYZE_INSTALLER_SRCS := $(sort $(wildcard cmu/installer/*.c cmu/installer/*/*.c cmu/installer/*/*/*.c))
ANALYZE_FEATURE_SRCS := $(sort $(wildcard cmu/features/*.c cmu/features/*/*.c cmu/features/*/*/*.c))
ANALYZE_ARM_TARGETS := $(addprefix analyze-arm/,$(ANALYZE_ARM_SRCS))
ANALYZE_THUMB_TARGETS := $(addprefix analyze-thumb/,$(ANALYZE_INSTALLER_SRCS))
ANALYZE_NATIVE_TARGETS := $(addprefix analyze-native/,$(ANALYZE_FEATURE_SRCS))

.PHONY: release native check-ui check-static-analysis $(ANALYZE_ARM_TARGETS) $(ANALYZE_THUMB_TARGETS) $(ANALYZE_NATIVE_TARGETS)
ifeq ($(origin VERSION),command line)
release: export OC_VERSION := $(VERSION)
endif
release: native $(OUT)/touch-disable.so $(OUT)/carplay-touch.so $(OUT)/carplay-dialog.so $(OUT)/aa.so $(OUT)/aa-nms.so $(OUT)/aa-tcp.so $(OUT)/usbmgr.so $(OUT)/api $(OUT)/install $(OUT)/flush $(OUT)/boot-select $(OUT)/ignition $(OUT)/vui-path.bin $(addprefix $(OUT)/mmui-,path.bin sizes.bin length.bin pointer.bin count-pointer.bin)
	sh tooling/package-usb.sh "$(OUT)"

native: $(OUT)/native.bin $(OUT)/branch.bin $(OUT)/sizes.bin $(OUT)/layout.bin

check-ui:
	node tests/fixtures/installer-es5.js cmu/installer
	node tests/fixtures/installer-dialog.js cmu/installer/dialog.js
	node tests/fixtures/installer-settings.js cmu/installer/dialog.js cmu/installer/settings.js
	node tests/fixtures/installer-settings-ux.js cmu/installer/dialog.js cmu/installer/settings.js
	node tests/fixtures/installed-runtime.js cmu/installer
	node tests/fixtures/maintenance-runtime.js cmu/installer
	node tests/fixtures/mixed-maintenance.js cmu/installer
	node tests/fixtures/system-hook.js cmu/installer/system-hook.js
	node tests/fixtures/usb-loader.js cmu/installer/loader.js
	node tests/fixtures/usb-receiver.js cmu/installer
	node tests/fixtures/carplay.js cmu/installer

check-static-analysis: $(ANALYZE_ARM_TARGETS) $(ANALYZE_THUMB_TARGETS) $(ANALYZE_NATIVE_TARGETS)

$(ANALYZE_ARM_TARGETS): analyze-arm/%: %
	$(CLANG) $(ANALYZE_ARM_FLAGS) -o /dev/null "$<"

$(ANALYZE_THUMB_TARGETS): analyze-thumb/%: %
	$(CLANG) $(ANALYZE_THUMB_FLAGS) -o /dev/null "$<"

$(ANALYZE_NATIVE_TARGETS): analyze-native/%: %
	$(CLANG) $(ANALYZE_NATIVE_FLAGS) -o /dev/null "$<"

$(OUT):
	mkdir -p "$@"

$(OUT)/api: $(API_SRCS) $(CORE_HDR) | $(OUT)
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(CLANG) $(THUMB_FLAGS) $(LINK_FLAGS) $(API_SRCS) -o "$@.tmp"; \
	$(OBJCOPY) --remove-section=.comment --remove-section=.ARM.attributes "$@.tmp"; \
	mv "$@.tmp" "$@"

$(OUT)/install: $(INSTALL_SRCS) $(CORE_HDR) | $(OUT)
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(CLANG) $(THUMB_FLAGS) $(LINK_FLAGS) $(INSTALL_SRCS) -o "$@.tmp"; \
	$(OBJCOPY) --remove-section=.comment --remove-section=.ARM.attributes "$@.tmp"; \
	mv "$@.tmp" "$@"

$(OUT)/flush.o: cmu/startup/flush.c $(CORE_HDR) | $(OUT)
	$(CLANG) $(ARM_FLAGS) -c "$<" -o "$@"

$(OUT)/flush-hash.o: cmu/installer/core/oc-hash.c $(CORE_HDR) | $(OUT)
	$(CLANG) $(ARM_FLAGS) -c "$<" -o "$@"

$(OUT)/flush: $(OUT)/flush.o $(OUT)/flush-hash.o | $(OUT)
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -e _start --build-id=none --gc-sections --icf=all -z max-page-size=4096 --strip-all \
	    "$(OUT)/flush.o" "$(OUT)/flush-hash.o" -o "$@.tmp"; \
	$(OBJCOPY) --remove-section=.comment --remove-section=.ARM.attributes "$@.tmp"; \
	mv "$@.tmp" "$@"

$(OUT)/boot-select: cmu/installer/boot-select.c $(CORE_SRCS) $(CORE_HDR) | $(OUT)
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(CLANG) $(THUMB_FLAGS) $(LINK_FLAGS) cmu/installer/boot-select.c $(CORE_SRCS) -o "$@.tmp"; \
	$(OBJCOPY) --remove-section=.comment --remove-section=.ARM.attributes "$@.tmp"; \
	mv "$@.tmp" "$@"

$(OUT)/ignition: $(IGNITION_SRCS) $(CORE_HDR) | $(OUT)
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(CLANG) $(THUMB_FLAGS) $(LINK_FLAGS) $(IGNITION_SRCS) -o "$@.tmp"; \
	$(OBJCOPY) --remove-section=.comment --remove-section=.ARM.attributes "$@.tmp"; \
	mv "$@.tmp" "$@"

$(OUT)/mmui.o: cmu/installer/mmui.S | $(OUT)
	$(CLANG) --target=armv7-none-eabi -marm -c "$<" -o "$@"

$(OUT)/mmui-%.bin: $(OUT)/mmui.o
	$(OBJCOPY) -O binary --only-section=.mmui_$* "$<" "$@"

$(OUT)/vui-path.bin: cmu/installer/vui.S | $(OUT)
	$(CLANG) --target=armv7-none-eabi -marm -c "$<" -o "$(OUT)/vui.o"
	$(OBJCOPY) -O binary --only-section=.vui_path "$(OUT)/vui.o" "$@"

# Injected PIC stub links only 7 OEM uia.so symbols (no __aeabi_memclr*) and
# must preserve the established patch layout in 0x6f79c..0x70000.
$(OUT)/native.o: $(NATIVE_DIR)/native.c | $(OUT)
	$(CLANG) $(filter-out -ftrivial-auto-var-init=zero,$(NATIVE_FLAGS)) -c "$<" -o "$@"

# Preserve source string order so the linker produces the established patch bytes.
$(OUT)/native-ordered.o: $(OUT)/native.o
	$(OBJCOPY) --set-section-flags .rodata.str1.1=alloc,load,readonly,data,contents "$<" "$@"

$(OUT)/words.o: $(NATIVE_DIR)/native.S | $(OUT)
	$(CLANG) --target=armv7-none-eabi -marm -c "$<" -o "$@"

$(OUT)/patch.elf: $(OUT)/native-ordered.o $(OUT)/words.o $(NATIVE_DIR)/native.ld
	$(LLD) -T "$(NATIVE_DIR)/native.ld" --entry=cmu_native_process --build-id=none --orphan-handling=error \
	    -o "$@" "$(OUT)/native-ordered.o" "$(OUT)/words.o"

$(OUT)/native.bin: $(OUT)/patch.elf
	$(OBJCOPY) -O binary --only-section=.payload "$<" "$@"

$(OUT)/branch.bin: $(OUT)/patch.elf
	$(OBJCOPY) -O binary --only-section=.branch "$<" "$@"

$(OUT)/sizes.bin: $(OUT)/patch.elf
	$(OBJCOPY) -O binary --only-section=.sizes "$<" "$@"

$(OUT)/layout.bin: $(OUT)/patch.elf
	$(OBJCOPY) -O binary --only-section=.layout "$<" "$@"

# Empty link-time dependencies supply SONAMEs only. Never package these stubs.
$(OUT)/touch-stubs/empty.o:
	mkdir -p "$(OUT)/touch-stubs"
	$(CLANG) --target=armv7-linux-gnueabihf -x c -c /dev/null -o "$@"

$(OUT)/touch-stubs/svc-com-jci-cpp-devices.so $(OUT)/touch-stubs/libdl.so.2 \
$(OUT)/touch-stubs/libCoreUtils.so $(OUT)/touch-stubs/libAirPlay.so $(OUT)/touch-stubs/libpthread.so.0 \
$(OUT)/touch-stubs/blmjcicarplay.so $(OUT)/touch-stubs/libjcidbus.so $(OUT)/touch-stubs/libCarPlayClient.so \
$(OUT)/touch-stubs/blmjciaapa.so $(OUT)/touch-stubs/blm_nms.so $(OUT)/touch-stubs/libaap_interface.so \
$(OUT)/touch-stubs/libdevmgr_interface.so $(OUT)/touch-stubs/libdbus-1.so.3 $(OUT)/touch-stubs/librt.so.1 $(OUT)/touch-stubs/libc.so.6 \
$(OUT)/touch-stubs/svcjciusbmgr.so $(OUT)/touch-stubs/libudev.so.0 $(OUT)/touch-stubs/libjcisettings_client.so: $(OUT)/touch-stubs/empty.o
	$(LLD) -shared --soname=$(@F) -o "$@" "$<"

$(OUT)/aeabi-mem.o: cmu/features/common/aeabi-mem.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -ffunction-sections -c "$<" -o "$@"

# Unwind tables are required: OEM getDevice can throw through this C frame.
$(OUT)/touch-disable.o: cmu/features/touch/disable.c | $(OUT)
	$(CLANG) $(filter-out -fno-unwind-tables -fno-asynchronous-unwind-tables,$(NATIVE_FLAGS)) -funwind-tables -c "$<" -o "$@"

$(OUT)/touch-disable.so: $(OUT)/touch-disable.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/svc-com-jci-cpp-devices.so $(OUT)/touch-stubs/libdl.so.2
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /jci/devices:/jci/lib -o "$@.tmp" "$<" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/svc-com-jci-cpp-devices.so" "$(OUT)/touch-stubs/libdl.so.2"; \
	mv "$@.tmp" "$@"

$(OUT)/carplay-touch.o: cmu/features/carplay/touch.c cmu/features/common/touch-resample.h | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-touch.so: $(OUT)/carplay-touch.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/libCoreUtils.so $(OUT)/touch-stubs/libAirPlay.so $(OUT)/touch-stubs/libdl.so.2 $(OUT)/touch-stubs/libpthread.so.0
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -o "$@.tmp" "$<" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/libCoreUtils.so" "$(OUT)/touch-stubs/libAirPlay.so" \
	    "$(OUT)/touch-stubs/libdl.so.2" "$(OUT)/touch-stubs/libpthread.so.0"; \
	mv "$@.tmp" "$@"

$(OUT)/carplay-dialog.o: cmu/features/carplay/dialog.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-hud.o: cmu/features/carplay/hud.c cmu/features/hud/vbs-hud.h | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-limited-ui.o: cmu/features/carplay/limited-ui.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-iap-idle.o: cmu/features/carplay/iap-idle.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-wcp-pair.o: cmu/features/carplay/wcp-pair.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/carplay-dialog.so: $(OUT)/carplay-dialog.o $(OUT)/carplay-hud.o $(OUT)/carplay-limited-ui.o $(OUT)/carplay-iap-idle.o $(OUT)/carplay-wcp-pair.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/blmjcicarplay.so $(OUT)/touch-stubs/libjcidbus.so $(OUT)/touch-stubs/libdevmgr_interface.so $(OUT)/touch-stubs/libCarPlayClient.so $(OUT)/touch-stubs/libdbus-1.so.3 $(OUT)/touch-stubs/librt.so.1 $(OUT)/touch-stubs/libdl.so.2 $(OUT)/touch-stubs/libpthread.so.0 $(OUT)/touch-stubs/libc.so.6
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /tmp/open-connect/feature:/jci/carplay:/jci/lib:/usr/lib -o "$@.tmp" "$(OUT)/carplay-dialog.o" "$(OUT)/carplay-hud.o" "$(OUT)/carplay-limited-ui.o" "$(OUT)/carplay-iap-idle.o" "$(OUT)/carplay-wcp-pair.o" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/blmjcicarplay.so" "$(OUT)/touch-stubs/libjcidbus.so" \
	    "$(OUT)/touch-stubs/libdevmgr_interface.so" "$(OUT)/touch-stubs/libCarPlayClient.so" "$(OUT)/touch-stubs/libdbus-1.so.3" "$(OUT)/touch-stubs/librt.so.1" \
	    "$(OUT)/touch-stubs/libdl.so.2" "$(OUT)/touch-stubs/libpthread.so.0" "$(OUT)/touch-stubs/libc.so.6"; \
	mv "$@.tmp" "$@"

$(OUT)/aa-touch.o: cmu/features/aa/touch.c cmu/features/aa/aa-internal.h | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/aa-wireless.o: cmu/features/aa/wireless.c cmu/features/aa/aa-internal.h | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/aa-hud.o: cmu/features/aa/hud.c cmu/features/aa/aa-internal.h cmu/features/hud/vbs-hud.h | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/aa.so: $(OUT)/aa-touch.o $(OUT)/aa-wireless.o $(OUT)/aa-hud.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/blmjciaapa.so $(OUT)/touch-stubs/libjcidbus.so $(OUT)/touch-stubs/libaap_interface.so $(OUT)/touch-stubs/libdevmgr_interface.so $(OUT)/touch-stubs/libdbus-1.so.3 $(OUT)/touch-stubs/librt.so.1 $(OUT)/touch-stubs/libdl.so.2 $(OUT)/touch-stubs/libpthread.so.0 $(OUT)/touch-stubs/libc.so.6
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /jci/aapa:/jci/lib:/usr/lib -o "$@.tmp" "$(OUT)/aa-touch.o" "$(OUT)/aa-wireless.o" "$(OUT)/aa-hud.o" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/blmjciaapa.so" "$(OUT)/touch-stubs/libjcidbus.so" "$(OUT)/touch-stubs/libaap_interface.so" \
	    "$(OUT)/touch-stubs/libdevmgr_interface.so" "$(OUT)/touch-stubs/libdbus-1.so.3" "$(OUT)/touch-stubs/librt.so.1" \
	    "$(OUT)/touch-stubs/libdl.so.2" "$(OUT)/touch-stubs/libpthread.so.0" "$(OUT)/touch-stubs/libc.so.6"; \
	mv "$@.tmp" "$@"

$(OUT)/aa-nms.o: cmu/features/aa/nms.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/aa-nms.so: $(OUT)/aa-nms.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/blm_nms.so $(OUT)/touch-stubs/libdl.so.2
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /jci/nms:/jci/lib:/usr/lib -o "$@.tmp" "$<" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/blm_nms.so" "$(OUT)/touch-stubs/libdl.so.2"; \
	mv "$@.tmp" "$@"

$(OUT)/aa-tcp.o: cmu/features/aa/tcp.c | $(OUT)
	$(CLANG) $(NATIVE_FLAGS) -fno-builtin -c "$<" -o "$@"

$(OUT)/aa-tcp.so: $(OUT)/aa-tcp.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/libdl.so.2
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /usr/lib:/lib -o "$@.tmp" "$<" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/libdl.so.2"; \
	mv "$@.tmp" "$@"

# Unwind tables are required: CUDevMonitor::stop() calls pthread_cancel() while
# CUDevMonitor::run() can be parked inside udev_monitor_receive_device() -> poll().
$(OUT)/usbmgr.o: cmu/features/usbmgr/prefer-wireless.c | $(OUT)
	$(CLANG) $(filter-out -fno-unwind-tables -fno-asynchronous-unwind-tables,$(NATIVE_FLAGS)) -funwind-tables -fno-builtin -c "$<" -o "$@"

$(OUT)/usbmgr.so: $(OUT)/usbmgr.o $(OUT)/aeabi-mem.o $(OUT)/touch-stubs/svcjciusbmgr.so $(OUT)/touch-stubs/libudev.so.0 $(OUT)/touch-stubs/libjcisettings_client.so $(OUT)/touch-stubs/libdl.so.2 $(OUT)/touch-stubs/libpthread.so.0 $(OUT)/touch-stubs/libc.so.6
	set -eu; trap 'rm -f "$@.tmp"' EXIT; \
	$(LLD) -shared --build-id=none --strip-all -z max-page-size=4096 -z now -z norelro --no-rosegment \
	    --disable-new-dtags -rpath /jci/usbmgr:/jci/lib:/usr/lib -o "$@.tmp" "$<" \
	    --start-lib "$(OUT)/aeabi-mem.o" --end-lib \
	    --no-as-needed "$(OUT)/touch-stubs/svcjciusbmgr.so" "$(OUT)/touch-stubs/libudev.so.0" \
	    "$(OUT)/touch-stubs/libjcisettings_client.so" "$(OUT)/touch-stubs/libdl.so.2" \
	    "$(OUT)/touch-stubs/libpthread.so.0" "$(OUT)/touch-stubs/libc.so.6"; \
	mv "$@.tmp" "$@"
