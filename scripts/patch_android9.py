#!/usr/bin/env python3
"""
Patches a Blender Android build tree down from Android 12 (API 31+) to Android 9 (API 28)
and logs exact compatibility checkpoints for CMake, Gradle, and Vulkan/Turnip settings.
"""
import argparse
import re
from pathlib import Path

PATTERNS = [
    # CMake Android platform flags
    (re.compile(r"android-(3[0-9]|29)"), lambda m, api: f"android-{api}"),
    (re.compile(r'(ANDROID_PLATFORM\s*["\']?)(\d+)(["\']?)'), lambda m, api: f"{m.group(1)}{api}{m.group(3)}"),
    # Gradle Kotlin DSL / Groovy minSdk
    (re.compile(r"(minSdk\s*=\s*)(\d+)"), lambda m, api: f"{m.group(1)}{api}"),
    (re.compile(r"(minSdkVersion\s+)(\d+)"), lambda m, api: f"{m.group(1)}{api}"),
    # Python orchestration scripts (build_files/android/build.py, env.sh)
    (re.compile(r'(ANDROID_API\s*[=:]\s*["\']?)(3[0-9]|29)(["\']?)'), lambda m, api: f"{m.group(1)}{api}{m.group(3)}"),
    # AndroidManifest uses-sdk
    (re.compile(r'(android:minSdkVersion=")(\d+)(")'), lambda m, api: f"{m.group(1)}{api}{m.group(3)}"),
]

TARGET_SUFFIXES = {".gradle", ".kts", ".cmake", ".txt", ".sh", ".py", ".xml"}


def patch_tree(source_dir: Path, api_level: int, driver_variant: str) -> None:
    android_dirs = [
        source_dir / "build_files" / "android",
        source_dir / "source" / "creator",
        source_dir / "intern" / "ghost",
    ]
    scanned = 0
    modified = 0
    for root in android_dirs:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in TARGET_SUFFIXES:
                continue
            if path.stat().st_size > 1_000_000:
                continue
            scanned += 1
            text = path.read_text(encoding="utf-8", errors="ignore")
            updated = text
            for regex, repl in PATTERNS:
                updated = regex.sub(lambda m, r=repl: r(m, api_level), updated)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
                modified += 1
                print(f"[PATCHED] {path.relative_to(source_dir)}")

    minizip_build = source_dir / "build_files" / "android" / "deps" / "build.sh"
    if minizip_build.is_file():
        text = minizip_build.read_text(encoding="utf-8")
        minizip_args = (
            "    -DMZ_OPENSSL=OFF -DMZ_SIGNING=OFF -DMZ_LZMA=OFF -DMZ_ZSTD=OFF \\\n"
        )
        if "-DMZ_PPMD=OFF" not in text:
            if text.count(minizip_args) != 1:
                raise RuntimeError(
                    f"Could not find the expected minizip-ng options in {minizip_build}"
                )
            minizip_build.write_text(
                text.replace(
                    minizip_args,
                    "    -DMZ_OPENSSL=OFF -DMZ_SIGNING=OFF -DMZ_PPMD=OFF "
                    "-DMZ_LZMA=OFF -DMZ_ZSTD=OFF \\\n",
                    1,
                ),
                encoding="utf-8",
            )
            modified += 1
            print(f"[PATCHED] {minizip_build.relative_to(source_dir)} (disabled PPMd)")

    print(f"[INFO] Scanned {scanned} files, updated {modified} files for API {api_level}.")
    if driver_variant == "turnip":
        print("[INFO] Turnip mode selected: recommended for Snapdragon/Adreno devices on Android 9.")
        print("[WARN] Non-Adreno Android 9 GPUs (Mali/PowerVR) lack Turnip and may fail Vulkan 1.1+ init.")
    else:
        print("[WARN] Native Vulkan mode on Android 9 requires vendor Vulkan 1.1+ driver support.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--api-level", default=28, type=int)
    parser.add_argument("--driver-variant", default="turnip", choices=["turnip", "native"])
    args = parser.parse_args()
    patch_tree(args.source_dir, args.api_level, args.driver_variant)


if __name__ == "__main__":
    main()
