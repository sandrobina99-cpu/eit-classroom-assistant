#!/usr/bin/env python3
"""
Fast resumable downloader using macOS /usr/bin/curl:
1. BellSoft Liberica OpenJDK 17 Lite (macOS ARM64, only ~66 MB!)
2. Android SDK Platform 34 (android.jar)
3. Android SDK Build-Tools 34.0.0 (aapt2, d8, zipalign, apksigner)
4. Offline KaTeX + Marked vendor assets
"""

import concurrent.futures
import os
import re
import shutil
import subprocess
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path("/Users/Admin/.gemini/antigravity/scratch/eit-classroom-assistant")
TC = ROOT / ".toolchain"
DL = TC / "downloads"
JDK_DIR = TC / "jdk"
SDK_DIR = TC / "android-sdk"
VENDOR_DIR = ROOT / "android-app" / "src" / "main" / "assets" / "www" / "vendor"


def curl_head_size(url: str) -> tuple[int, bool]:
    out = subprocess.check_output(
        ["/usr/bin/curl", "-sIL", url], text=True, timeout=25
    )
    size = 0
    accept_ranges = False
    for line in out.splitlines():
        ll = line.lower()
        if ll.startswith("content-length:"):
            val = int(ll.split(":", 1)[1].strip())
            if val > 0:
                size = val
        elif ll.startswith("accept-ranges:") and "bytes" in ll:
            accept_ranges = True
    return size, accept_ranges


def download_part(args: tuple[str, Path, int, int]) -> None:
    url, part_path, start, end = args
    expected = end - start + 1
    if part_path.exists() and part_path.stat().st_size == expected:
        return
    for attempt in range(5):
        already = part_path.stat().st_size if part_path.exists() else 0
        if already >= expected:
            return
        cur_start = start + already
        tmp_part = part_path.with_suffix(part_path.suffix + ".chunk")
        res = subprocess.run(
            [
                "/usr/bin/curl",
                "-fsSL",
                "--retry",
                "3",
                "-r",
                f"{cur_start}-{end}",
                "-o",
                str(tmp_part),
                url,
            ],
            timeout=600,
        )
        if res.returncode == 0 and tmp_part.exists():
            with part_path.open("ab") as out_f, tmp_part.open("rb") as in_f:
                shutil.copyfileobj(in_f, out_f)
            tmp_part.unlink(missing_ok=True)
            if part_path.stat().st_size == expected:
                return
    raise RuntimeError(f"Failed downloading range {start}-{end} of {url}")


def parallel_download(url: str, dest: Path, workers: int = 4) -> None:
    if dest.exists() and dest.stat().st_size > 1024 * 1024:
        print(f"[skip] {dest.name} already downloaded ({dest.stat().st_size / 1048576:.1f} MB)", flush=True)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    size, accept_ranges = curl_head_size(url)
    print(f"[download] {dest.name}: {size / 1048576:.1f} MB (ranges={accept_ranges}, workers={workers})", flush=True)
    if size < 2 * 1024 * 1024 or not accept_ranges:
        subprocess.run(["/usr/bin/curl", "-fsSL", "-o", str(dest), url], check=True)
        return

    chunk_size = (size + workers - 1) // workers
    tasks = []
    parts = []
    for i in range(workers):
        s = i * chunk_size
        if s >= size:
            break
        e = min(size - 1, s + chunk_size - 1)
        p = dest.parent / f"{dest.name}.p{i}"
        parts.append(p)
        tasks.append((url, p, s, e))

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(download_part, tasks))

    tmp = dest.with_suffix(".tmp")
    with tmp.open("wb") as out_f:
        for p in parts:
            with p.open("rb") as in_f:
                shutil.copyfileobj(in_f, out_f)
            p.unlink(missing_ok=True)
    tmp.replace(dest)
    print(f"[done] {dest.name} ({dest.stat().st_size / 1048576:.1f} MB)", flush=True)


