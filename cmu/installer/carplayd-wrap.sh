#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Launch stock /usr/bin/carplayd with the CarPlay touch coalescing/MT interposer.
LD_PRELOAD=/tmp/open-connect/feature/carplay-touch.so exec /usr/bin/carplayd "$@"
