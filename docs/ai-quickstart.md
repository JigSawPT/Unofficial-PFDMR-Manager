# Quick start for AI agents

For an agent that comes from another project and wants to use the headset through the Manager, for example to start a PC VR game and check that it runs. People using the Manager do not need this page.

Run the commands from the Manager's folder. Each one answers with one JSON line when you add `-Json`, and ends with an exit code other than 0 when it failed.

## Start a PC VR game, step by step

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 pcvr status -Json             # 1. is it free? (reads only)
powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 pcvr connect -Json            # 2. Steam Link and SteamVR; about 30 to 60 seconds, up to 5 minutes
# 3. start your game yourself, and give it time to load
powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 pcvr status -Json             # 4. picture_now must be "yes"
powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 pcvr picture C:\your\folder\game.png   # 5. what one eye of the headset shows
# 6. close your game yourself
powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 pcvr disconnect -Json         # 7. put the headset back as it was
```

- **Before all this, once:** a person has opened the Manager and finished its Setup guide. On a PC where that was never done, these commands cannot reach the headset. A command may also open a small question on the PC the first time (for example to install the Manager's helper): a person answers it. Steam Link must be installed on the headset and paired with this PC once.
- **Before step 1:** Steam must be open and signed in on the PC, and the headset on and on the same Wi-Fi network. PC VR always streams over Wi-Fi, also with a USB cable plugged in.
- **Step 1:** `picture_now: no, the headset is asleep` is normal here: `connect` wakes it. When `connection` is not `null`, a connection is open already. `opened_by` says by whom: one opened in the PC VR Direct window belongs to a person. `front_app` says what is on the headset now. If someone may be using it, stop and ask.
- **Step 2 reserves the headset for you**, and step 7 releases it. Do not write a reservation file first: `connect` would refuse. If `connect` says the headset is in use by another session, that session is not yours: stop and ask.
- **Step 3, start your game** as you always do (its own program, or `Start-Process "steam://rungameid/<id>"` for a Steam game), and give it time to load. SteamVR is already running.
- **Step 5 shows whether your game is there.** `picture_now` was already `yes` before your game started: only the picture shows that your game is in it. Give a full path in your own folder.
- **Step 6, close your game** yourself. The Manager only closes what it opened: Steam Link and SteamVR.
- **The connection stays open when the command ends.** Always run step 7 for a connection you opened, also when your game failed. Leave a connection that someone else opened alone. As a safety net, `connect -Minutes 30` closes it by itself after 30 minutes.
- `connect virtualdesktop` uses Virtual Desktop. `connect -VirtualControllers` also opens a window where this PC's mouse and keyboard play SteamVR's two controllers.

Do not start Steam Link yourself with ADB, and do not call `steamlink.py`: the protections that keep a quick return to Steam Link from restarting the headset only work through these commands and through **PC VR Direct** in the Manager's window.

## "Connected" is not "picture now"

`connected` means the Manager accepted the connection. It stays `true` on purpose when Steam Link leaves the front, so the game is still there when a person comes back. **`picture_now` is the reading to act on.** It is read from the headset at the moment you ask, and `why` says the reason in words.

| `picture_now` | `why` | What to do |
|---|---|---|
| `yes` | | Save a picture and look at it: it must show your game, not only SteamVR. |
| `unknown` | has not shown its picture yet | It may still be starting. Read again in a few seconds, up to a minute. |
| `no` | the headset is asleep, after you connected | Do not measure. Read again; if it stays asleep, disconnect, connect again once, and say so. |
| `no` | Steam Link is in the background, or the headset's Home, a menu or a question is in front | Save a picture and look. A person may have pressed Home: leave it, do not force Steam Link back. |
| `no` | Lost Tracking | Read again in a few seconds. Do not connect again blindly. See [known limits](limites.md). |
| `no` | Steam Link is not open | It was closed in the headset, or the connection ended. Read `connection` and `phase`. |
| `unknown` | the headset did not answer | You know nothing about it now. Say so, and say which reading is missing. |

`picture_now` says that Steam Link's picture is in front in the headset. It does not say that the displays are lit (they can be off on purpose), nor that your game is the one in it.

## Everything else

- **See or control the headset, change settings, open apps:** `pfdm.ps1 help` lists the commands. The Manager's window does more; it is for people.
- **Going further than these commands** (ADB, other tools of this repository): agree it first with the person who owns the headset. Never change a setting you will not put back, never delete ADB keys or the headset's permission for this PC, and never restart the headset in the middle of someone's session.

## Stop and ask a person when

- someone may be wearing the headset;
- the same step failed twice;
- the readings contradict each other or are old;
- a command asks for `pfdm.ps1 recover take-back`: it puts back what another session left, so first be sure that session is not running;
- the next step would change the headset or the PC for good.

## Finish

Disconnect what you connected, and confirm with `pcvr status` that `connection` is `null`. Report separately what was asked, what happened, what you saw (with the file that shows it) and what you could not check.
