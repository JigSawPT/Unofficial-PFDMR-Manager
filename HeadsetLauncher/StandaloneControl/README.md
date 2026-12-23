# StandaloneControl

The part of the Manager that shows the headset on the PC and controls it. It talks to the headset through Android's own debugging
connection (ADB). It needs no root and never writes to the files of an installed app.

## How a session works

1. `unified_mouse.py --live` starts it. `transport.py` finds the headset (USB or Wi-Fi) and checks that it is the one this PC was set up with.
2. `../Mouse/owner.py` keeps the headset awake and remembers the settings it will put back.
3. `game_panel.py` is the control window. The picture is the headset's own H.264 stream, sent by scrcpy and decoded with PyAV.
4. **Cursor mode** moves a pointer in the Home and in 2D apps. A small temporary widget (`home_widget.py`, `HomeHandBridge.cs`) receives it inside the Home and is removed when the session stops.
5. **Motion controllers mode** publishes two virtual controllers (`native/controller.c`, `native/simulated_connection.cpp`). For the few supported apps that Android marks as debuggable, the input library is loaded through Android's debugger (`LoadAgent.java`). The app's files are not changed.
6. When the session stops, the settings go back to what they were. If the PC disappears, the headset puts tracking, hand tracking and its sensors back by itself after about 15 seconds; the Manager offers to put the rest back the next time it opens.

## Where things are

| Files | Purpose |
|---|---|
| `session.py`, `live_session.py`, `simulated_session.py` | The session and its steps |
| `game_panel.py`, `control_layout.py`, `window_stream.py` | The control window and the 2D app navigator |
| `workarounds.py` | The list of functions and fixes, with their switches |
| `steamlink.py`, `steamlink_guard.py`, `virtualdesktop.py`, `steamvr_*.py`, `pcvr_*.py` | PC VR connections |
| `headset_care.py`, `headset_options.py`, `headset_battery.py`, `tracking.py`, `extreme_savings.py` | Headset settings |
| `hub_control.py` | Installs and talks to the app in `../Hub/` |
| `pc_traces.py` | Lists and removes what the Manager added to the PC |
| `support_log.py` | The ZIP for a problem report, with personal details taken out |
| `native/`, `keyboard_input/`, `wifi_java/`, `telemetry_java/` and the `.java` files here | Sources of the small programs that run in the headset |
| `build/` | Those programs already built. `receipt.json` holds the SHA-256 of each source and each result, and a session refuses to start if they do not match |

## Rebuild the headset programs

`python -B HeadsetLauncher/StandaloneControl/build.py` (and `build_simulated.py`, `build_keyboard.py`, `build_system_dialog.py`,
`build_wifi.py`, `build_telemetry.py`). They need the Android NDK, and the SDK and JDK that `.tools/wifi-auto/setup_sdk.py` and
`.tools/cpu-lease/setup_tools.py` download. The three `native/build_*.py` scripts also need R8 8.13.25:
save `https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.13.25/r8-8.13.25.jar` in `.tools/dl-r8/`. APKs are signed with a key of your own; none is in this repository.
