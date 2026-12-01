# SPDX-License-Identifier: AGPL-3.0-or-later
# Filter Mazda's already-rendered RAM configuration. Preserve its other values.
BEGIN {
    if (wireless != "0" && wireless != "1") { bad = 1; exit 1 }
    if (hud_nav == "") hud_nav = "0"
    if (hud_nav != "0" && hud_nav != "1") { bad = 1; exit 1 }
}
/bWifiSupport/ {
    wifi++
    if ($0 !~ /^<config><name>bWifiSupport<\/name><value>(FALSE|TRUE)<\/value><\/config>\r?$/) { bad = 1; exit 1 }
    if (wireless == "1") sub(/<value>FALSE<\/value>/, "<value>TRUE</value>")
}
/bOOBSupport/ {
    oob++
    if ($0 !~ /^<config><name>bOOBSupport<\/name><value>(FALSE|TRUE)<\/value><\/config>\r?$/) { bad = 1; exit 1 }
    if (wireless == "1") sub(/<value>FALSE<\/value>/, "<value>TRUE</value>")
}
/<name>NaviSupported<\/name>/ {
    navi++
    if ($0 !~ /^<config><name>NaviSupported<\/name><value>(FALSE|TRUE)<\/value><\/config>\r?$/) { bad = 1; exit 1 }
    if (hud_nav == "1") sub(/<value>FALSE<\/value>/, "<value>TRUE</value>")
}
/uiIAPRestartChargingThreshold/ {
    charge++
    if ($0 !~ /^<config><name>uiIAPRestartChargingThreshold<\/name><value>[0-9]+<\/value><\/config>\r?$/) { bad = 1; exit 1 }
    sub(/<value>[0-9]+<\/value>/, "<value>101</value>")
}
{ print }
END { if (bad || wifi != 1 || oob != 1 || charge != 1 || (hud_nav == "1" && navi != 1) || navi > 1) exit 1 }
