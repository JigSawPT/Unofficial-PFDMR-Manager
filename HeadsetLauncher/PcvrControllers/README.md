# Emulated controllers for PC VR games

This folder holds what the launcher uses to put two virtual controllers inside SteamVR, driven by this PC's mouse and keyboard:

- `package/pfdm_hidmaestro/` — the SteamVR driver (one DLL and its resource files). It presents itself as a pair of Oculus Quest 2 Touch controllers, because games written before SteamVR Input choose their control scheme from the controller's name.
- `source/` and `build.cmd` — the driver's code and how to rebuild it.
- `consumer.py`, `command_file_mutex.py`, `pfdm_ipc_atomic.dll` (code in `ipc_atomic.cpp`) — the process that hands the driver the position and buttons of both hands.
- `artifacts.json` — the hashes of the two DLLs; the consumer refuses to start if they do not match.

`../StandaloneControl/emulated_controllers.py` orchestrates it. The driver is registered in SteamVR only while a PC VR connection made by the launcher with the emulated-controllers option lasts; at the end it is unregistered and the SteamVR setting that was changed goes back to what it was. If a connection ends without that, see [What stays on this PC](../../docs/limites.md#what-stays-on-this-pc).

## Origin and licences

The driver derives from the [HIDMaestro](https://github.com/hifihedgehog/HIDMaestro) project (commit `b4d29d9f`), MIT licence, reproduced in `LICENSE.upstream.txt`. The `openvr_driver.h` header is Valve's (BSD licence in `LICENSE.openvr.txt`). Local changes: own IPC names, command lifetime validation, and the Touch identity.

## Known limits

- Tried with Steam Link and with Virtual Desktop, in a few games.
- While the connection lasts, Steam Link's hands are switched off as controllers (otherwise games use them instead of the emulated controllers).
- Physical controllers at the same time are not supported: SteamVR keeps the hand roles on the virtual ones until it restarts.
