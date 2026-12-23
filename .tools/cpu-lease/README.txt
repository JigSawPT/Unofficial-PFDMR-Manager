Build tools for the programs that run in the headset

setup_tools.py downloads Eclipse Temurin JDK 17 and Google R8 from their publishers and checks them against the SHA-256 in
toolchain.json. Nothing is installed in Windows: both stay in this folder.
The Manager uses the JDK for the few apps controlled through Android's debugger; the build scripts in
HeadsetLauncher/StandaloneControl and HeadsetLauncher/Hub use both.
