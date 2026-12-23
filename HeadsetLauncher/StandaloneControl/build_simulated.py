"""Build the service-connection and payload-only input helpers separately."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from build import run, HERE


def build(ndk):
    compiler = Path(ndk) / 'toolchains/llvm/prebuilt/windows-x86_64/bin/aarch64-linux-android34-clang++.cmd'
    output = HERE / 'build'
    output.mkdir(exist_ok=True)
    paths = [Path(__file__), HERE / 'native/controller_state.h', HERE / 'native/controller_charge.h']
    for stem in ('simulated_connection', 'simulated_payload'):
        source = HERE / 'native' / (stem + '.cpp')
        binary = output / stem.replace('_', '-')
        run([compiler, '-O2', '-Wall', '-Wextra', '-std=c++17', '-static-libstdc++',
             source, '-o', binary, '-ldl', '-lm'])
        paths.extend((source, binary))
    receipt = {'firmware': 'D3_4.7.0.190', 'abi': 'arm64-v8a',
               'sha256': {p.relative_to(HERE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in paths}}
    (output / 'simulated-receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ndk', type=Path, default=os.environ.get('ANDROID_NDK_HOME'))
    args = parser.parse_args()
    if not args.ndk:
        parser.error('Pass --ndk pointing to Android NDK r27c.')
    build(args.ndk)
    print('Built simulated connection and payload helpers; the normal publisher is unchanged.')
