# Unofficial PFDMR Manager

[Deutsch](README.de.md)

**Put your headset on to enjoy it. Do everything else from your PC.**

Leave your Play For Dream MR on the desk and use it from your PC, with your mouse, keyboard or gamepad: open apps, change settings, install an app, get a PC VR game running.
When you put it on, it is ready. While you play PC VR, the Manager stays in the background, keeps the headset's Wi-Fi awake and helps Steam Link recover when it gets stuck.

Free and open source. No root, no modified apps, nothing flashed.

Questions, problems or ideas? Write in the [help and feedback thread](https://discord.com/channels/1283738782054744107/1585336153274585283) on the Play For Dream Discord (you need to be a member there).

> Not made, endorsed or supported by Play For Dream.

## What it does

**Ever wanted to use the headset's Home and apps from your PC, with your mouse and keyboard?**

**Cursor mode** shows the Home on your PC and lets you click it with your mouse. Open apps, scroll the App Store, change Android settings, type with your keyboard.
When a 2D app is open, a button with its name appears above the picture. Press it and the app shows straight and live, like a window on your PC: click, drag, scroll, type, and copy and paste between your PC and the app.
If Android or the headset asks a question, you can read it and answer it from your PC.

**Ever opened Steam Link and stayed on its window, never reaching SteamVR? Or had the whole headset restart?**

Leave the Manager open while you play PC VR, and it helps prevent both. [More in the user guide](docs/user-guide.md#pc-vr).

**Ever wanted to test a VR app on the headset without wearing it or touching the controllers?**

**Motion controllers mode** puts two virtual controllers inside the headset.
You aim, press and move with your PC mouse, keyboard or gamepad, and watch the result on your PC.
Results vary per app.

**Ever wanted to check a SteamVR game and set it up right before you put the headset on?**

**PC VR Direct** connects the headset through Steam Link or Virtual Desktop and shows the game on a PC monitor.
It can also add two virtual controllers to SteamVR, so you test the game with your PC mouse, keyboard or gamepad instead of the headset's controllers.
Get through the menus, change the settings, then put the headset on when it is ready.

**Ever lost the Wi-Fi connection to the headset and had to start over?**

The headset forgets your PC after a week without the USB cable, and turns its wireless connection off every time its Wi-Fi drops or it restarts.
The Manager takes care of both, so your PC finds the headset again by itself on the networks where you already used it.
If the connection is already lost, **Pair Wi-Fi by USB** brings it back with the cable, and **Pair by code** without one.

**Ever wanted more control over your headset's battery and power consumption?**

Set a charging limit, choose how much processing power to use, save your own power profiles, or pick one of three modes:

- **Default** for 3D games on the headset.
- **Eco** for PC VR streaming.
- **Ultra eco** for 2D apps and light video.

The Manager can also apply your mode again after the headset restarts, save more power when the battery runs low (experimental), and warn you when the charger is charging slowly, with what to do.

**Ever wanted to have your headset ready before you even pick it up?**

Wake it from your PC, check the battery and connection, open an app and prepare SteamVR.

- **Do the lenses fog up?** Headset Care warms the front visor for a few minutes before you put the headset on. The screens stay off while it warms, or on if you want it faster, and it stops by itself when you put the headset on.
- **Did you find it switched off, out of your PC's reach?** Overnight always-on stops the headset from shutting down while it sleeps and keeps its Wi-Fi up, so your PC still reaches it in the morning.

**Ever felt that the horizon in the headset is slightly tilted?**

**Level headset view** (experimental) straightens it inside the headset, up to 2° to either side. In the control window it is called **Adjust horizon in headset**. The tilt you see can still change as you turn your head.
And if the headset rests at an angle on your desk, **Straighten picture on PC** levels the picture on your PC, and your clicks follow it.

**Ever wanted to see exactly what the headset is showing?**

- See the left eye in 2D, or both eyes in 3D Half SBS, over Wi-Fi or USB.
- Choose the mirror. **Raw**, the default, is sharper, and lighter on the headset and on Wi-Fi, but some games' start screens do not show in it. **Standard** shows everything exactly as it appears in the headset.
- Choose from six picture sizes, up to the largest the headset gives.
- Hear the headset's sound on your PC, take screenshots and record ten-second videos.
- Turn the headset's own displays off while it sits on the desk.

**Ever wanted to change headset settings without digging through menus in VR?**

Change them from your PC, in one window: render resolution, Home refresh rate, how much the Home replaces the room, volume, safety boundary, field-of-view indicator, motion compensation, Low Light Mode, and when it shuts down while asleep.
You also get a few things the headset does not have:

- **A lighter Home.** A smaller Home picture asks less of the headset. Text in the Home gets a little softer.
- **A better picture on your PC.** Choose how much of your Wi-Fi the picture may use. And when pictures arrive late, choose between a smoother picture and one with less delay.
- **Live readings.** See the battery of the headset and of the controllers, the frame rate, the temperature, and how fast the battery charges or drains. You can save the headset's readings to a file and compare them later.

**Ever wanted to install or update Steam Link without a store?**

The Manager uses the Steam Link APK that Valve ships inside SteamVR on your PC.
Nothing is downloaded, nothing is modified, the signature is checked, your app data is kept.
A small dot on the button tells you when SteamVR has a newer version than the headset.
If a new Steam Link will not connect, the same button can put back an earlier version that the Manager saved.

**Ever wanted to install an app and try it right away?**

Drop an APK on the Manager: it backs up the version already installed, installs the new one, opens it on the headset and leaves it ready to control from your PC.
The same list removes apps too, with a second press to confirm.

**Ever wanted to keep using your PC while you control the headset?**

The control window can run inside Windows Sandbox (experimental). It needs Windows Pro, where you turn on Windows Sandbox once in Windows Features.
Your own mouse and keyboard stay free for your work. The picture is slower there.

## The Manager inside the headset

The Manager also has an app of its own for the headset. It is optional, and it opens as a window in the headset's Home, so you can use it while you wear the headset:

- Open your apps from a grid.
- Open Steam Link with the Manager's protection against headset restarts.
- Straighten the horizon while you look at it (**Level headset view**).
- Keep the headset's Wi-Fi awake all the time, so other streaming apps stutter less too.
- Clear a stuck Lost Tracking message.

It comes back by itself when you leave a VR game. Install it from **Manager → Headset app** on your PC. After each headset restart, open the Manager on your PC once; from then on the headset app works with the PC switched off. More in the [user guide](docs/user-guide.md#the-manager-inside-the-headset).

## More it does

**Sharper picture through Steam Link.** A box in **PC VR Direct**, off by default. SteamVR then sends 1920 pixels per eye instead of Steam Link's usual 1536, at up to 400 Mbps, with its own sharpening: fine text and edges look clearly sharper. In our test the picture stayed at 80 frames a second, with about 1 ms more delay. It needs a strong Wi-Fi near the headset and asks more of your graphics card and of the headset: if the picture stutters or breaks up, untick it.

**Lost Tracking fixed without wearing the headset.** If the headset is stuck on a Lost Tracking card, the Manager fixes it when a session starts. In Cursor, Motion controllers and mirror sessions it also fixes it by itself if the card stays for 15 seconds, and the **Fix tracking** button fixes it at once.

**A view that stays still.** A headset resting on the desk slowly turns its view by itself. The Manager stops that, even in a dark room, so the Home and your app stay in front of you. In the Home you can also turn the view with the mouse, or with Q and E, and bring it back with one button.

**Keep apps running without wearing the headset.** During a session, apps keep running while the headset rests on your desk, and when you take it off after wearing it. In **Headset settings** you can choose to let them pause when you take it off, or to let apps see your blinks while you wear it (experimental).

**Wi-Fi connection test.** In **Headset settings**, compare ping and short data drops with and without the Wi-Fi setting you choose, and see whether low latency helps on your network. If you don't use a Dream Box, you can also pause the headset's search for one during sessions.

**A gamepad in 2D apps.** Use your PC gamepad in the headset's 2D Android apps.

**Runs in the background.** Close the window and the Manager keeps running as an icon next to the clock. It can start with Windows, and each of its windows opens on the monitor you choose.

**Screens off sooner on the charger (experimental).** An option in **Headset settings**, off by default: when the headset wakes up on its charger and nobody is wearing it, the screens are meant to go off after about 20 seconds. Useful if **Screen off after** is long. It may also help protect the screens from burn-in (not tested).

**Almost every fix has its own switch.** Some of what the Manager does only works around faults in the headset software, Steam Link, SteamVR or Virtual Desktop. **Manager → Manager functions and fixes** lists each one: what happens, what the Manager does and where we saw it. When a new version fixes the problem, switch that fix off. **Turn all fixes off** lets you try a new version as it is. Four automatic actions have no switch; the last tab explains them.

**Command line.** Most of the above also works from a terminal with `pfdm.ps1`, with JSON output for your own scripts. In the Manager's folder, `powershell -ExecutionPolicy Bypass -File pfdm.ps1 help` lists what it can do.

## What we did not build, on purpose

Full app management, the headset microphone on the PC and an in-headset performance HUD already exist in other community tools. Use them alongside the Manager.

## What you need

- A Play For Dream MR on firmware `D3_4.7.0.191` or `D3_4.7.0.190`. On another firmware the Manager warns and lets you try; see [A headset firmware this Manager was not tested on](docs/user-guide.md#a-headset-firmware-this-manager-was-not-tested-on).
- A Windows 11 PC (64-bit) on the same Wi-Fi network as the headset.
- A USB data cable for the first connection, or **Pair by code** if you have none.
- USB Debugging turned on in the headset: Settings → General → About → Developer Mode → USB Debugging.

The Manager also needs Microsoft's .NET 8 Desktop Runtime (or a newer one). If your PC does not have it, the Manager asks once and installs it, and Windows asks for your permission.

## Getting started

| Download | Size | What to expect |
|---|---|---|
| `PFDM-Manager-program.zip` | About 6 MB | Downloads the tools it needs (about 430 MB) the first time you open it. |
| `PFDM-Manager-offline.zip` | About 310 MB | Almost everything is inside, .NET included, but this PC needs internet once: only three downloads are left, about 191 MB in all (PyAV, FFmpeg and Android APK tools). They are not inside the ZIP for licence reasons. |

1. Download one of the two. Before unzipping, right-click the ZIP, choose **Properties**, tick **Unblock** and press **OK**. This stops the "Windows protected your PC" warning when you open the program. Then unzip it anywhere.
2. Open `Start-PFDM-Manager.cmd` (double-click). The first time, it installs .NET if your PC needs it and prepares the Manager's own tools inside its folder. It downloads them from their publishers and checks each file. With the offline ZIP and no internet, tick **Work offline** and press **Prepare tools**: the Manager opens, and it offers those three downloads when you first need them. The small ZIP needs internet the first time.
3. Follow the setup guide: plug the USB cable, press **Install USB driver** (Windows asks for administrator rights), allow this PC in the headset, pair Wi-Fi, unplug the cable, see the headset picture. Without a cable, use **Pair by code**; it needs no driver.
4. If Windows asks whether the Manager's adb may use the network, choose **Allow**, or the Manager cannot find the headset over Wi-Fi.

You may have to put the headset on to approve a permission. You can reopen the guide at any time with **Setup guide**.

**If Windows warns you.** The Manager is free software and is not signed with a publisher certificate, so Windows does not know it yet. If it shows "Windows protected your PC", press **More info**, then **Run anyway**. If it shows "Open File - Security Warning", press **Run**. If Smart App Control blocks it, read [Honest limits](#honest-limits) first.

## The main window

| Card | What it is for |
|---|---|
| **Headset connection** | Wi-Fi or USB, **Pair Wi-Fi by USB** and **Pair by code** |
| **Picture, tracking and sound** | Settings for Mirror, Control and PC VR on this PC: 2D or 3D, tracking, frame rate, Raw or Standard mirror, quality, sound |
| **See or control the headset** | **Start mirroring** (view only), **Cursor mode** for Home & 2D apps, **Motion controllers** for immersive apps |
| **PC VR games on this PC** | **PC VR Direct**: open and control PC VR games through SteamVR or Virtual Desktop |
| **Apps on the headset** | Open apps, install or update an APK, update Steam Link |

Below the cards: **Headset settings** and the **Manager** menu. At the bottom: **Stop session**, **SOS · recovery controls** and **Take back headset control (Ctrl+Alt+F10)**.

**Getting the headset back.** **Stop session** ends the session and restores the settings it changed. If something goes wrong, **Take back headset control**, or Ctrl+Alt+F10, takes the headset back at once: it releases the PC mouse, stops our helpers, goes Home, turns tracking and displays back on, and puts hand tracking back as it was.
If the Manager or the PC stops in the middle of a session, the headset puts tracking, hand tracking and its sensors back by itself within about 15 seconds, and the next time the Manager opens it offers to put the rest back as it was.

Full instructions are in the [user guide](docs/user-guide.md).

## Good to know

- **Some actions need a small helper app on the headset** (`pt.pfdm.standaloneinput`). Controlling the headset with the mouse and keyboard needs it, and so does finding the headset again after its Wi-Fi drops. The Manager asks first and installs it only if you press Continue. The first time you connect with Steam Link, the Manager installs Steam Link again over itself, so it gets the permissions it asks for; its data stays. Your other apps are not changed or removed.
- **Using your real controllers.** On firmware 191, you can leave the real controllers charging while you use the virtual ones. Pick a real controller up and it takes control. If the Manager asks you to switch one off, hold its Menu button for a few seconds. Hand tracking is off while the virtual controllers run and comes back when you stop.
- **Some games are controlled through Android's debugger.** For a few games the Manager attaches the debugger to the running game and loads its own input library. The game's files are not changed.
- **Wireless debugging stays on.** The Manager talks to the headset through Android's wireless debugging. Only a PC you have authorised in the headset can use it, but it is reachable on whatever network the headset joins. Turn USB Debugging off in the headset before taking it to a network you do not trust.
- **Your PC stays allowed.** Android forgets a PC after a week without the USB cable. **Keep this PC allowed** turns that off in the headset, for every PC you have authorised. It is on from the start: the Manager tells you the first time it opens, and you can switch it off there. Details are in the [security notes](docs/limites.md#security-notes).
- **Tools it downloads to its own folder:** scrcpy with the adb it carries (Genymobile), Android build-tools (Google), FFmpeg, Python with three modules (Pillow, PyAV and NumPy) and a Java runtime. The offline package already has them inside, except PyAV, FFmpeg and Android build-tools. Versions and licences are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The Manager's own code is under the MIT licence: see [LICENSE](LICENSE).
- **Source code of the free-software parts.** The Java runtime in the offline package is under the GPL (with the Classpath Exception): we offer its source in writing, and Adoptium publishes it too. PyAV and FFmpeg (GPL) are downloaded from their own publishers, and the libraries inside scrcpy are under the LGPL. See the *Offer of source code* in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#offer-of-source-code-gpl-and-lgpl-parts).
- **Before deleting the Manager's folder,** press **Manager → Remove everything the Manager added to this PC**. It lists what the Manager added outside its folder and removes it, with one Windows prompt. The USB driver stays unless you tick **Also remove the USB driver**, because other Android tools may use it. Already deleted the folder? A small script finds the same things: see [What stays on this PC](docs/limites.md#what-stays-on-this-pc).

## Honest limits

- Made for the Play For Dream MR on firmware 191 and 190, by one person: expect rough edges.
- It works around the headset's software instead of changing it. A firmware update can stop a fix from working until the Manager catches up.
- Virtual controllers do not work the same in every app. Aiming at moving targets in games is not reliable yet.
- The picture on the PC arrives with a delay.
- Windows Smart App Control blocks programs that are not signed by a trusted publisher and that Microsoft does not know yet. PFDM Manager is not signed, so with Smart App Control On, Windows blocks it, and the Manager's start window says so. The only way to run it is to turn Smart App Control off (Windows Security > App & browser control > Smart App Control settings). That is your choice. On Windows 11 kept up to date, you can turn it back on later in the same place; on older versions it cannot be turned back on without reinstalling Windows. The Manager never changes this setting.
- Tested on one Windows 11 PC and a clean virtual machine, with one headset. If something breaks, please tell us: open a GitHub issue in this repository or write in the [Discord thread](https://discord.com/channels/1283738782054744107/1585336153274585283). **Manager → Save logs for a problem report…** makes a ZIP to attach, with your personal details taken out. Security problems: see [SECURITY.md](SECURITY.md).

The full list is in [known limits](docs/limites.md).

## Planned

Not in this release:

- **Alternative Homes:** choose another Home for the headset from the Manager, and go back to the original when you want.
- **Move windows in the Home with your mouse:** grab a window by its bar to move it, bring it nearer or farther with the wheel, and turn or resize it with Shift and the wheel.
- **Other PC VR streaming apps:** work alongside other ways of streaming PC VR to the headset, as the Manager already does with Steam Link and Virtual Desktop.
- **Controller vibration that does not stop:** in some PC VR games a vibration keeps going until the next one. A way to stop it from the PC, without opening the SteamVR menu.
- **DeoVR remote control:** play, pause and skip in DeoVR from your PC, through DeoVR's own remote-control setting. It works, but has no button yet; tell us if you would use it.

## For developers

| Path | Purpose |
|---|---|
| [`HeadsetLauncher/`](HeadsetLauncher/README.md) | The Windows program, and the Python part that shows and controls the headset |
| `.tools/` | Scripts it uses to talk to the headset, and the ones that download the other tools |
| `docs/` | User guide, known limits and a quick start for AI agents |

Build the program with `powershell -NoProfile -ExecutionPolicy Bypass -File HeadsetLauncher/Build.ps1` (.NET 8 SDK). It runs the program's own self-check at the end. The full test suites are not in this repository: most of them need the headset and the PC they were written for.

Root, bootloader unlocking, firmware flashing and changes to third-party APKs are out of scope for this project.

## Documentation

| Document | Content |
|---|---|
| [User guide](docs/user-guide.md) | How to use each window |
| [What changed in each version](CHANGELOG.md) | One or two lines for each version, the newest first |
| [Known limits](docs/limites.md) | What does not work, what is still open, and the security notes |
| [Quick start for AI agents](docs/ai-quickstart.md) | Starting and checking a PC VR game from another project |
| [Security](SECURITY.md) | How to report a security problem |
