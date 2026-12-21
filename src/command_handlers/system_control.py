"""Quick controls, Wi-Fi, Bluetooth, audio, brightness, power, and screen vision."""
from __future__ import annotations

import re
from ..system_control import airplane_mode_off, airplane_mode_on, airplane_mode_status, bluetooth_off, bluetooth_on, bluetooth_status, brightness_down, brightness_up, cancel_shutdown, energy_saver_off, energy_saver_on, energy_saver_status, live_captions_off, live_captions_on, live_captions_status, lock_pc, mobile_hotspot_off, mobile_hotspot_on, mobile_hotspot_status, mute_volume, nearby_sharing_off, nearby_sharing_on, nearby_sharing_status, night_light_off, night_light_on, night_light_status, open_accessibility_panel, open_bluetooth_settings, open_cast_panel, open_project_panel, open_sound_settings, open_wifi_settings, restart_pc, set_brightness, set_volume, shutdown_pc, take_screenshot, unmute_volume, volume_down, volume_max, volume_min, volume_up, wifi_off, wifi_on, wifi_status
from ..vision import analyze_screen

def handle_system_control_commands(command: str, raw_command: str, cmd=None):
    if cmd is None:
        from .. import commands as cmd

    # =====================================================
    # SYSTEM CONTROL
    # =====================================================


    # -----------------------------------------------------
    
    # Fast Hinglish & Question Variants for Bluetooth / Wi-Fi / Status
    if re.fullmatch(r"bluetooth\s+(?:status\s*)?(?:kya|kaisa|kitna)(?:\s+hai)?|kya\s+bluetooth\s+(?:on|chalu|off|band)\s+hai", command):
        return bluetooth_status()
    if re.fullmatch(r"wifi\s+(?:status\s*)?(?:kya|kaisa)(?:\s+hai)?|kya\s+wifi\s+(?:on|chalu|off|band)\s+hai", command):
        return wifi_status()
    if re.fullmatch(r"(?:bluetooth\s+(?:ko\s+)?(?:on|chalu|enable)\s+kar(?:\s*de|\s*do|o)?|(?:on|chalu)\s+kar(?:\s*de|\s*do)?\s+bluetooth)", command):
        return bluetooth_on()
    if re.fullmatch(r"(?:bluetooth\s+(?:ko\s+)?(?:off|band|bandh|disable)\s+kar(?:\s*de|\s*do|o)?|(?:off|band|bandh)\s+kar(?:\s*de|\s*do)?\s+bluetooth)", command):
        return bluetooth_off()
    if re.fullmatch(r"(?:wifi\s+(?:ko\s+)?(?:on|chalu|enable)\s+kar(?:\s*de|\s*do|o)?|(?:on|chalu)\s+kar(?:\s*de|\s*do)?\s+wifi)", command):
        return wifi_on()
    if re.fullmatch(r"(?:wifi\s+(?:ko\s+)?(?:off|band|bandh|disable)\s+kar(?:\s*de|\s*do|o)?|(?:off|band|bandh)\s+kar(?:\s*de|\s*do)?\s+wifi)", command):
        return wifi_off()

    # QUICK CONTROL STATUS
    # Bare names such as "bluetooth" should report state instead
    # of falling through to the AI router.
    # -----------------------------------------------------

    if command in {
        "wifi",
        "wifi status",
        "check wifi",
        "is wifi on",
        "is wifi off",
    }:
        return wifi_status()

    elif command in {
        "bluetooth",
        "bluetooth status",
        "check bluetooth",
        "is bluetooth on",
        "is bluetooth off",
    }:
        return bluetooth_status()

    elif command in {
        "airplane mode",
        "airplane mode status",
        "flight mode",
        "flight mode status",
    }:
        return airplane_mode_status()

    elif command in {
        "energy saver",
        "energy saver status",
        "battery saver",
        "battery saver status",
        "power saving",
        "power saving mode",
        "power saver",
        "power saver mode",
        "battery saving mode",
    }:
        # Bare power-saving phrases are state queries, not implicit ON.
        # This prevents the conversational model from claiming that a
        # live Windows setting was changed when no action was executed.
        return energy_saver_status()

    elif command in {
        "mobile hotspot",
        "hotspot",
        "hotspot status",
        "mobile hotspot status",
    }:
        return mobile_hotspot_status()

    elif command in {
        "night light",
        "night light status",
    }:
        return night_light_status()

    elif command in {
        "nearby sharing",
        "nearby sharing status",
    }:
        return nearby_sharing_status()

    elif command in {
        "live captions",
        "live captions status",
    }:
        return live_captions_status()


    # -----------------------------------------------------
    # WI-FI ACTUAL ON / OFF
    # -----------------------------------------------------

    elif command in {
        "wifi on",
        "on wifi",
        "turn on wifi",
        "switch on wifi",
        "enable wifi",
        "wifi enable",
        "wifi chalu",
        "wifi chalu kar",
        "wifi chalu karo",
        "wifi on kar",
        "wifi on karo",
        "wifi ko on kar",
        "wifi ko on karo",
    }:
        return wifi_on()

    elif command in {
        "wifi off",
        "off wifi",
        "turn off wifi",
        "switch off wifi",
        "disable wifi",
        "wifi disable",
        "wifi band",
        "wifi band kar",
        "wifi band karo",
        "wifi off kar",
        "wifi off karo",
        "wifi ko off kar",
        "wifi ko off karo",
    }:
        return wifi_off()


    # -----------------------------------------------------
    # BLUETOOTH ACTUAL ON / OFF
    # -----------------------------------------------------

    elif command in {
        "bluetooth on",
        "on bluetooth",
        "turn on bluetooth",
        "switch on bluetooth",
        "enable bluetooth",
        "bluetooth enable",
        "bluetooth chalu",
        "bluetooth chalu kar",
        "bluetooth chalu karo",
        "bluetooth on kar",
        "bluetooth on karo",
        "bluetooth ko on kar",
        "bluetooth ko on karo",
    }:
        return bluetooth_on()

    elif command in {
        "bluetooth off",
        "off bluetooth",
        "turn off bluetooth",
        "switch off bluetooth",
        "disable bluetooth",
        "bluetooth disable",
        "bluetooth band",
        "bluetooth band kar",
        "bluetooth band karo",
        "bluetooth off kar",
        "bluetooth off karo",
        "bluetooth ko off kar",
        "bluetooth ko off karo",
    }:
        return bluetooth_off()


    # -----------------------------------------------------
    # AIRPLANE MODE
    # -----------------------------------------------------

    elif command in {
        "airplane mode on",
        "turn on airplane mode",
        "enable airplane mode",
        "flight mode on",
        "turn on flight mode",
    }:
        return airplane_mode_on()

    elif command in {
        "airplane mode off",
        "turn off airplane mode",
        "disable airplane mode",
        "flight mode off",
        "turn off flight mode",
    }:
        return airplane_mode_off()


    # -----------------------------------------------------
    # MOBILE HOTSPOT
    # -----------------------------------------------------

    elif command in {
        "mobile hotspot on",
        "hotspot on",
        "turn on hotspot",
        "turn on mobile hotspot",
        "enable hotspot",
    }:
        return mobile_hotspot_on()

    elif command in {
        "mobile hotspot off",
        "hotspot off",
        "turn off hotspot",
        "turn off mobile hotspot",
        "disable hotspot",
    }:
        return mobile_hotspot_off()


    # -----------------------------------------------------
    # NIGHT LIGHT
    # -----------------------------------------------------

    elif command in {
        "night light on",
        "turn on night light",
        "enable night light",
    }:
        return night_light_on()

    elif command in {
        "night light off",
        "turn off night light",
        "disable night light",
    }:
        return night_light_off()


    # -----------------------------------------------------
    # NEARBY SHARING
    # -----------------------------------------------------

    elif command in {
        "nearby sharing on",
        "turn on nearby sharing",
        "enable nearby sharing",
    }:
        return nearby_sharing_on()

    elif command in {
        "nearby sharing off",
        "turn off nearby sharing",
        "disable nearby sharing",
    }:
        return nearby_sharing_off()


    # -----------------------------------------------------
    # LIVE CAPTIONS
    # -----------------------------------------------------

    elif command in {
        "live captions on",
        "turn on live captions",
        "enable live captions",
    }:
        return live_captions_on()

    elif command in {
        "live captions off",
        "turn off live captions",
        "disable live captions",
    }:
        return live_captions_off()


    # -----------------------------------------------------
    # ACCESSIBILITY
    #
    # The Quick Settings Accessibility tile is a submenu, not one
    # global on/off toggle. Opening it is valid; "turn off
    # accessibility" is ambiguous and must not blindly invoke the tile.
    # -----------------------------------------------------

    elif command in {
        "turn on accessibility",
        "accessibility on",
        "enable accessibility",
        "open accessibility",
        "accessibility panel",
        "open accessibility panel",
    }:
        return open_accessibility_panel()

    elif command in {
        "turn off accessibility",
        "accessibility off",
        "disable accessibility",
        "close accessibility",
    }:
        return (
            "Accessibility is a menu, not one switch. "
            "Tell me which feature to turn off, such as Narrator, "
            "Magnifier, or Live captions."
        )


    # -----------------------------------------------------
    # QUICK SETTINGS SUB-PANELS
    # -----------------------------------------------------

    elif command in {
        "open cast",
        "cast screen",
        "open cast panel",
    }:
        return open_cast_panel()

    elif command in {
        "open project",
        "project screen",
        "open project panel",
    }:
        return open_project_panel()


    # -----------------------------------------------------
    # SETTINGS PAGES - intentionally separate from ON/OFF
    # -----------------------------------------------------

    elif command in {
        "open wifi settings",
        "wifi settings",
    }:
        return open_wifi_settings()

    elif command in {
        "open bluetooth settings",
        "bluetooth settings",
    }:
        return open_bluetooth_settings()


    # -----------------------------------------------------
    # SOUND SETTINGS
    # -----------------------------------------------------

    elif (
        "open sound settings" in command
        or "open sound" in command
    ):

        return open_sound_settings()


    # -----------------------------------------------------
    # SCREENSHOT
    # -----------------------------------------------------

    elif (
        "take screenshot" in command
        or "take a screenshot" in command
        or "screenshot lelo" in command
        or "screenshot le" in command
        or "screenshot le lo" in command
    ):

        return take_screenshot()


    # =====================================================
    # SCREEN VISION
    # =====================================================

    elif (
        "what is on my screen" in command
        or "what's on my screen" in command
        or "whats on my screen" in command
        or "screen pe kya hai" in command
        or "explain my screen" in command
        or "explain this screen" in command
        or "read my screen" in command
        or "describe my screen" in command
        or "describe this screen" in command
        or "check my screen" in command
        or "look at my screen" in command
        or "see my screen" in command
    ):

        return analyze_screen()


    # =====================================================
    # VOLUME
    # =====================================================

    # Exact presets first so phrases such as "volume half kar de"
    # never fall into the generic volume-down branch.
    elif command in {
        "max volume",
        "maximum volume",
        "volume max",
        "volume maximum",
        "full volume",
        "volume full",
        "volume full kar de",
        "volume full karde",
        "volume ful kar de",
        "volume ful karde",
        "full kar de",
        "full karde",
        "ful kar de",
        "ful karde",
        "set volume to maximum",
        "set volume to max",
        "set volume to 100",
        "set volume to 100 percent",
        "volume 100",
        "volume 100 percent",
        "volume hundred",
    }:
        return volume_max()

    elif command in {
        "half volume",
        "volume half",
        "volume half kar de",
        "volume half karde",
        "volume aadha kar de",
        "volume aadha karde",
        "aadha volume",
        "set volume to half",
    }:
        return set_volume(50)

    elif command in {
        "min volume",
        "minimum volume",
        "volume min",
        "volume minimum",
        "set volume to minimum",
        "set volume to min",
        "set volume to 0",
        "set volume to 0 percent",
        "volume 0",
        "volume 0 percent",
        "volume zero",
    }:
        return volume_min()

    elif (
        volume_match := re.fullmatch(
            r"(?:set\s+)?(?:the\s+)?volume"
            r"(?:\s+ko)?(?:\s+(?:to|at))?\s+"
            r"(\d{1,3})(?:\s*(?:%|percent))?"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_volume(
            int(volume_match.group(1))
        )

    elif (
        reverse_volume_match := re.fullmatch(
            r"(\d{1,3})(?:\s*(?:%|percent))?\s+volume"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_volume(
            int(reverse_volume_match.group(1))
        )

    # Relative controls remain fast media-key actions.
    elif (
        "volume up" in command
        or "increase volume" in command
        or "volume increase" in command
        or "volume badha" in command
        or "volume bada" in command
    ):
        return volume_up()

    elif (
        "volume down" in command
        or "decrease volume" in command
        or "volume decrease" in command
        or "volume kam" in command
        or "volume ghata" in command
    ):
        return volume_down()

    elif command in {
        "mute",
        "mute volume",
        "volume mute",
        "sound mute",
    }:
        return mute_volume()

    elif command in {
        "unmute",
        "unmute volume",
        "volume unmute",
        "sound unmute",
    }:
        return unmute_volume()

    # =====================================================
    # BRIGHTNESS
    # =====================================================

    elif command in {
        "max brightness",
        "maximum brightness",
        "brightness max",
        "brightness maximum",
        "full brightness",
        "brightness full",
        "brightness full kar de",
        "brightness full karde",
        "set brightness to maximum",
        "set brightness to max",
        "set brightness to 100",
        "set brightness to 100 percent",
    }:
        return set_brightness(100)

    elif command in {
        "half brightness",
        "brightness half",
        "brightness half kar de",
        "brightness half karde",
        "brightness aadhi kar de",
        "brightness aadhi karde",
        "aadhi brightness",
        "set brightness to half",
    }:
        return set_brightness(50)

    elif command in {
        "min brightness",
        "minimum brightness",
        "brightness min",
        "brightness minimum",
        "brightness zero",
        "set brightness to minimum",
        "set brightness to min",
        "set brightness to 0",
        "set brightness to 0 percent",
    }:
        return set_brightness(0)

    elif command in {
        "brightness up",
        "increase brightness",
        "brightness badha de",
        "brightness badhao",
    }:
        return brightness_up()

    elif command in {
        "brightness down",
        "decrease brightness",
        "brightness kam kar",
        "brightness ghata de",
    }:
        return brightness_down()

    elif (
        brightness_match := re.fullmatch(
            r"(?:set\s+)?(?:the\s+)?brightness"
            r"(?:\s+ko)?(?:\s+(?:to|at))?\s+"
            r"(\d{1,3})(?:\s*(?:%|percent))?"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_brightness(
            int(brightness_match.group(1))
        )

    elif (
        reverse_brightness_match := re.fullmatch(
            r"(\d{1,3})(?:\s*(?:%|percent))?\s+brightness"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_brightness(
            int(reverse_brightness_match.group(1))
        )


    # =====================================================
    # POWER MODE
    # =====================================================


    # -----------------------------------------------------
    # ENERGY SAVER ON
    # -----------------------------------------------------

    elif (
        "turn on energy saver" in command
        or "energy saver on" in command
        or "battery saver on" in command
        or "power saving on" in command
    ):

        return energy_saver_on()


    # -----------------------------------------------------
    # ENERGY SAVER OFF
    # -----------------------------------------------------

    elif (
        "turn off energy saver" in command
        or "energy saver off" in command
        or "battery saver off" in command
        or "power saving off" in command
    ):

        return energy_saver_off()


    # =====================================================
    # LOCK
    # =====================================================

    elif (
        "lock laptop" in command
        or "lock computer" in command
        or "lock my laptop" in command
        or "laptop lock kar" in command
    ):

        return lock_pc()


    # =====================================================
    # SHUTDOWN
    # =====================================================

    elif (
        "shutdown laptop" in command
        or "shutdown computer" in command
        or "shut down laptop" in command
        or "shut down computer" in command
        or "laptop band kar de" in command
        or "laptop band karo" in command
    ):

        return shutdown_pc()


    # =====================================================
    # RESTART
    # =====================================================

    elif (
        "restart laptop" in command
        or "restart computer" in command
        or "reboot laptop" in command
    ):

        return restart_pc()


    # =====================================================
    # CANCEL SHUTDOWN / RESTART
    # =====================================================

    elif (
        "cancel shutdown" in command
        or "cancel shut down" in command
        or "cancel restart" in command
    ):

        return cancel_shutdown()


    # -----------------------------------------------------
    # AMBIGUOUS QUICK-CONTROL SPEECH
    #
    # Offline ASR can occasionally return a sentence containing control
    # names without a reliable action word. Never invent a state change.
    # -----------------------------------------------------

    elif (
        "wifi" in command
        and "bluetooth" in command
        and not re.search(
            r"\b(turn|switch|enable|disable|on|off|status|check)\b",
            command
        )
        and not command.startswith(
            (
                "what ",
                "why ",
                "how ",
                "explain ",
                "difference ",
            )
        )
    ):
        return (
            "I heard Wi-Fi and Bluetooth, but not a clear action. "
            "Please say exactly turn on or turn off the control you want."
        )


    return None
