# Temporary keyboard for Type text

`immersive_keyboard.send_text(..., hardware=True)` uses this through `uhid_keyboard.KeyboardBatch`. One batch creates a virtual
keyboard and its layout (`pt.pfdm.kcmprobe`), sends the planned keys and removes both. Closing the session stops a batch in
progress before anything else is cleaned up.

The layout keeps ASCII and adds the Portuguese accents (a with acute, grave, circumflex and tilde; e with acute and circumflex;
i, o and u with acute; o with circumflex and tilde; c-cedilla; their capitals; u-diaeresis and the two ordinal signs) on Alt and
Shift+Alt. It does not cover every character: a text is sent only when all of it can be typed. Some apps, such as Wolvic, close
their own keyboard when a physical one appears; for those the Manager uses Android's text input instead.

Do not edit `res/raw/pfdm_unicode.kcm` by hand: Android rejects raw accented characters there. Change `make_layout.py`, run it, then
rebuild with `python -B HeadsetLauncher/StandaloneControl/build_keyboard.py`. The result goes to
`HeadsetLauncher/StandaloneControl/build/keyboard-input/`.
