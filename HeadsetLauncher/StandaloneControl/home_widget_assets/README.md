# Template of the temporary Home widget

This is the Manager's own widget, not an app to install. When a session needs the mouse in the Home, `home_widget.py` gives it a
new version, adds `build/Pdfm.Pointer.Ead06388.dll` and installs it. It is removed when the session stops. `manifest.json` lists
the files of the template and holds its SHA-256; `../build/receipt.json` holds those of the DLL and its sources.
