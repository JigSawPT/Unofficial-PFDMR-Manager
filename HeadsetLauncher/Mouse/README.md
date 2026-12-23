# Mouse

The session keeper and the message format of the mouse in the headset's Home.

| File | Purpose |
|---|---|
| `owner.py` | One process for each session. It keeps the headset awake, sets tracking, watches the battery and puts the settings back when the session ends. If the Manager or the PC stops, the headset puts tracking, hand tracking and its sensors back by itself |
| `parent_watch.py` | Ends `owner.py` when the program that started it is gone |
| `tcp-input.py` | The messages that carry pointer, clicks and wheel to the Home |
| `runtime.json` | The identifier of the pointer library that runs in the Home |

`../StandaloneControl/unified_mouse.py --live` starts a session; the **Cursor mode** and **Motion controllers mode** buttons of the
main window run it. The folder does not work on its own: it uses the helpers in `.tools/`.
