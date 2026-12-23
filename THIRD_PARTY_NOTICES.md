# Third-party notices

The Manager's own source code is under the MIT licence: see [LICENSE](LICENSE).
This file lists what the project uses from other people, where each piece comes from and under which licence.
The licence texts that no package carries by itself are in the [licenses](licenses/) folder.

## Included in this repository

| Component | Where | Licence | Source |
|---|---|---|---|
| OpenVR SDK headers | `HeadsetLauncher/PcvrControllers/source/third_party/openvr/`, `.tools/pcvr-stereo-probe/candidate-session/third_party/openvr/` | BSD 3-Clause, text in the `LICENSE` and `LICENSE.openvr.txt` files beside them | https://github.com/ValveSoftware/openvr |
| HIDMaestro (the base of the virtual gamepad driver) | `HeadsetLauncher/PcvrControllers/` | MIT, text in `LICENSE.upstream.txt` beside it | HIDMaestro Contributors |
| Play For Dream USB (ADB) driver for Windows: `yvr_winusb.inf` and its signed catalogue | `.tools/pfdm-driver/` | Play For Dream Inc.; included so the installation needs nothing else. Only the files a 64-bit Windows needs are kept | Play For Dream |
| WinUSB and WDF co-installers (`winusbcoinstaller2.dll`, `WdfCoInstaller01009.dll`) | `.tools/pfdm-driver/extracted/PFDM adb driver/amd64/` | Microsoft; redistributable parts of the Windows Driver Kit, shipped inside the manufacturer's driver package | Microsoft |
| stb_image_write | `HeadsetLauncher/StandaloneControl/third_party/stb_image_write.h` | Public domain or MIT, as stated at the end of the file | https://github.com/nothings/stb |

## Downloaded on first use, or included in the offline package

The program package and the repository do not include these: the app downloads them from their publishers into its own
folder and checks each archive against a pinned SHA-256 (`.tools/install-tools.json`, `.tools/portable-runtime.json`).
The offline package (`PFDM-Manager-offline.zip`) already contains the same unmodified files, with each component's own
licence files in its folder, except three: **PyAV, FFmpeg (gyan.dev build) and Android SDK Build-Tools (`apk-tools`) are not in it**.
PyAV and FFmpeg are GPL programs whose publishers distribute them, and Android SDK Build-Tools are downloaded directly from Google under
the Android SDK terms on first setup or first APK install. The Manager downloads them from their publishers' own sites (the same pinned
address and SHA-256 as in the program package), which needs an internet connection once. Every component keeps its own licence.

