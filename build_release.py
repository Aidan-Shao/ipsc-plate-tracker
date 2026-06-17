from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from release_config import APP_NAME, APP_VERSION, BUNDLE_ID, RELEASE_VERSION

PROJECT_ROOT = Path(__file__).resolve().parent
DESKTOP_DIR = Path.home() / "Desktop"
BUILD_DIR = PROJECT_ROOT / "build"
DIST_DIR = PROJECT_ROOT / "dist"
RELEASE_ASSETS_DIR = PROJECT_ROOT / "release_assets"
RELEASE_ROOT = PROJECT_ROOT / "release_build"
APP_BUNDLE = DIST_DIR / f"{APP_NAME}.app"


@dataclass(frozen=True)
class ReleasePlan:
    signed: bool
    notarized: bool
    allow_unsigned: bool
    developer_identity: str
    notary_profile: str

    @property
    def trust_label(self) -> str:
        if self.notarized:
            return "notarized"
        if self.signed:
            return "signed_only"
        return "unsigned"


def python_has_modules(python_bin: Path, modules: list[str]) -> bool:
    script = (
        "import importlib.util, sys\n"
        f"mods = {modules!r}\n"
        "missing = [m for m in mods if importlib.util.find_spec(m) is None]\n"
        "sys.exit(0 if not missing else 1)\n"
    )
    result = subprocess.run(
        [str(python_bin), "-c", script],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def run(
    cmd: list[str],
    *,
    cwd: Path = PROJECT_ROOT,
    capture_output: bool = False,
    env_extra: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        cmd,
        cwd=cwd,
        check=check,
        text=True,
        capture_output=capture_output,
        env=env,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a macOS desktop release for iPSC Plate Tracker."
    )
    parser.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="Build a local smoke-test artifact without Developer ID signing or notarization.",
    )
    parser.add_argument(
        "--skip-notarize",
        action="store_true",
        help="Sign the app but skip Apple notarization.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DESKTOP_DIR,
        help="Directory where the final zip is written. Defaults to Desktop.",
    )
    parser.add_argument(
        "--python-bin",
        type=Path,
        default=None,
        help="Python interpreter used for packaging. Defaults to auto-detection.",
    )
    return parser.parse_args()


def release_plan_from_env(args: argparse.Namespace) -> ReleasePlan:
    developer_identity = os.environ.get("APPLE_DEVELOPER_IDENTITY", "").strip()
    notary_profile = os.environ.get("APPLE_NOTARY_PROFILE", "").strip()
    signed = bool(developer_identity)
    notarized = signed and not args.skip_notarize

    if not signed and not args.allow_unsigned:
        raise RuntimeError(
            "No Apple Developer ID signing identity was provided.\n"
            "Set APPLE_DEVELOPER_IDENTITY to a valid 'Developer ID Application: ...' identity,\n"
            "or rerun with --allow-unsigned for a local-only smoke build."
        )

    if notarized and not notary_profile:
        raise RuntimeError(
            "Notarization was requested but APPLE_NOTARY_PROFILE is not set.\n"
            "Create a notarytool keychain profile and export its name via APPLE_NOTARY_PROFILE,\n"
            "or rerun with --skip-notarize if you only want a signed-only build."
        )

    return ReleasePlan(
        signed=signed,
        notarized=notarized,
        allow_unsigned=args.allow_unsigned,
        developer_identity=developer_identity,
        notary_profile=notary_profile,
    )


def remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def clean(output_dir: Path) -> None:
    for path in [BUILD_DIR, DIST_DIR, RELEASE_ROOT, RELEASE_ASSETS_DIR]:
        if path.exists():
            remove_path(path)

    spec_artifact = PROJECT_ROOT / f"{APP_NAME}.spec"
    if spec_artifact.exists():
        spec_artifact.unlink()

    for old_zip in output_dir.glob("iPSC_Plate_Tracker_*_macOS*.zip"):
        old_zip.unlink()


def choose_packaging_python(explicit_python: Path | None) -> Path:
    required_modules = ["PyInstaller", "reportlab", "streamlit"]

    candidates: list[Path] = []
    env_python = os.environ.get("IPSC_BUILD_PYTHON", "").strip()
    if explicit_python:
        candidates.append(explicit_python.expanduser().resolve())
    if env_python:
        candidates.append(Path(env_python).expanduser().resolve())
    candidates.extend(
        [
            Path.home() / "miniconda3" / "bin" / "python",
            Path.home() / "miniconda3" / "bin" / "python3",
            Path("/opt/homebrew/bin/python3"),
            Path("/usr/bin/python3"),
        ]
    )

    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen or not candidate.exists():
            continue
        seen.add(candidate)
        if python_has_modules(candidate, required_modules):
            return candidate

    raise RuntimeError(
        "Could not find a Python environment with PyInstaller, reportlab, and streamlit.\n"
        "Set --python-bin or IPSC_BUILD_PYTHON to the packaging interpreter.\n"
        "On this machine the existing working candidate appears to be /Users/kunmingshao/miniconda3/bin/python."
    )


