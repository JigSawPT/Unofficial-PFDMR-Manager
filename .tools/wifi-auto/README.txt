Android SDK for building the headset programs

setup_sdk.py downloads the Android SDK parts from Google and checks them against sdk-manifest.json (platform 34 and
build-tools 34). The scripts that build the Manager's headset programs use them from here:
  HeadsetLauncher/StandaloneControl/build.py    PFDM Manager helper (build/host.apk)
  HeadsetLauncher/Hub/build_hub.py              the Manager's app for the headset
They also use the JDK and R8 of .tools/cpu-lease (setup_tools.py), and a signing key of your own: write a password in
signing/store-pass.txt and, in this folder, run
  keytool -genkeypair -alias pfdm-wifi-auto -keyalg RSA -keysize 4096 -validity 10000 -storetype PKCS12
    -keystore signing/pfdm-wifi-auto.p12 -storepass:file signing/store-pass.txt -dname CN=me
An app signed with your key does not install over the one the Manager ships: uninstall that one first.
You do not need any of this to use the Manager.
