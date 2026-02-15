#!/usr/bin/env python3
"""Ubuntu Studio Audio Configuration — main entry point.

This replaces the original Zenity-based bash script with a Python
application that uses GTK 4 (libadwaita) or Qt 6 (PyQt6) depending
on the running desktop environment.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# Ensure the package directory is importable when launched from /usr/bin
_pkg_dir = Path(__file__).resolve().parent
if str(_pkg_dir) not in sys.path:
    sys.path.insert(0, str(_pkg_dir.parent))

from backend.audio_config import (  # noqa: E402
    APP_TITLE,
    JACK_BOOL_PARAMS,
    JACK_PARAM_DESCRIPTIONS,
    SELF_CONNECT_DESCRIPTIONS,
    SELF_CONNECT_MODES,
    BootParams,
    JackConfig,
    audio_limits_configured,
    cli_dummy_start,
    cli_dummy_stop,
    cli_startup,
    cli_write_params,
    dpkg_installed,
    dummy_device_active,
    dummy_device_disable,
    dummy_device_enable,
    dummy_device_start,
    dummy_device_stop,
    firstrun_marker_exists,
    get_default_quantum,
    get_user_quantum,
    has_gnome_pw_extension,
    has_plasma_pw_widget,
    install_pipewire_config,
    is_live_session,
    is_pipewire_config,
    is_pulseaudio_config,
    pipewire_jack_enabled,
    read_boot_params,
    read_jack_config,
    run_installer_fix,
    toggle_pipewire_jack,
    touch_firstrun_marker,
    user_in_audio_group,
    validate_quantum,
    write_boot_params,
    write_jack_config,
)
from ui.base import AudioConfigUI, ChecklistItem  # noqa: E402
from i18n import _  # noqa: E402


# ======================================================================
# Desktop-environment detection & toolkit selection
# ======================================================================


def _detect_toolkit() -> str:
    """Return ``"qt"`` or ``"gtk"`` based on the running DE."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    session = os.environ.get("DESKTOP_SESSION", "").lower()
    if "kde" in desktop or "plasma" in desktop or "plasma" in session:
        return "qt"
    return "gtk"


def _create_ui() -> AudioConfigUI:
    """Instantiate the correct UI backend, with fallback."""
    preferred = _detect_toolkit()
    if preferred == "qt":
        try:
            from ui.qt_ui import QtUI
            ui = QtUI()
            ui.init()
            return ui
        except ImportError:
            pass  # fall through to GTK
    try:
        from ui.gtk_ui import GtkUI
        ui = GtkUI()
        ui.init()
        return ui
    except ImportError:
        pass
    # Last resort: try Qt even on non-KDE desktops
    try:
        from ui.qt_ui import QtUI
        ui = QtUI()
        ui.init()
        return ui
    except ImportError:
        print(
            _("ERROR: Neither GTK 4 (python3-gi + gir1.2-adw-1) nor "
              "PyQt6 (python3-pyqt6) is available."),
            file=sys.stderr,
        )
        sys.exit(1)


# ======================================================================
# Application controller
# ======================================================================