def build_icon(python_bin: Path) -> None:
    run([str(python_bin), "generate_app_icon.py"])


def detect_host_arch() -> str:
    result = run(["uname", "-m"], capture_output=True)
    return result.stdout.strip()


def build_app(python_bin: Path) -> None:
    run([str(python_bin), "-m", "PyInstaller", "--noconfirm", "--clean", "ipsc_plate_tracker.spec"])


def detect_bundle_architecture(app_bundle: Path) -> str:
    executable = app_bundle / "Contents" / "MacOS" / APP_NAME
    result = run(["lipo", "-archs", str(executable)], capture_output=True)
    archs = result.stdout.strip().split()
    normalized = sorted(set(archs))
    if normalized == ["arm64", "x86_64"]:
        return "universal2"
    if len(normalized) == 1:
        return normalized[0]
    return "+".join(normalized) if normalized else "unknown"


def artifact_basename(bundle_arch: str, plan: ReleasePlan) -> str:
    base = f"iPSC_Plate_Tracker_{RELEASE_VERSION}_macOS_{bundle_arch}"
    if plan.notarized:
        return base
    if plan.signed:
        return f"{base}_SIGNED_ONLY"
    return f"{base}_UNSIGNED"


def build_docs(python_bin: Path, bundle_arch: str, plan: ReleasePlan) -> None:
    run(
        [str(python_bin), "create_user_guide.py"],
        env_extra={
            "IPSC_RELEASE_ARCH": bundle_arch,
            "IPSC_RELEASE_TRUST": plan.trust_label,
        },
    )
    (RELEASE_ASSETS_DIR / "图标来源.txt").write_text(
        "App icon theme reference:\n"
        "Wikimedia Commons - File:Neutrophil.svg\n"
        "https://commons.wikimedia.org/wiki/File:Neutrophil.svg\n"
        "License on source page: CC BY-SA 4.0\n\n"
        "The shipped app icon in this package is a custom local illustration inspired by neutrophil morphology,\n"
        "not a direct copy of the source file.\n",
        encoding="utf-8",
    )


def scrub_xattrs(path: Path) -> None:
    run(["xattr", "-cr", str(path)])


def remove_ds_store(root: Path) -> None:
    for path in root.rglob(".DS_Store"):
        path.unlink()


def iter_code_targets(app_bundle: Path) -> list[Path]:
    targets: list[Path] = []
    for path in app_bundle.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if ".framework/" in path.as_posix():
            continue
        if path.suffix in {".dylib", ".so"}:
            targets.append(path)
            continue
        if "Contents/MacOS/" in path.as_posix():
            targets.append(path)
    targets.sort(key=lambda item: (len(item.parts), str(item)), reverse=True)
    return targets


def sign_app_bundle(app_bundle: Path, identity: str) -> None:
    for target in iter_code_targets(app_bundle):
        run(["codesign", "--force", "--sign", identity, "--timestamp", str(target)])

    run(
        [
            "codesign",
            "--force",
            "--sign",
            identity,
            "--timestamp",
            "--options",
            "runtime",
            str(app_bundle),
        ]
    )


def verify_codesign(app_bundle: Path) -> None:
    run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_bundle)])


def assess_gatekeeper(app_bundle: Path) -> tuple[bool, str]:
    result = run(
        ["spctl", "--assess", "--type", "execute", "--verbose=4", str(app_bundle)],
        capture_output=True,
        check=False,
    )
    combined = "\n".join(part for part in [result.stdout, result.stderr] if part).strip()
    return result.returncode == 0, combined


def notarize_app_bundle(app_bundle: Path, notary_profile: str) -> None:
    with tempfile.TemporaryDirectory() as temp_dir_name:
        temp_dir = Path(temp_dir_name)
        submit_zip = temp_dir / f"{APP_NAME}.zip"
        run(
            [
                "ditto",
                "-c",
                "-k",
                "--sequesterRsrc",
                "--keepParent",
                str(app_bundle),
                str(submit_zip),
            ]
        )
        run(
            [
                "xcrun",
                "notarytool",
                "submit",
                str(submit_zip),
                "--keychain-profile",
                notary_profile,
                "--wait",
            ]
        )
    run(["xcrun", "stapler", "staple", str(app_bundle)])
    run(["xcrun", "stapler", "validate", str(app_bundle)])


