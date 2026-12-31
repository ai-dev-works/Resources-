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
    package_sh = source_dir / "build_files" / "android" / "apk" / "package.sh"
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
                if path == package_sh and regex is PATTERNS[0][0]:
                    continue
                updated = regex.sub(lambda m, r=repl: r(m, api_level), updated)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
                modified += 1
                print(f"[PATCHED] {path.relative_to(source_dir)}")

    if package_sh.is_file():
        text = package_sh.read_text(encoding="utf-8")
        old_android_jar = 'ANDROID_JAR="$ANDROID_HOME/platforms/android-28/android.jar"'
        new_android_jar = 'ANDROID_JAR="$ANDROID_HOME/platforms/android-35/android.jar"'
        if old_android_jar in text:
            package_sh.write_text(text.replace(old_android_jar, new_android_jar, 1), encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {package_sh.relative_to(source_dir)} (compile against API 35)")
        elif new_android_jar not in text:
            raise RuntimeError(f"Could not find the Android Java API jar in {package_sh}")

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

    build_apk = source_dir / "build_files" / "android" / "build_apk.sh"
    if build_apk.is_file():
        text = build_apk.read_text(encoding="utf-8")
        old_sdk_reset = (
            "# Drop any leaked Android Studio SDK/NDK paths so env.sh picks the Homebrew ones\n"
            "# (Studio's SDK lacks our build-tools/NDK version).\n"
            "unset ANDROID_HOME ANDROID_NDK_ROOT ANDROID_NDK_HOME\n"
        )
        new_sdk_reset = "# Preserve SDK and NDK paths supplied by the caller; env.sh fills unset values.\n"
        if old_sdk_reset in text:
            build_apk.write_text(text.replace(old_sdk_reset, new_sdk_reset, 1), encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_apk.relative_to(source_dir)} (preserved SDK/NDK)")
        elif new_sdk_reset not in text:
            raise RuntimeError(f"Could not find the expected SDK/NDK reset in {build_apk}")

        # Both Android feature profiles disable Draco, so CMake does not define its bridge target.
        old_bridge_targets = 'ninja -C "$BUILD" blender bf_intern_meshopt_bridge bf_intern_draco_bridge'
        new_bridge_targets = 'ninja -C "$BUILD" blender bf_intern_meshopt_bridge'
        if old_bridge_targets in text:
            build_apk.write_text(text.replace(old_bridge_targets, new_bridge_targets, 1), encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_apk.relative_to(source_dir)} (dropped disabled Draco target)")
        elif new_bridge_targets not in text:
            raise RuntimeError(f"Could not find the expected Blender bridge targets in {build_apk}")

    env_sh = source_dir / "build_files" / "android" / "env.sh"
    if env_sh.is_file():
        text = env_sh.read_text(encoding="utf-8")
        old_sdk_home = 'export ANDROID_HOME="${ANDROID_HOME:-$ANDROID_HOME_DEFAULT}"'
        new_sdk_home = 'export ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$ANDROID_HOME_DEFAULT}}"'
        if old_sdk_home in text:
            text = text.replace(old_sdk_home, new_sdk_home, 1)
            modified += 1
        elif new_sdk_home not in text:
            raise RuntimeError(f"Could not find the expected Android SDK default in {env_sh}")

        old_ndk_root = 'export ANDROID_NDK_ROOT="${ANDROID_NDK_ROOT:-$ANDROID_HOME/ndk/$ANDROID_NDK_VERSION}"'
        new_ndk_root = (
            'export ANDROID_NDK_ROOT="${ANDROID_NDK_ROOT:-${ANDROID_NDK_HOME:-'
            '$ANDROID_HOME/ndk/$ANDROID_NDK_VERSION}}"'
        )
        if old_ndk_root in text:
            text = text.replace(old_ndk_root, new_ndk_root, 1)
            modified += 1
        elif new_ndk_root not in text:
            raise RuntimeError(f"Could not find the expected Android NDK default in {env_sh}")
        env_sh.write_text(text, encoding="utf-8")

    uuid_cc = source_dir / "source" / "blender" / "blenlib" / "intern" / "uuid.cc"
    if uuid_cc.is_file():
        text = uuid_cc.read_text(encoding="utf-8")
        old_seed = (
            "    timespec ts;\n"
            "    timespec_get(&ts, TIME_UTC);\n"
            "    /* XOR the nanosecond and second fields, just in case the clock only has seconds resolution. */\n"
            "    uint64_t seed = ts.tv_nsec;\n"
            "    seed ^= ts.tv_sec;\n"
            "    rng.seed(seed);"
        )
        new_seed = (
            "    const auto now = std::chrono::system_clock::now().time_since_epoch();\n"
            "    const uint64_t seed =\n"
            "        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count();\n"
            "    rng.seed(seed);"
        )
        old_time_include = "#include <ctime>"
        new_time_include = "#include <chrono>"
        changed = False
        if old_seed in text:
            text = text.replace(old_seed, new_seed, 1)
            changed = True
        elif new_seed not in text:
            raise RuntimeError(f"Could not find the expected UUID seed setup in {uuid_cc}")
        if old_time_include in text:
            text = text.replace(old_time_include, new_time_include, 1)
            changed = True
        elif new_time_include not in text:
            raise RuntimeError(f"Could not find the expected UUID time include in {uuid_cc}")
        if changed:
            uuid_cc.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {uuid_cc.relative_to(source_dir)} (portable UUID clock seed)")

    activity_java = (
        source_dir
        / "build_files"
        / "android"
        / "apk"
        / "app"
        / "src"
        / "main"
        / "java"
        / "org"
        / "blender"
        / "blender"
        / "BlenderActivity.java"
    )
    if activity_java.is_file():
        text = activity_java.read_text(encoding="utf-8")
        old_volume_root = (
            "        if (uuid.equalsIgnoreCase(volume.getUuid())) {\n"
            "          return volume.getDirectory();\n"
            "        }"
        )
        new_volume_root = (
            "        if (uuid.equalsIgnoreCase(volume.getUuid())) {\n"
            "          if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {\n"
            "            return volume.getDirectory();\n"
            "          }\n"
            "          return null;\n"
            "        }"
        )
        old_soc_values = (
            '      String vendor = Build.SOC_MANUFACTURER;\n'
            '      if ("QTI".equalsIgnoreCase(vendor)) {\n'
            '        vendor = "Qualcomm";\n'
            "      }\n"
            "      String soc = joinNonEmpty(vendor, Build.SOC_MODEL);\n"
            "      if (!soc.isEmpty()) {\n"
            '        Os.setenv("BLENDER_ANDROID_SOC", soc, true);\n'
            "      }"
        )
        new_soc_values = (
            "      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {\n"
            "        String vendor = Build.SOC_MANUFACTURER;\n"
            '        if ("QTI".equalsIgnoreCase(vendor)) {\n'
            '          vendor = "Qualcomm";\n'
            "        }\n"
            "        String soc = joinNonEmpty(vendor, Build.SOC_MODEL);\n"
            "        if (!soc.isEmpty()) {\n"
            '          Os.setenv("BLENDER_ANDROID_SOC", soc, true);\n'
            "        }\n"
            "      }"
        )
        old_physical_keyboard = (
            "    return device != null && device.isEnabled() && !device.isVirtual() && device.isExternal()\n"
            "        && device.getKeyboardType() == InputDevice.KEYBOARD_TYPE_ALPHABETIC;"
        )
        new_physical_keyboard = (
            "    if (device == null || !device.isEnabled() || device.isVirtual()) {\n"
            "      return false;\n"
            "    }\n"
            "    return (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q || device.isExternal())\n"
            "        && device.getKeyboardType() == InputDevice.KEYBOARD_TYPE_ALPHABETIC;"
        )
        changed = False
        for old, new, label in (
            (old_volume_root, new_volume_root, "storage volume API guard"),
            (old_soc_values, new_soc_values, "SoC API guard"),
            (old_physical_keyboard, new_physical_keyboard, "keyboard API guard"),
        ):
            if old in text:
                text = text.replace(old, new, 1)
                changed = True
            elif new not in text:
                raise RuntimeError(f"Could not find the expected {label} in {activity_java}")
        if changed:
            activity_java.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {activity_java.relative_to(source_dir)} (guarded APIs newer than Android 9)")

    build_py = source_dir / "build_files" / "android" / "build.py"
    if build_py.is_file():
        text = build_py.read_text(encoding="utf-8")
        old_tool_env = (
            "    \"\"\"env.sh settings merged over the caller's environment.\n"
            "\n"
            "    zipalign and apksigner are wrapper scripts that need JAVA_HOME and the SDK\n"
            "    on PATH, so they cannot inherit a bare environment.\n"
            "    \"\"\"\n"
            "    merged = dict(os.environ)\n"
            "    merged.update(env_from_env_sh())\n"
            "    return merged"
        )
        new_tool_env = (
            '    """Use env.sh defaults while preserving caller-provided toolchain paths."""\n'
            "    merged = env_from_env_sh()\n"
            "    merged.update(os.environ)\n"
            "    return merged"
        )
        if old_tool_env in text:
            text = text.replace(old_tool_env, new_tool_env, 1)
            build_py.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_py.relative_to(source_dir)} (prioritized caller toolchain)")
        elif new_tool_env not in text:
            raise RuntimeError(f"Could not find the expected tool environment setup in {build_py}")

        old_env_setup = 'f"unset ANDROID_HOME; source \'{SCRIPT_DIR / \'env.sh\'}\' >/dev/null && env"'
        new_env_setup = 'f"source \'{SCRIPT_DIR / \'env.sh\'}\' >/dev/null && env"'
        if old_env_setup in text:
            text = text.replace(old_env_setup, new_env_setup, 1)
            build_py.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_py.relative_to(source_dir)} (preserved SDK)")
        elif new_env_setup not in text:
            raise RuntimeError(f"Could not find the expected SDK environment setup in {build_py}")

        old_shell = (
            'def sh(script: str) -> None:\n'
            '    """Run a snippet through the login shell so env.sh resolves the SDK."""\n'
            '    run(["bash", "-lc", script])'
        )
        previous_shell = (
            'def sh(script: str) -> None:\n'
            '    """Run a snippet with the configured Android toolchain environment."""\n'
            '    run(["bash", "-c", script], env=tool_env())'
        )
        new_shell = (
            'def sh(script: str) -> None:\n'
            '    """Run a snippet with the configured Android toolchain environment."""\n'
            '    environment = tool_env()\n'
            '    android_home = (\n'
            '        os.environ.get("ANDROID_HOME")\n'
            '        or os.environ.get("ANDROID_SDK_ROOT")\n'
            '        or environment.get("ANDROID_HOME")\n'
            '    )\n'
            '    ndk_root = (\n'
            '        os.environ.get("ANDROID_NDK_ROOT")\n'
            '        or os.environ.get("ANDROID_NDK_HOME")\n'
            '        or environment.get("ANDROID_NDK_ROOT")\n'
            '        or environment.get("ANDROID_NDK_HOME")\n'
            '    )\n'
            '    if not android_home or not ndk_root:\n'
            '        raise RuntimeError("Android SDK/NDK paths are missing from the build environment")\n'
            '    environment["ANDROID_HOME"] = android_home\n'
            '    environment["ANDROID_SDK_ROOT"] = android_home\n'
            '    environment["ANDROID_NDK_ROOT"] = ndk_root\n'
            '    environment["ANDROID_NDK_HOME"] = ndk_root\n'
            '    print(f"[build.py] Android SDK: {android_home}; NDK: {ndk_root}", flush=True)\n'
            '    exports = (\n'
            '        f"export ANDROID_HOME={shlex.quote(android_home)}; "\n'
            '        f"export ANDROID_SDK_ROOT={shlex.quote(android_home)}; "\n'
            '        f"export ANDROID_NDK_ROOT={shlex.quote(ndk_root)}; "\n'
            '        f"export ANDROID_NDK_HOME={shlex.quote(ndk_root)}"\n'
            '    )\n'
            '    run(["bash", "-c", f"{exports}\\n{script}"], env=environment)'
        )
        if "import shlex\n" not in text:
            if "import shutil\n" not in text:
                raise RuntimeError(f"Could not find the standard-library imports in {build_py}")
            text = text.replace("import shutil\n", "import shlex\nimport shutil\n", 1)
        if old_shell in text:
            text = text.replace(old_shell, new_shell, 1)
            build_py.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_py.relative_to(source_dir)} (exported SDK/NDK to build shell)")
        elif previous_shell in text:
            text = text.replace(previous_shell, new_shell, 1)
            build_py.write_text(text, encoding="utf-8")
            modified += 1
            print(f"[PATCHED] {build_py.relative_to(source_dir)} (exported SDK/NDK to build shell)")
        elif new_shell not in text:
            raise RuntimeError(f"Could not find the expected build shell wrapper in {build_py}")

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