def find_google_sdk_urls() -> tuple[str, str]:
    repo_xml = subprocess.check_output(
        ["/usr/bin/curl", "-fsSL", "https://dl.google.com/android/repository/repository2-1.xml"],
        text=True,
        timeout=30,
    )
    plat_matches = re.findall(r"(platform-34[-_a-zA-Z0-9.]*\.zip)", repo_xml)
    plat_std = [m for m in plat_matches if "ext" not in m]
    plat_zip = plat_std[-1] if plat_std else plat_matches[-1]

    root = ET.fromstring(repo_xml)
    bt_zip = None
    for pkg in root.iter("remotePackage"):
        path_attr = pkg.attrib.get("path", "")
        if path_attr.startswith("build-tools;34."):
            for arch in pkg.iter("archive"):
                host_os = arch.findtext("host-os")
                host_arch = arch.findtext("host-arch")
                url_el = arch.find(".//url")
                if host_os == "macosx" and url_el is not None:
                    bt_zip = url_el.text.strip()
                    if host_arch in ("aarch64", "arm64"):
                        break
    if not bt_zip:
        raise RuntimeError("Could not locate macosx build-tools;34 in repository2-1.xml")
    base = "https://dl.google.com/android/repository/"
    return base + plat_zip, base + bt_zip


def fix_exec_perms(directory: Path) -> None:
    for root_d, _, files in os.walk(directory):
        for fn in files:
            fp = Path(root_d) / fn
            if fp.suffix in ("", ".sh") or "bin" in fp.parts or fn in ("aapt2", "d8", "zipalign", "apksigner", "aidl"):
                try:
                    fp.chmod(fp.stat().st_mode | 0o111)
                except Exception:
                    pass


def setup_jdk() -> None:
    if (JDK_DIR / "Home" / "bin" / "javac").exists():
        print("[skip] JDK 17 already extracted", flush=True)
        return
    jdk_url = "https://download.bell-sw.com/java/17.0.13+12/bellsoft-jdk17.0.13+12-macos-aarch64-lite.tar.gz"
    tar_path = DL / "bellsoft-jdk17-lite-aarch64.tar.gz"
    parallel_download(jdk_url, tar_path, workers=4)
    shutil.rmtree(JDK_DIR, ignore_errors=True)
    JDK_DIR.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tf:
        tf.extractall(JDK_DIR, filter="fully_trusted")
    javacs = list(JDK_DIR.glob("**/bin/javac"))
    if not javacs:
        raise RuntimeError("javac not found inside extracted JDK")
    home_dir = javacs[0].parent.parent
    fix_exec_perms(home_dir)
    home_link = JDK_DIR / "Home"
    if home_link.exists() or home_link.is_symlink():
        home_link.unlink()
    home_link.symlink_to(home_dir)
    print("[ok] JDK 17 ready at", home_link, flush=True)


def setup_android_sdk() -> None:
    plat_dir = SDK_DIR / "platforms" / "android-34"
    bt_dir = SDK_DIR / "build-tools" / "34.0.0"
    if (plat_dir / "android.jar").exists() and (bt_dir / "aapt2").exists():
        print("[skip] Android SDK platform-34 & build-tools ready", flush=True)
        return

    plat_url, bt_url = find_google_sdk_urls()
    print("Resolved SDK URLs:", plat_url, bt_url, flush=True)
    plat_zip = DL / "platform-34.zip"
    bt_zip = DL / "build-tools-34.zip"
    parallel_download(plat_url, plat_zip, workers=4)
    parallel_download(bt_url, bt_zip, workers=4)

    tmp_p = DL / "uz_plat"
    shutil.rmtree(tmp_p, ignore_errors=True)
    with zipfile.ZipFile(plat_zip) as zf:
        zf.extractall(tmp_p)
    aj = list(tmp_p.glob("**/android.jar"))[0].parent
    shutil.rmtree(plat_dir, ignore_errors=True)
    plat_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(aj), str(plat_dir))
    shutil.rmtree(tmp_p, ignore_errors=True)

    tmp_b = DL / "uz_bt"
    shutil.rmtree(tmp_b, ignore_errors=True)
    with zipfile.ZipFile(bt_zip) as zf:
        zf.extractall(tmp_b)
    aapt = list(tmp_b.glob("**/aapt2"))[0].parent
    shutil.rmtree(bt_dir, ignore_errors=True)
    bt_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(aapt), str(bt_dir))
    shutil.rmtree(tmp_b, ignore_errors=True)
    fix_exec_perms(bt_dir)
    print("[ok] Android SDK 34 + build-tools ready", flush=True)


if __name__ == "__main__":
    setup_jdk()
    setup_android_sdk()
    print("ALL_TOOLCHAIN_READY", flush=True)