def write_release_metadata(release_folder: Path, bundle_arch: str, plan: ReleasePlan) -> None:
    notarization_line = (
        "Apple notarization: complete"
        if plan.notarized
        else "Apple notarization: not performed"
    )
    signature_line = (
        f"Code signing: Developer ID ({plan.developer_identity})"
        if plan.signed
        else "Code signing: none (local test build only)"
    )
    release_folder.joinpath("版本.txt").write_text(
        f"{APP_NAME}\n"
        f"Version: {RELEASE_VERSION}\n"
        f"App version: {APP_VERSION}\n"
        f"Bundle identifier: {BUNDLE_ID}\n"
        f"Architecture: {bundle_arch}\n"
        f"{signature_line}\n"
        f"{notarization_line}\n",
        encoding="utf-8",
    )
    release_folder.joinpath("分发说明.txt").write_text(
        "这个 app 已经自带 Python 和运行依赖。\n"
        "终端用户不需要自己安装 Python、pip 或任何 package。\n\n"
        f"当前构建架构: {bundle_arch}\n"
        f"当前构建信任状态: {plan.trust_label}\n\n"
        "重要:\n"
        "- 只有经过 Apple Developer ID 签名并完成 notarization 的版本，才适合直接发给不懂技术的 Mac 用户。\n"
        "- 如果你看到 macOS 提示 “is damaged and can't be opened”，通常不是 Python 没装，而是这个包没有通过 Gatekeeper 信任链。\n"
        "- arm64 只适用于 Apple Silicon Mac；如果需要 Intel Mac，也必须额外做 x86_64 或 universal2 构建。\n",
        encoding="utf-8",
    )


def assemble_release(release_folder: Path, bundle_arch: str, plan: ReleasePlan) -> None:
    release_folder.mkdir(parents=True, exist_ok=True)
    shutil.copytree(APP_BUNDLE, release_folder / APP_BUNDLE.name)
    shutil.copy2(RELEASE_ASSETS_DIR / "用户指南.pdf", release_folder / "用户指南.pdf")
    shutil.copy2(RELEASE_ASSETS_DIR / "请先阅读.txt", release_folder / "请先阅读.txt")
    shutil.copy2(RELEASE_ASSETS_DIR / "图标来源.txt", release_folder / "图标来源.txt")
    write_release_metadata(release_folder, bundle_arch, plan)
    remove_ds_store(release_folder)


def create_zip(release_folder: Path, zip_path: Path) -> None:
    run(
        [
            "ditto",
            "-c",
            "-k",
            "--sequesterRsrc",
            "--keepParent",
            str(release_folder),
            str(zip_path),
        ]
    )


def verify_distribution(app_bundle: Path, plan: ReleasePlan) -> None:
    verify_codesign(app_bundle)
    accepted, details = assess_gatekeeper(app_bundle)

    if plan.notarized and not accepted:
        raise RuntimeError(
            "Gatekeeper still rejects the notarized app bundle.\n"
            f"{details or 'No spctl output was returned.'}"
        )

    if not plan.notarized and accepted:
        print("Gatekeeper accepted a non-notarized build. This can happen on the local build machine.")
    elif not plan.notarized:
        print("Gatekeeper status for this local build:")
        print(details or "spctl returned no details.")


def main() -> None:
    args = parse_args()
    plan = release_plan_from_env(args)
    python_bin = choose_packaging_python(args.python_bin)
    output_dir = args.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    clean(output_dir)
    build_icon(python_bin)
    build_app(python_bin)
    bundle_arch = detect_bundle_architecture(APP_BUNDLE)
    build_docs(python_bin, bundle_arch, plan)
    scrub_xattrs(APP_BUNDLE)

    if plan.signed:
        sign_app_bundle(APP_BUNDLE, plan.developer_identity)
        verify_codesign(APP_BUNDLE)

    if plan.notarized:
        notarize_app_bundle(APP_BUNDLE, plan.notary_profile)

    verify_distribution(APP_BUNDLE, plan)

    release_name = artifact_basename(bundle_arch, plan)
    release_folder = RELEASE_ROOT / release_name
    zip_path = output_dir / f"{release_name}.zip"
    assemble_release(release_folder, bundle_arch, plan)
    create_zip(release_folder, zip_path)

    print(f"Host architecture: {detect_host_arch()}")
    print(f"Packaging Python: {python_bin}")
    print(f"Bundle architecture: {bundle_arch}")
    print(f"Trust state: {plan.trust_label}")
    print(f"Created release zip: {zip_path}")


if __name__ == "__main__":
    main()
