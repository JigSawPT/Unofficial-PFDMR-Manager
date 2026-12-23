"""Download only official Android SDK packages, verify repository SHA-1, then extract."""
import concurrent.futures
import hashlib
import json
import pathlib
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]


def rel(path):
    """Paths relative to the project root keep the descriptor portable."""
    return pathlib.Path(path).resolve().relative_to(PROJECT).as_posix()
BASE = "https://dl.google.com/android/repository/"
REPOSITORY = BASE + "repository2-1.xml"


def main():
    cache = ROOT / "sdk-downloads"
    sdk = ROOT / "sdk"
    cache.mkdir(parents=True, exist_ok=True)
    sdk.mkdir(parents=True, exist_ok=True)
    metadata = urllib.request.urlopen(REPOSITORY, timeout=60).read()
    (cache / "repository2-1.xml").write_bytes(metadata)
    packages = list(ET.fromstring(metadata))
    selected = []
    for package_path, display_name in (("platforms;android-34", "Android SDK Platform 34"),
                                       ("build-tools;34.0.0", "Android SDK Build-Tools 34")):
        matches = [p for p in packages if p.tag.endswith("remotePackage")
                   and p.get("path") == package_path and p.get("obsolete") != "true"
                   and p.findtext("display-name") == display_name]
        if len(matches) != 1:
            raise RuntimeError("Unexpected SDK selection: " + package_path)
        p = matches[0]
        archives = [a for a in p.findall("archives/archive")
                    if a.findtext("host-os") in (None, "windows")]
        if len(archives) != 1:
            raise RuntimeError("Unexpected SDK archive count")
        a = archives[0].find("complete")
        selected.append({"package": package_path, "url": BASE + a.findtext("url"),
                         "published_checksum_algorithm": "sha1", "published_checksum": a.findtext("checksum"),
                         "published_size": int(a.findtext("size"))})

    def get_package(record):
        archive = cache / record["url"].rsplit("/", 1)[-1]
        if not archive.exists():
            with urllib.request.urlopen(record["url"], timeout=90) as response, archive.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
        data = archive.read_bytes()
        if len(data) != record["published_size"] or hashlib.sha1(data).hexdigest() != record["published_checksum"]:
            raise RuntimeError("Official SDK checksum mismatch: " + str(archive))
        record["sha256"] = hashlib.sha256(data).hexdigest()
        record["archive"] = rel(archive)
        destination = sdk / record["package"].split(";")[0]
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                target = (destination / member.filename).resolve()
                if destination.resolve() not in target.parents and target != destination.resolve():
                    raise RuntimeError("Unsafe SDK ZIP path")
            z.extractall(destination)
        return record

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(get_package, selected))
    platforms = list((sdk / "platforms").rglob("android.jar"))
    aapt2s = list((sdk / "build-tools").rglob("aapt2.exe"))
    if len(platforms) != 1 or len(aapt2s) != 1:
        raise RuntimeError("Unexpected SDK paths")
    manifest = {"repository": REPOSITORY, "repository_sha256": hashlib.sha256(metadata).hexdigest(),
                "packages": records, "android_jar": rel(platforms[0]), "build_tools": rel(aapt2s[0].parent)}
    (ROOT / "sdk-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
