# Vader 5 Studio

Linux driver and settings app for the Flydigi Vader 5 Pro.

![Buttons page](docs/screenshot.png)

## Install (CachyOS / Arch)

1. If you have another driver for this controller (vader5-pro-linux-fix, tux-invader, padctl...), remove it first.
2. Download the [latest release](https://github.com/Denkiyaa/vader5-studio/releases/latest) and install it:
   `sudo pacman -U vader5-studio-1.1.2-1-any.pkg.tar.zst`
3. Unplug the receiver or cable and plug it back in.
4. Open **Vader 5 Studio** from the application menu. The driver starts on first launch and then at every login.

If Steam was running, restart it afterwards. When upgrading, also run `systemctl --user restart vader5-studio`.

## Features

- Every button (including C, Z, LM, RM, M1-M4 and FN) can be mapped to a controller button, key, mouse button or macro,
  with turbo and a second button layer
- Macros, built by hand or recorded from the controller
- Sticks: deadzone, response curve, mouse / WASD / arrow keys / scroll
- Triggers: start, end, instant fire
- Gyro aiming as mouse or stick
- Rumble strength, trigger motors, LED effects
- Profiles that switch automatically per game
- Battery level and warning, sleep time and the controller's built-in filters
- Settings keep applying with the window closed; the app can stay in the tray

Buttons, macros, sticks, gyro and profiles run on the PC; the controller's own profiles are not touched.

## Steam Input

Games see the controller as a DualSense Edge, so gyro and the back buttons can be configured in Steam Input. Leave
Gyro > Output on "Let Steam / the game use it" and enable Steam Input for PlayStation controllers in Steam.

If you don't want PlayStation icons, switch to Xbox Elite 2 on the "Controller and Driver" page, but Steam then can't see
the gyro.

## Known limits

- 1.1.2 was tested with a virtual controller built from real recordings, not with a real one.
- Firmware can't be updated; that needs the Windows app.
- LM, RM and Turbo have no counterpart on the DualSense Edge; you can assign them on the Buttons page.
- The controller sends the Turbo button as a short tap, so it can't be held.
- On firmware 7.2 and later, the "Color per zone", "Wave" and "Blinking" effects and the built-in filters are unavailable.

## Troubleshooting

    vader5-studio status
    journalctl --user -u vader5-studio -b

**Games show two controllers:** "DualSense Edge" is this driver's virtual controller; use that one. "Generic X-Box pad" is
the controller itself, which is hidden while the driver runs. If it stays visible, unplug the receiver and plug it back
in; `basic_pad_hidden` should be `true` in the output of `vader5-studio status`.

## Uninstall

    systemctl --user disable --now vader5-studio
    sudo pacman -Rs vader5-studio

Settings are kept in `~/.config/vader5-studio`; delete that folder to remove them too.

## Development

`tests/run.sh` runs the tests in a QEMU virtual machine, `packaging/build.sh` builds the package.

## Credits and license

GPL-3.0-or-later. The DualSense Edge descriptor comes from hhd (LGPL-2.1-or-later). Protocol knowledge builds on the work of
tux-invader (GPL-3.0; also the source of the recordings in `tests/data`), OpenVader (MIT), OpenFlydigi (MIT), padctl,
Vader5-Control and SDL (zlib). Not affiliated with Flydigi.