def _configure_audio(ui: AudioConfigUI) -> None:
    """The 'Configure Current Audio Configuration' flow (PipeWire path)."""

    # --- Check for desktop-specific PipeWire widgets ---
    if has_plasma_pw_widget():
        ui.show_info(
            APP_TITLE,
            _("You have the PipeWire Settings Plasma Widget installed.\n"
              "Use that to change the PipeWire Quantum & Sample Rate.\n"
              "(This is recommended if you are using KDE Plasma Desktop)\n"
              "You can find it in your system tray or add it to your panel."),
        )
        return

    if has_gnome_pw_extension():
        ui.show_info(
            APP_TITLE,
            _("You have the PipeWire Settings GNOME Shell Extension installed.\n"
              "Use that to change the PipeWire Quantum & Sample Rate.\n"
              "(This is recommended if you are using GNOME Shell)\n"
              "You can find it in Extension Manager if it's not already\n"
              "on your panel."),
        )
        return

    # --- Buffer / sample rate entry ---
    default_buf, default_rate = get_default_quantum()
    user_buf, user_rate = get_user_quantum()

    result = ui.show_entry(
        APP_TITLE,
        _("Please enter the values for the PipeWire Quantum &amp; Sample Rate\n"
          "configuration separated by a space.\n\n"
          "First value is the Buffer Size which can be one of:\n"
          "16, 32, 64, 128, 256, 512, 1024, 2048, or 4096\n\n"
          "Next value is the Sample Rate in Hertz (Hz) which can be one of:\n"
          "22050, 32000, 44100, 48000, 88200, 96000, or 192000\n\n"
          "Example (default): {default_buf} {default_rate}\n\n"
          "Leaving this blank will reset to default unless cancelled.\n"
          "Field is prepopulated with the current settings.\n\n"
          "If you're not sure what to do here, it's best to reset to\n"
          "defaults or leave current settings in place.\n\n"
          "Note: Defaults are controlled via the\n"
          "ubuntustudio-pwjack-config terminal command").format(
              default_buf=default_buf, default_rate=default_rate),
        default=f"{user_buf} {user_rate}",
        ok_label=_("Next"),
        cancel_label=_("Cancel"),
    )

    if result is None:
        return  # user cancelled

    if result.strip():
        parts = result.strip().split()
        if len(parts) != 2:
            ui.show_error(APP_TITLE, _("An error has occurred. Check your entry and try again."))
            return
        try:
            buf, rate = int(parts[0]), int(parts[1])
        except ValueError:
            ui.show_error(APP_TITLE, _("An error has occurred. Check your entry and try again."))
            return
        if not validate_quantum(buf, rate):
            ui.show_error(APP_TITLE, _("An error has occurred. Check your entry and try again."))
            return
    else:
        buf, rate = default_buf, default_rate

    # --- JACK boolean parameters ---
    cfg = read_jack_config()
    jack_items = [
        ChecklistItem(
            key=param,
            label=param,
            description=JACK_PARAM_DESCRIPTIONS[param],
            checked=cfg.bool_params.get(param, False),
        )
        for param in JACK_BOOL_PARAMS
    ]

    selected = ui.show_checklist(
        APP_TITLE,
        _("Select which JACK plugin options you would like"),
        jack_items,
        ok_label=_("Next"),
        cancel_label=_("Cancel"),
    )
    if selected is None:
        return

    new_bool_params = {p: (p in selected) for p in JACK_BOOL_PARAMS}

    # --- Self-connect mode ---
    sc_items = [
        ChecklistItem(
            key=mode,
            label=mode,
            description=SELF_CONNECT_DESCRIPTIONS[mode],
            checked=(mode == cfg.self_connect_mode),
        )
        for mode in SELF_CONNECT_MODES
    ]

    sc_mode = ui.show_radiolist(
        APP_TITLE,
        _("Select the self-connect mode. If you don't know what this is, leave it alone."),
        sc_items,
        ok_label=_("Apply"),
        cancel_label=_("Cancel"),
    )
    if sc_mode is None:
        return

    # --- Write configuration ---
    new_cfg = JackConfig(
        buffer_size=buf,
        sample_rate=rate,
        show_monitor=new_bool_params["jack.show-monitor"],
        merge_monitor=new_bool_params["jack.merge-monitor"],
        show_midi=new_bool_params["jack.show-midi"],
        short_name=new_bool_params["jack.short-name"],
        self_connect_mode=sc_mode,
    )
    write_jack_config(new_cfg)

    # Restart dummy if active
    if dummy_device_active():
        subprocess.run(
            ["systemctl", "--user", "restart", "ubuntustudio-dummy-audio.service"]
        )

    ui.show_info(
        APP_TITLE,
        _("PipeWire Quantum set to {buf} Buffer and {rate} Hz Sample Rate.\n\n"
          "jack.show-monitor   = {show_monitor}\n"
          "jack.merge-monitor  = {merge_monitor}\n"
          "jack.show-midi      = {show_midi}\n"
          "jack.short-name     = {short_name}\n"
          "jack.self-connect-mode = {self_connect}").format(
              buf=buf,
              rate=rate,
              show_monitor=str(new_cfg.show_monitor).lower(),
              merge_monitor=str(new_cfg.merge_monitor).lower(),
              show_midi=str(new_cfg.show_midi).lower(),
              short_name=str(new_cfg.short_name).lower(),
              self_connect=sc_mode),
    )


