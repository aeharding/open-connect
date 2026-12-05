# SPDX-License-Identifier: AGPL-3.0-or-later
# One final SM writer. preferences.awk loads the verified catalog and OC2 data.
function attribute_count(name, probe) {
    probe=$0
    return gsub("[ \t]" name "[ \t]*=", "", probe)
}
function attribute(name, value) {
    if(attribute_count(name)!=1 || !match($0,"[ \t]" name "=\"[^\"]*\"")) refuse()
    value=substr($0,RSTART,RLENGTH)
    sub("^[ \t]" name "=\"", "", value);sub(/"$/, "", value)
    return value
}
function put_attribute(name, value, previous, at, size, space) {
    previous=attribute(name);at=RSTART;size=RLENGTH;space=substr($0,at,1)
    $0=substr($0,1,at-1) space name "=\"" value "\"" substr($0,at+size)
}
function append_attribute(name, value) {
    if(attribute_count(name) || $0~/(\/>|<\/service>)[ \t]*$/ || sub(/>$/," " name "=\"" value "\">")!=1) refuse()
}
BEGIN {
    if(operation!="compose" || invalid) refuse()
    early_wireless=(prefs["base"]=="1" && prefs["wireless"]=="1")
    nng_speed=(prefs["touch"]=="3")
    aa_density=(prefs["aa-density"]!="0" && prefs["service.android-auto"]!="0")
    aa_touch=(prefs["aa-touch"]=="1" && prefs["service.android-auto"]!="0")
    aa_wireless=(prefs["aa-wireless"]=="1" && prefs["service.android-auto"]!="0")
    aa_hud=(prefs["hud-nav"]=="1" && prefs["service.android-auto"]!="0")
    aa_dialog=(prefs["warning"]=="1" && prefs["service.android-auto"]!="0")
    aa_any=(aa_density || aa_touch || aa_wireless || aa_hud || aa_dialog)
    cp_dialog=(prefs["warning"]=="1" || prefs["hud-nav"]=="1" || prefs["touch"]=="3" || prefs["wireless"]=="1")
    need_wireless_svc=(prefs["wireless"]=="1" || aa_wireless)
    carplay_enh=(prefs["carplay-enhanced"]=="1")
    carplay_any=(carplay_enh || prefs["carplay-hd"]=="1")
    carplay_prio=(prefs["wireless"]=="1" || carplay_enh)
    if(region!="NA" && region!="EU" && region!="ADR") refuse()
    if(region=="NA") nbase=split("jciDAB jcitv blm_ira_stitcher irsstitcher_server blm_ira_aha offboard_service jcidvd",base_names," ")
    else nbase=split("jcitv blm_ira_stitcher irsstitcher_server blm_ira_aha offboard_service jcidvd",base_names," ")
    for(i=1;i<=nbase;i++) {
        name=base_names[i]
        if(name in service_owner) refuse()
        base_hits[name]=0
    }
    base_affinity["jciVBS"]=0
    base_affinity["system_mazda_my14"]=0
    split("jciUSBMGR jciCARPLAY jciBCA blm_nms_svc",wireless_names," ")
    for(i=1;i<=4;i++) wireless_hits[wireless_names[i]]=0
}
/[ \t](name|value)[ \t]*=[ \t]*["']open_connect_(settings|wireless|gap2|nav|nng)["']/ {refuse()}
omit_service {
    if(/^[ \t]*<\/service>[ \t]*$/) {omit_service=0;sm_name=""}
    else if(/<service[ \t]|<\/services>/) refuse()
    next
}
/^[ \t]*<service[ \t]/ {
    sm_name=attribute("name")
    if(sm_name in service_owner) {
        name=sm_name
        service_hits[name]++
        owner=service_owner[name]
        expected="yes"
        if(owner=="siriusxm" && name~/^(jcixm|jcixmad|jciXMDATA)$/) expected="no"
        if(attribute("autorun")!=expected) refuse()
        if(prefs["service." owner]=="0") {
            if(owner=="siriusxm") {omit_service=1;next}
            put_attribute("autorun","no")
        }
    }
    if(prefs["base"]=="1" && sm_name in base_hits) {
        name=sm_name
        base_hits[name]++
        if(attribute("autorun")!="yes") refuse()
        put_attribute("autorun","no")
    }
    if(prefs["base"]=="1" && sm_name in base_affinity) {
        base_affinity[sm_name]++
        append_attribute("affinity_mask","0x03")
    }
    if(prefs["base"]=="1" && prefs["service.pandora"]=="0" && sm_name=="irs_server") {
        irs++
        if(attribute("autorun")!="yes") refuse()
        put_attribute("autorun","no")
    }
    if(sm_name=="devices" && prefs["touch"]=="2") {
        devices++
        if(attribute("path")!="/jci/devices/svc-com-jci-cpp-devices.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/touch-disable.so")
    }
    if(sm_name=="jciAAPA" && aa_any) {
        aa_so++
        if(attribute("path")!="/jci/aapa/blmjciaapa.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/aa.so")
        if(aa_wireless) {
            aa_prio++
            append_attribute("sched_priority","-15")
        }
    }
    if(sm_name=="aap_service" && aa_wireless) {
        aap_svc_prio++
        if(attribute("path")!="/usr/bin/aap_service") refuse()
        put_attribute("path","/tmp/open-connect/feature/aap_service")
        append_attribute("sched_priority","-15")
    }
    if(sm_name=="Opera" && need_wireless_svc) {
        opera_aff++
        if(attribute("affinity_mask")!="0x02") refuse()
        put_attribute("affinity_mask","0x01")
    }
    if(sm_name=="stage_1") stage++
    if(sm_name=="stage_3") stage3++
    if(sm_name=="stage_navi") navi_stage++
    if(sm_name=="stage_wifi") wifi_stage++
    if(sm_name=="jciVBS") {if(attribute("autorun")!="yes") refuse(); vbs++}
    if(sm_name=="jciBLMSettings") {if(attribute("autorun")!="yes") refuse(); blm_settings++}
    if(sm_name=="jciMMUI" && prefs["base"]=="1" && prefs["warning"]!="1") {
        mmui_path++
        if(attribute("path")!="/jci/mmui/svcjcimmui.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/mmui.so")
    }
    if(sm_name=="jciVUI" && prefs["base"]=="1") {
        vui++
        if(attribute("path")!="/jci/vui/svcjcivui.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/vui.so")
    }
    if(sm_name=="jciCARPLAY") {
        if(cp_dialog) {
            cp_dlg_so++
            if(attribute("path")!="/jci/carplay/blmjcicarplay.so") refuse()
            put_attribute("path","/tmp/open-connect/feature/carplay-dialog.so")
        } else if(carplay_any) {
            cp_so++
            if(attribute("path")!="/jci/carplay/blmjcicarplay.so") refuse()
            put_attribute("path","/tmp/open-connect/feature/blmjcicarplay.so")
        }
        if(carplay_prio) {
            cp_so_prio++
            append_attribute("sched_priority","-15")
        }
    }
    if(sm_name=="carplayd") {
        if(carplay_prio) {
            carplayd++
            if(attribute("path")!="/usr/bin/carplayd") refuse()
            put_attribute("path","/tmp/open-connect/feature/carplayd")
            append_attribute("sched_priority","-15")
        }
    }
}
(early_wireless || nng_speed) && /^[ \t]*<service[ \t]/ && sm_name=="jcinavi" {
    if(attribute("autorun")!="yes") refuse()
    print
    if(early_wireless) {
        nav++
        print "            <dependency type=\"service\" value=\"open_connect_nav\"/>"
    }
    if(nng_speed) {
        nng_dep++
        print "            <dependency type=\"service\" value=\"open_connect_nng\"/>"
    }
    next
}
early_wireless && /^[ \t]*<service[ \t]/ && sm_name=="stage_gap2" {
    gap2++
    if(attribute("autorun")!="yes") refuse()
    print
    print "            <dependency type=\"service\" value=\"open_connect_gap2\"/>"
    next
}
early_wireless && /^[ \t]*<dependency[ \t]/ && sm_name=="stage_gap2" {
    dependency=attribute("value")
    if(attribute("type")!="service") refuse()
    if(dependency=="stage_3") gap2_stage3++
}
prefs["base"]=="1" && /^[ \t]*<dependency[ \t]/ && sm_name~/^(stage_vr|stage_gap2|stage_wifi)$/ {
    dependency=attribute("value")
    if(attribute("type")!="service") refuse()
    if(dependency=="stage_ir") refuse()
    if(dependency=="blm_ira_aha") {
        aha_edges[sm_name]++
        if(sm_name=="stage_wifi" && early_wireless) {wifi_aha++;next}
        put_attribute("value","stage_ir")
    }
}
prefs["wireless"]=="1" && /^[ \t]*<service[ \t]/ && sm_name=="jciMMUI" {
    mmui++
    if(prefs["base"]=="1") append_attribute("affinity_mask","0x03")
    args=attribute("args")
    if(args!~/display=filtered-touchscreen0, wcp$/) {
        if(sub(/display=filtered-touchscreen0$/,"display=filtered-touchscreen0, wcp",args)!=1) refuse()
        put_attribute("args",args)
    }
}
prefs["wireless"]=="1" && /^[ \t]*<service[ \t]/ {
    if(sm_name in wireless_hits) {
        name=sm_name
        wireless_hits[name]++
        if(prefs["base"]=="1" && name=="jciCARPLAY") append_attribute("affinity_mask","0x03")
        if(attribute_count("args")) {
            if(attribute("args")!="wcp") refuse()
        } else append_attribute("args","wcp")
    }
}
/^[ \t]*<service[ \t]/ && sm_name=="jciUSBMGR" {
    if($0~/(\/>|<\/service>)[ \t]*$/) refuse()
    usbmgr_dep++
    if((prefs["prefer-wireless"]=="1" && ((attribute_count("args") && attribute("args")=="wcp") || aa_wireless)) || prefs["prefer-wireless"]=="2") {
        if(attribute("path")!="/jci/usbmgr/svcjciusbmgr.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/usbmgr.so")
        usbmgr_pw++
    }
    print
    print "            <dependency type=\"service\" value=\"jciBLMSettings\"/>"
    next
}
/^[ \t]*<dependency[ \t]/ && sm_name=="jciUSBMGR" {
    if(attribute("type")!="service" || attribute("value")=="jciBLMSettings") refuse()
}
aa_wireless && prefs["wireless"]!="1" && /^[ \t]*<service[ \t]/ && sm_name=="blm_nms_svc" {
    blm_nms_aa++
    if(!attribute_count("args")) {
        if(attribute("path")!="/jci/nms/blm_nms.so") refuse()
        put_attribute("path","/tmp/open-connect/feature/aa-nms.so")
        append_attribute("args","wcp")
    } else if(attribute("args")!="wcp") refuse()
}
prefs["wireless"]=="1" && /^[ \t]*<service[ \t]/ && sm_name=="bds" {
    bds++
    args=attribute("args")
    if(args!="-interface dbus -wcp") {
        if(args!="-interface dbus") refuse()
        put_attribute("args","-interface dbus -wcp")
    }
}
aa_wireless && /^[ \t]*<service[ \t]/ && sm_name=="bds" {
    bds_aa++
    print
    print "            <dependency type=\"service\" value=\"open_connect_wireless\"/>"
    next
}
prefs["wireless"]=="1" && /^[ \t]*<service[ \t]/ && sm_name=="start_network" {
    network++
    args=attribute("args")
    if(args!="") {
        if(args!="UCP") refuse()
        put_attribute("args","")
    }
}
aa_wireless && /^[ \t]*<service[ \t]/ && sm_name=="start_network" {
    network_aa++
    print
    print "            <dependency type=\"service\" value=\"open_connect_wireless\"/>"
    next
}
need_wireless_svc && /^[ \t]*<service[ \t]/ && sm_name=="start_wifi" {
    start_wifi++
    print
    print "            <dependency type=\"service\" value=\"open_connect_wireless\"/>"
    next
}
/^[ \t]*<service[ \t]/ && sm_name=="devicemanager" {
    if($0~/(\/>|<\/service>)[ \t]*$/) refuse()
    manager++
    print "        <service type=\"process\" name=\"open_connect_wireless\" path=\"/bin/busybox\" args=\"timeout -t 15 sh /tmp/open-connect/feature/wireless.sh\" autorun=\"yes\" retry_count=\"0\" reset_board=\"no\" ready_flag=\"/tmp/open-connect/feature/wireless-ready\" exit_allowed=\"yes\" started_after_exit_allowed=\"yes\">"
    print "            <dependency type=\"service\" value=\"jciVBS\"/>"
    print "        </service>"
    print
    print "            <dependency type=\"service\" value=\"open_connect_wireless\"/>"
    next
}
early_wireless && /^[ \t]*<dependency[ \t]/ && sm_name=="bds" {
    dependency=attribute("value")
    if(attribute("type")!="service") refuse()
    if(dependency=="stage_3") {
        bds_stage++
        put_attribute("value","jciUSBMGR")
    } else if(dependency=="jciUSBMGR") refuse()
    else if(dependency=="settings") bds_settings++
    else if(dependency=="dmserver") bds_registry++
}
early_wireless && /^[ \t]*<dependency[ \t]/ && sm_name=="stage_wifi" {
    dependency=attribute("value")
    if(attribute("type")!="service") refuse()
    if(dependency=="stage_3") wifi_parent++
}
/<\/services>/ {
    if(early_wireless) {
        print "        <service type=\"process\" name=\"open_connect_nav\" path=\"/bin/busybox\" args=\"timeout -t 22 /bin/busybox sh /tmp/open-connect/feature/defer-nav.sh\" autorun=\"yes\" retry_count=\"0\" reset_board=\"no\" affinity_mask=\"0x02\" ready_flag=\"/tmp/open-connect/feature/nav-ready\" exit_allowed=\"yes\" started_after_exit_allowed=\"yes\">"
        print "            <dependency type=\"service\" value=\"stage_3\"/>"
        print "        </service>"
        print "        <service type=\"process\" name=\"open_connect_gap2\" path=\"/bin/busybox\" args=\"timeout -t 15 /bin/busybox sh /tmp/open-connect/feature/defer-gap2.sh\" autorun=\"yes\" retry_count=\"0\" reset_board=\"no\" affinity_mask=\"0x02\" ready_flag=\"/tmp/open-connect/feature/gap2-ready\" exit_allowed=\"yes\" started_after_exit_allowed=\"yes\">"
        print "            <dependency type=\"service\" value=\"jciCARPLAY\"/>"
        print "            <dependency type=\"service\" value=\"blm_nms_svc\"/>"
        print "        </service>"
    }
    if(nng_speed) {
        print "        <service type=\"process\" name=\"open_connect_nng\" path=\"/bin/busybox\" args=\"timeout -t 5 /bin/busybox sh /tmp/open-connect/feature/nng-speed.sh\" autorun=\"yes\" retry_count=\"0\" reset_board=\"no\" affinity_mask=\"0x02\" ready_flag=\"/tmp/open-connect/feature/nng-ready\" exit_allowed=\"yes\" started_after_exit_allowed=\"yes\">"
        print "            <dependency type=\"service\" value=\"stage_navi\"/>"
        print "        </service>"
    }
    print "        <service type=\"process\" name=\"open_connect_settings\" path=\"/bin/busybox\" args=\"timeout -t 20 sh /tmp/open-connect/feature/service.sh boot\" autorun=\"yes\" retry_count=\"0\" reset_board=\"no\" affinity_mask=\"0x02\" exit_allowed=\"yes\" started_after_exit_allowed=\"yes\">"
    print "            <dependency type=\"service\" value=\"stage_3\"/>"
    print "        </service>"
    end++
}
/^[ \t]*<\/service>[ \t]*$/ {sm_name=""}
{print}
END {
    if(prefs["touch"]=="2" && devices!=1) exit 1
    if(aa_any && aa_so!=1) exit 1
    if(nng_speed && (navi_stage!=1 || nng_dep!=1)) exit 1
    if(invalid || omit_service || stage!=1 || stage3!=1 || blm_settings!=1 || usbmgr_dep!=1 || manager!=1 || vbs!=1 || end!=1) exit 1
    if(early_wireless && (bds_stage!=1 || bds_settings!=1 || bds_registry!=1 ||
       wifi_stage!=1 || wifi_parent!=1 || wifi_aha!=1 ||
       gap2!=1 || gap2_stage3!=1 || nav!=1)) exit 1
    for(name in service_owner) if(service_hits[name]!=1) exit 1
    if(prefs["base"]=="1") {
        if(vui!=1) exit 1
        if(prefs["warning"]!="1" && mmui_path!=1) exit 1
        for(name in base_hits) if(base_hits[name]!=1) exit 1
        for(name in base_affinity) if(base_affinity[name]!=1) exit 1
        if(aha_edges["stage_vr"]!=1 || aha_edges["stage_gap2"]!=1 || aha_edges["stage_wifi"]!=1) exit 1
        if(prefs["service.pandora"]=="0" && irs!=1) exit 1
    }
    if(cp_dialog && cp_dlg_so!=1) exit 1
    if(!cp_dialog && carplay_any && cp_so!=1) exit 1
    if(carplay_prio && (carplayd!=1 || cp_so_prio!=1)) exit 1
    if(need_wireless_svc && (start_wifi!=1 || opera_aff!=1)) exit 1
    if(aa_wireless && (bds_aa!=1 || network_aa!=1 || aa_prio!=1 || aap_svc_prio!=1)) exit 1
    if(aa_wireless && prefs["wireless"]!="1" && blm_nms_aa!=1) exit 1
    if(((prefs["prefer-wireless"]=="1" && (prefs["wireless"]=="1" || aa_wireless)) || prefs["prefer-wireless"]=="2") && usbmgr_pw!=1) exit 1
    if(prefs["wireless"]=="1") {
        if(mmui!=1 || bds!=1 || network!=1) exit 1
        for(name in wireless_hits) if(wireless_hits[name]!=1) exit 1
    }
}
