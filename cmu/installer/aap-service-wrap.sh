#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Launch stock /usr/bin/aap_service with the Wireless AA TCP_QUICKACK interposer.
LD_PRELOAD=/tmp/open-connect/feature/aa-tcp.so exec /usr/bin/aap_service "$@"