def _change_boot_params(ui: AudioConfigUI) -> None:
    """The 'Change Kernel Boot Parameters' flow."""
    params = read_boot_params()

    items = [
        ChecklistItem(
            key="preempt=full",
            label="preempt=full",
            description=params.PARAM_DESCRIPTIONS["preempt=full"],
            checked=params.preempt_full,
        ),
        ChecklistItem(
            key="threadirqs",
            label="threadirqs",
            description=params.PARAM_DESCRIPTIONS["threadirqs"],
            checked=params.threadirqs,
        ),
        ChecklistItem(
            key="rcu_nocbs=all",
            label="rcu_nocbs=all",
            description=params.PARAM_DESCRIPTIONS["rcu_nocbs=all"],
            checked=params.rcu_nocbs_all,
        ),
        ChecklistItem(
            key="nohz_full=all",
            label="nohz_full=all",
            description=params.PARAM_DESCRIPTIONS["nohz_full=all"],
            checked=params.nohz_full_all,
        ),
    ]

    selected = ui.show_checklist(
        APP_TITLE,
        _("Select which kernel boot parameters you would like. Default is first three."),
        items,
        ok_label=_("Apply (Password Required)"),
        cancel_label=_("Back"),
    )
    if selected is None:
        return

    new_params = BootParams(
        preempt_full="preempt=full" in selected,
        threadirqs="threadirqs" in selected,
        rcu_nocbs_all="rcu_nocbs=all" in selected,
        nohz_full_all="nohz_full=all" in selected,
    )

    ok = ui.show_progress(
        APP_TITLE,
        _("Applying boot parameters…"),
        lambda: write_boot_params(new_params),
    )
    if ok:
        ui.show_info(
            APP_TITLE,
            _("You must restart your computer for these changes to take effect."),
        )
    else:
        ui.show_error(
            APP_TITLE,
            _("An error has occurred or action was cancelled."),
        )


def _toggle_dummy(ui: AudioConfigUI) -> None:
    """Start / stop the dummy audio device."""
    active = dummy_device_active()

    if not active:
        text = _(
            "Sometimes, you may wish to enable a dummy audio device for your "
            "system audio or an audio application so that you don't "
            "inadvertently feed that to your main output or draw from your "
            "main input. This can be useful when you wish to send a music "
            "application to your DAW or other mixer without sending to your "
            "main system output. There may be other workflow reasons as well."
            "\n\nDo you wish to start a stereo dummy audio device?"
        )
        if ui.show_question(APP_TITLE, text, ok_label=_("Yes"), cancel_label=_("Go Back")):
            dummy_device_start()
            if ui.show_question(
                APP_TITLE,
                _("Would you like the dummy audio device to start at login?"),
            ):
                dummy_device_enable()
            else:
                dummy_device_disable()
    else:
        if ui.show_question(APP_TITLE, _("Would you like to stop the dummy audio device?")):
            dummy_device_stop()
            if ui.show_question(
                APP_TITLE,
                _("Would you like the dummy audio device to start at login?"),
            ):
                dummy_device_enable()
            else:
                dummy_device_disable()


def _toggle_pipewire_jack(ui: AudioConfigUI) -> None:
    """Enable / disable PipeWire-JACK."""
    if not toggle_pipewire_jack():
        ui.show_error(APP_TITLE, _("An error has occurred."))


# ======================================================================
# First-run / system check
# ======================================================================


