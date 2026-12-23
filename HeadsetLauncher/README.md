# HeadsetLauncher

The Windows program `PFDMHeadset.exe` (C#, .NET 8, Windows Forms) and the parts it starts.

How to use it: [user guide](../docs/user-guide.md). What does not work: [known limits](../docs/limites.md).

| Folder or file | Purpose |
|---|---|
| `PFDMHeadset.cs` and the other `.cs` files here | The main window, the settings windows and their rules |
| `FirstUse/` | Texts of the setup guide |
| `Pcvr/` | The **PC VR Direct** window: Steam Link or Virtual Desktop, SteamVR, and the picture of the game on the PC |
| `PcvrControllers/` | The SteamVR driver of the virtual controllers and the process that feeds it: [README](PcvrControllers/README.md) |
| `StandaloneControl/` | Python part: the control window, the session in the headset, and one module for each function and fix: [README](StandaloneControl/README.md) |
| `Mouse/` | The process that keeps the headset awake during a session and puts it back at the end: [README](Mouse/README.md) |
| `AndroidControl/` | Optional control window inside Windows Sandbox |
| `Hub/` | The optional app that runs inside the headset |
| `state/` | Session logs and signals. Local, never in the repository |

**Build:** `powershell -NoProfile -ExecutionPolicy Bypass -File HeadsetLauncher/Build.ps1`. It needs the .NET 8 SDK, writes
`PFDMHeadset.exe` and `PFDMHeadset.dll` here and runs `PFDMHeadset.exe --self-check`.
