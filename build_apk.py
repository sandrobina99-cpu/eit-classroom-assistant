#!/usr/bin/env python3
"""
Native Android APK Compiler Pipeline (aapt2 -> javac -> d8 -> zipalign -> apksigner)
Produces a verified, installable v1+v2+v3 signed APK at:
/Users/Admin/.gemini/antigravity/scratch/eit-classroom-assistant/dist/EIT-Classroom-Assistant.apk
"""

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path("/Users/Admin/.gemini/antigravity/scratch/eit-classroom-assistant")
JAVA_HOME = (ROOT / ".toolchain" / "jdk" / "Home").resolve()
SDK_DIR = ROOT / ".toolchain" / "android-sdk"
ANDROID_JAR = SDK_DIR / "platforms" / "android-34" / "android.jar"
BT_DIR = SDK_DIR / "build-tools" / "34.0.0"

APP_SRC = ROOT / "android-app" / "src" / "main"
BUILD_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"
FINAL_APK = DIST_DIR / "EIT-Classroom-Assistant.apk"
KEYSTORE = ROOT / ".toolchain" / "eit-release.jks"


def run(cmd: list[str], env: dict[str, str] | None = None) -> None:
    print(">>", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, env=env)


def main() -> None:
    shutil.rmtree(BUILD_DIR, ignore_errors=True)
    (BUILD_DIR / "compiled_res").mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "gen").mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "classes").mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "dex").mkdir(parents=True, exist_ok=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["JAVA_HOME"] = str(JAVA_HOME)
    env["PATH"] = f"{JAVA_HOME / 'bin'}:{BT_DIR}:{env.get('PATH', '')}"

    aapt2 = str(BT_DIR / "aapt2")
    d8_jar = str(BT_DIR / "lib" / "d8.jar")
    zipalign = str(BT_DIR / "zipalign")
    apksigner_jar = str(BT_DIR / "lib" / "apksigner.jar")
    java = str(JAVA_HOME / "bin" / "java")
    javac = str(JAVA_HOME / "bin" / "javac")
    keytool = str(JAVA_HOME / "bin" / "keytool")

    # 1. Compile resources with aapt2
    compiled_zip = BUILD_DIR / "compiled_res.zip"
    run([aapt2, "compile", "--dir", str(APP_SRC / "res"), "-o", str(compiled_zip)], env=env)

    # 2. Stage assets (injecting gitignored .local-endpoints.json into staged assets/www/endpoints.json)
    staged_assets = BUILD_DIR / "assets_staged"
    shutil.copytree(APP_SRC / "assets", staged_assets)
    local_ep = ROOT / ".local-endpoints.json"
    if local_ep.exists():
        shutil.copy2(local_ep, staged_assets / "www" / "endpoints.json")

    # Link resources + AndroidManifest.xml + staged assets into base unsigned APK & generate R.java
    unaligned_apk = BUILD_DIR / "unaligned.apk"
    run(
        [
            aapt2,
            "link",
            "-I",
            str(ANDROID_JAR),
            "--manifest",
            str(APP_SRC / "AndroidManifest.xml"),
            "-A",
            str(staged_assets),
            "--java",
            str(BUILD_DIR / "gen"),
            "-o",
            str(unaligned_apk),
            str(compiled_zip),
        ],
        env=env,
    )

    # 3. Compile Java sources (R.java + MainActivity.java) targeting Java 11 bytecode for d8
    java_sources = [str(p) for p in (BUILD_DIR / "gen").rglob("*.java")] + [
        str(p) for p in (APP_SRC / "java").rglob("*.java")
    ]
    run(
        [
            javac,
            "--release",
            "11",
            "-encoding",
            "UTF-8",
            "-cp",
            str(ANDROID_JAR),
            "-d",
            str(BUILD_DIR / "classes"),
            *java_sources,
        ],
        env=env,
    )

    # 4. Dex all .class files (including inner classes like MainActivity$AndroidBridge.class) into classes.dex
    class_files = [str(p) for p in (BUILD_DIR / "classes").rglob("*.class")]
    run(
        [
            java,
            "-cp",
            d8_jar,
            "com.android.tools.r8.D8",
            "--lib",
            str(ANDROID_JAR),
            "--min-api",
            "26",
            "--output",
            str(BUILD_DIR / "dex"),
            *class_files,
        ],
        env=env,
    )

    # 5. Add classes.dex into unaligned.apk
    with zipfile.ZipFile(unaligned_apk, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(BUILD_DIR / "dex" / "classes.dex", arcname="classes.dex")

    # 6. Align APK on 4-byte boundaries
    aligned_apk = BUILD_DIR / "aligned.apk"
    run([zipalign, "-f", "-p", "4", str(unaligned_apk), str(aligned_apk)], env=env)

    # 7. Generate signing keystore if not present, then sign APK (v1 + v2 + v3 schemes)
    if not KEYSTORE.exists():
        run(
            [
                keytool,
                "-genkeypair",
                "-v",
                "-keystore",
                str(KEYSTORE),
                "-storepass",
                "eitclass2026",
                "-keypass",
                "eitclass2026",
                "-alias",
                "eitkey",
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-validity",
                "10000",
                "-dname",
                "CN=EIT Classroom Assistant, OU=InformationTheory, O=Antigravity, L=Shanghai, S=SH, C=CN",
            ],
            env=env,
        )

    run(
        [
            java,
            "-jar",
            apksigner_jar,
            "sign",
            "--ks",
            str(KEYSTORE),
            "--ks-key-alias",
            "eitkey",
            "--ks-pass",
            "pass:eitclass2026",
            "--key-pass",
            "pass:eitclass2026",
            "--out",
            str(FINAL_APK),
            str(aligned_apk),
        ],
        env=env,
    )

    # 8. Verify APK signature & integrity
    run([java, "-jar", apksigner_jar, "verify", "--verbose", str(FINAL_APK)], env=env)
    size_kb = FINAL_APK.stat().st_size / 1024
    print(f"\n✅ APK_BUILD_SUCCESS: {FINAL_APK} ({size_kb:.1f} KB)", flush=True)


if __name__ == "__main__":
    main()