def _check_system(ui: AudioConfigUI) -> bool:
    """Run initial system checks.  Returns False if we should exit."""
    if is_live_session():
        return True

    if not audio_limits_configured() or not user_in_audio_group():
        ui.show_info(
            APP_TITLE,
            _("Your system and/or user configuration is not optimally "
              "configured for audio production. In order to fix this, "
              "a system restart will be required."),
        )
        if run_installer_fix():
            touch_firstrun_marker()
            subprocess.run(["reboot"])
        else:
            ui.show_error(APP_TITLE, _("An error has occurred."))
        return False

    if not firstrun_marker_exists():
        touch_firstrun_marker()
        return False

    return True


# ======================================================================
# Main menu loop
# ======================================================================


def _main_loop(ui: AudioConfigUI) -> None:
    """Run the main menu in a loop until the user closes it."""

    while True:
        # Detect current state
        pw_config = is_pipewire_config()
        pa_config = is_pulseaudio_config()

        if not pw_config and not pa_config:
            ui.show_warning(
                APP_TITLE,
                _("A default Ubuntu Studio audio configuration package could "
                  "not be found. An audio configuration package will now be "
                  "installed."),
            )
            install_pipewire_config()
            ui.show_info(
                APP_TITLE,
                _("You must restart your computer for these changes to take effect."),
            )
            return

        if pipewire_jack_enabled():
            pw_jack_label = _("DISABLE PipeWire-JACK (to use JACKd2 with QJackCtl, for Advanced Users)")
        else:
            pw_jack_label = _("ENABLE PipeWire-JACK (Default Configuration)")

        active = dummy_device_active()
        dummy_label = _("STOP Dummy Audio Device") if active else _("START Dummy Audio Device")

        items = [
            ChecklistItem(
                key="configure",
                label=_("Configure Current Audio Configuration"),
                description="",
            ),
            ChecklistItem(
                key="boot",
                label=_("Change Kernel Boot Parameters"),
                description="",
            ),
            ChecklistItem(
                key="dummy",
                label=dummy_label,
                description="",
            ),
            ChecklistItem(
                key="pwjack",
                label=pw_jack_label,
                description="",
            ),
        ]

        choice = ui.show_radiolist(
            APP_TITLE,
            _("What would you like to do?"),
            items,
            ok_label=_("Continue"),
            cancel_label=_("Close"),
            width=600,
            height=450,
        )

        if choice is None:
            return  # user closed

        if choice == "configure":
            if pa_config:
                if ui.show_question(
                    APP_TITLE,
                    _("For your current audio configuration (JACK/PulseAudio), "
                      "please use Studio Controls.\n"
                      "Would you like to launch Studio Controls now?"),
                ):
                    subprocess.Popen(["studio-controls"])
                    return
            elif pw_config:
                _configure_audio(ui)

        elif choice == "boot":
            _change_boot_params(ui)

        elif choice == "dummy":
            _toggle_dummy(ui)

        elif choice == "pwjack":
            _toggle_pipewire_jack(ui)


# ======================================================================
# CLI entry points (no GUI)
# ======================================================================


def _handle_cli(args: list[str]) -> int:
    """Handle CLI-only sub-commands that need no UI.  Returns exit code."""
    cmd = args[0] if args else ""

    if cmd == "startup":
        cli_startup()
        return 0

    if cmd == "dummystart":
        cli_dummy_start()
        return 0

    if cmd == "dummystop":
        cli_dummy_stop()
        return 0

    if cmd == "writeparams":
        if len(args) >= 2:
            cli_write_params(args[1], args[2:])
        return 0

    return -1  # not a CLI command


# ======================================================================
# Entry point
# ======================================================================


def main() -> None:
    args = sys.argv[1:]

    # CLI sub-commands run without a toolkit
    if args:
        rc = _handle_cli(args)
        if rc >= 0:
            sys.exit(rc)

    # GUI path
    ui = _create_ui()

    if not _check_system(ui):
        sys.exit(0)

    _main_loop(ui)
    ui.quit()


if __name__ == "__main__":
    main()