| Component | Version | Publisher and licence | Licence text |
|---|---|---|---|
| adb (`adb.exe`, `AdbWinApi.dll`, `AdbWinUsbApi.dll`), taken from the scrcpy archive | 37.0.1 (Android Debug Bridge 1.0.41) | Google; Apache 2.0. These are the same files as in Google's Android SDK Platform-Tools 37.0.1; the Platform-Tools package itself is not shipped | `scrcpy-win64-v5.0.1/LICENSE.txt` |
| scrcpy | 5.0.1 | Genymobile; Apache 2.0 | `scrcpy-win64-v5.0.1/LICENSE.txt` |
| FFmpeg libraries inside scrcpy (`avcodec-63.dll`, `avformat-63.dll`, `avutil-61.dll`, `swresample-7.dll`) | 9.0.2 | FFmpeg project; LGPL 2.1 or later. They are separate DLLs: you can replace them with your own build of the same FFmpeg version | [licenses/LGPL-2.1.txt](licenses/LGPL-2.1.txt) |
| libusb (`libusb-1.0.dll`, inside scrcpy) | 1.0.30 | libusb contributors; LGPL 2.1 or later. A separate DLL, replaceable | [licenses/LGPL-2.1.txt](licenses/LGPL-2.1.txt) |
| SDL (`SDL3.dll`, inside scrcpy) | 3.4.18 | Sam Lantinga and SDL contributors; zlib licence | [licenses/zlib-SDL3.txt](licenses/zlib-SDL3.txt) |
| Android SDK Build-Tools (`aapt2.exe`, `apksigner.jar`, `libwinpthread-1.dll`, `NOTICE.txt`; used to check the helper app, APKs and Steam Link). **Downloaded on first use; not in either package** | 34.0.0 | Google; prebuilt archive downloaded from Google under the Android SDK licence (https://developer.android.com/studio/terms); upstream AOSP tools under Apache 2.0 and MinGW-w64 `libwinpthread` under MIT/BSD (see `NOTICE.txt`) | `.tools/wifi-auto/sdk/build-tools/android-14/NOTICE.txt`, once downloaded |
| FFmpeg, "essentials" build by gyan.dev (`ffmpeg.exe`, `ffplay.exe`, `ffprobe.exe`). **Downloaded on first use; not in either package** | 9.0.2 | FFmpeg project and gyan.dev; this build is GPL v3 (`--enable-gpl --enable-version3`, with x264, x265, Xvid and other libraries) | `.tools/ffmpeg/LICENSE`, once downloaded |
| Python (python.org's ZIP package for 64-bit Windows) | 3.12.10 | Python Software Foundation; PSF licence | `.tools/python/LICENSE.txt` |
| Tcl/Tk 8.6 (inside Python) | 8.6 | Tcl/Tk licence (BSD-style) | `.tools/python/LICENSE.txt` |
| Microsoft Visual C++ runtime (`vcruntime140*.dll`, `msvcp140.dll`; inside Python and NumPy) | 14.x | Microsoft; redistributable under the Visual Studio redistribution terms | Microsoft's terms for the Visual C++ Redistributable |
| pip (inside Python) | 25.0.1 | pip contributors; MIT | `pip-25.0.1.dist-info/` inside `.tools/python/Lib/site-packages/` |
| Pillow | 12.3.0 | MIT-CMU (HPND) | `pillow-12.3.0.dist-info/licenses/LICENSE` |
| PyAV (`av`). **Downloaded on first use; not in either package** | 18.0.0 | BSD 3-Clause | `av-18.0.0.dist-info/licenses/LICENSE.txt`, once downloaded |
| FFmpeg libraries inside PyAV (`av.libs`: `avcodec-62`, `avformat-62`, `avutil-60`, `avfilter-11`, `avdevice-62`, `swscale-9`, `swresample-6`). Downloaded with PyAV | 8.1.2 | FFmpeg project; this build is GPL v3 because it includes x264 and x265 | the licence files that come with the PyAV download |
| x264 (`libx264`, inside PyAV). Downloaded with PyAV | core 165 | VideoLAN; GPL v2 or later | the licence files that come with the PyAV download |
| x265 (`libx265`, inside PyAV). Downloaded with PyAV | as built for PyAV 18.0.0 | MulticoreWare; GPL v2 or later | the licence files that come with the PyAV download |
| LAME (`libmp3lame`), opencore-amr, SVT-AV1, libvpx, dav1d, Opus, libwebp, libvpl and the GCC runtime (`libgcc_s_seh`, `libstdc++`), `libwinpthread`, `libiconv`, zlib, all inside PyAV. Downloaded with PyAV | as built for PyAV 18.0.0 | LGPL, BSD, Apache 2.0 and similar licences of each library | the licence files that come with the PyAV download |
| NumPy | 2.4.6 | BSD 3-Clause, with parts under 0BSD, MIT, zlib and CC0 | `numpy-2.4.6.dist-info/licenses/` |
| OpenBLAS (`libscipy_openblas64_`, inside NumPy) | as built for NumPy 2.4.6 | OpenBLAS contributors; BSD 3-Clause | `numpy-2.4.6.dist-info/licenses/LICENSE.txt` |
| Eclipse Temurin JDK. In the offline package; downloaded by the program package | 17.0.20.1+1 | Eclipse Adoptium; GPL v2 with Classpath Exception. Written offer of its source below | `.tools/cpu-lease/toolchain/jdk-17.0.20.1+1/legal/`, [licenses/GPL-2.0-with-Classpath-Exception.txt](licenses/GPL-2.0-with-Classpath-Exception.txt) |
| .NET 8 Desktop Runtime installer (`windowsdesktop-runtime-8.0.34-win-x64.exe`; in the offline package only, downloaded from Microsoft by the program package) | 8.0.34 | Microsoft; MIT, [.NET Library License](https://dotnet.microsoft.com/dotnet_library_license.htm) (distributable code) and Windows SDK licence | Microsoft's licence pages (`dotnet_library_license.htm` and `license-information-windows.md`) |

The offline package carries Microsoft's official .NET 8 Desktop Runtime installer, unmodified and checked against a pinned
SHA-256, as distributable code under section 3 of the .NET Library License: it is there only so this application can install
the runtime it needs, not as a stand-alone offering of .NET. Microsoft's official Windows distribution combines MIT-licensed
.NET components with Windows-specific binaries covered by the .NET Library License (for example `coreclr.dll` and
`vcruntime140_cor3.dll`) and the Windows SDK License (for example `D3DCompiler_47_cor3.dll`; full breakdown at
https://github.com/dotnet/core/blob/main/license-information-windows.md); they are not extracted or relicensed here, and the
Manager shows Microsoft's licence link before installing the runtime.
The program package does not contain it: the app downloads the same file from `builds.dotnet.microsoft.com` after asking you.

## Offer of source code (GPL and LGPL parts)

Three parts of what the Manager uses are free software under the GPL or the LGPL, and you may have their source code.

**Eclipse Temurin JDK 17.0.20.1+1 (GPL v2 with Classpath Exception).** The offline package contains it unmodified, as
Adoptium built it. The program package downloads the same file from Adoptium.

- Written offer (GPL v2, section 3(b)). We, the people who publish these packages, will give any third party, on request, a
  complete machine-readable copy of the source code of this exact JDK build, on a medium customarily used for software
  interchange, for a charge of no more than the cost of physically doing so. The offer is valid for at least three years from
  the date of each release of the offline package that contains this JDK. To ask, open an issue in this project's repository
  and say which release you have; we will answer there.
- Adoptium publishes the same source. It is the tag `jdk-17.0.20.1+1` of https://github.com/adoptium/jdk17u (its commit
  `79597447bd94` is the `SOURCE` line in the `release` file inside the JDK folder), built with the scripts of
  https://github.com/adoptium/temurin-build at commit `e6ba7dec3d07` (the `BUILD_SOURCE` line of the same file). Archive:
  https://github.com/adoptium/jdk17u/archive/refs/tags/jdk-17.0.20.1%2B1.tar.gz

**FFmpeg and PyAV (GPL v3 builds, with x264 and x265).** Neither is in the offline package or the program package. The
Manager downloads them from their publishers (gyan.dev for FFmpeg, or the same file from gyan.dev's GitHub releases when its
site does not answer; the Python Package Index for PyAV) when it is prepared, so
the publishers distribute them, with their own licence files and source. Look there for the source of the exact versions in
the table above: FFmpeg 9.0.2 at https://www.gyan.dev/ffmpeg/builds/ and https://ffmpeg.org/releases/, PyAV 18.0.0 at
https://pypi.org/project/av/18.0.0/ and https://github.com/PyAV-Org/PyAV.

**The libraries inside scrcpy (FFmpeg and libusb, LGPL 2.1 or later).** They are separate DLLs in the scrcpy folder, not
changed by us, so you can replace them with your own build of the same version. Their source is published by the FFmpeg and
libusb projects (https://ffmpeg.org/releases/, https://github.com/libusb/libusb). The written offer above covers them too:
on request, for at least three years from each release of the offline package, we give the complete source of the exact
versions in the table, for no more than the cost of doing so. Ask in an issue of this project's repository.

## Not included

- The Steam Link APK is read from the SteamVR installation on your PC. It belongs to Valve and is not redistributed here.
- The apps and games named in the documents belong to their publishers. Nothing of theirs is redistributed.
- The Android SDK Platform-Tools package (fastboot, mke2fs and the rest) is not shipped; only the adb files from the scrcpy archive are.

Play For Dream, SteamVR, Steam Link, Virtual Desktop and the other names are trademarks of their owners.
This project is not affiliated with any of them.
