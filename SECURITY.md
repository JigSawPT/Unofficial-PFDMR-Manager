# Security

PFDM Manager talks to your headset through Android's own debugging connection (ADB over USB or Wi-Fi). What that means for your network and your headset is described in **Security notes** in [docs/limites.md](docs/limites.md). While a mirror or control session runs, the headset's picture and sound pass through a local port on this PC, which other programs on this PC could read; it closes with the session. For the few supported games controlled through Android's debugger, a local debugger port on this PC is opened briefly while the input library loads and is closed as soon as loading finishes.

## Reporting a problem

- **Something that could let another person reach your headset or your PC:** report it privately, from this repository's **Security** tab (**Report a vulnerability**), or send a direct message to the person who posted the Manager on the Play For Dream Discord. Please do not post the details in public until it is fixed.
- **Anything else that breaks:** open an issue (the form asks for what is needed) or write in the [help and feedback thread](https://discord.com/channels/1283738782054744107/1585336153274585283) on the Play For Dream Discord.

## Before you post

Logs and screenshots can contain your headset's serial number, your home network address, your Wi-Fi name, your Windows user name (it is part of every folder path under `C:\Users`) and the list of installed apps on your headset. In the Manager, **Manager → Save logs for a problem report…** makes a ZIP of the logs with those taken out. Names of PC games can still be in it, so look through it before attaching it. From screenshots and files you add by hand, remove them yourself. The **Copy** button of a Manager warning already writes your Windows user folder as `%USERPROFILE%`.
