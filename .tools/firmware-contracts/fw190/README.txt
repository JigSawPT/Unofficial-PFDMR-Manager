Play For Dream MR firmware D3_4.7.0.190: what the Manager checks before it acts

contract.json              service numbers used to read and set the proximity sensor state
consumer190-contract.json  the setting behind the 4K display mode
frequency-contract.json    the setting behind the 72, 80 and 90 Hz refresh rates
native-parser.py           reads the VR runtime's own state report

The scripts that use these files (.tools/HeadsetPower.ps1, .tools/HeadsetFrequency.ps1, .tools/headset-runtime.py and
Open-HeadsetMirror.ps1) also check that the files have not changed. On a firmware they do not know, they stop before
changing anything. Nothing here identifies a headset or holds a setting of yours.
