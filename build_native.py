#!/usr/bin/env python3
"""Build the optional macOS UI/Reminders helper from source on this Mac."""
import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
from settings import APP_BUNDLE_NAME, APP_EXECUTABLE_NAME, BUNDLE_IDENTIFIER, CONFIG_ENV, URL_SCHEME, user_home, VERSION
from install import LAUNCHD_PREFIX, preflight_legacy_writers


def plist(source_commit=None):
    return {
        "CFBundleDisplayName": "CampusKeep",
        "CFBundleExecutable": APP_EXECUTABLE_NAME,
        "CFBundleIdentifier": BUNDLE_IDENTIFIER,
        "CFBundleName": "CampusKeep",
        "CFBundleIconFile": "CampusKeep.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": source_commit or "1",
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSRemindersUsageDescription": "Manage only CampusKeep's dedicated reminder list and its course deadlines.",
        "NSRemindersFullAccessUsageDescription": "Manage only CampusKeep's dedicated reminder list and its course deadlines.",
        "NSDocumentsFolderUsageDescription": "Read only recordings explicitly kept in the configured classroom folder.",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "CFBundleURLTypes": [{"CFBundleURLName": BUNDLE_IDENTIFIER, "CFBundleURLSchemes": [URL_SCHEME]}],
    }


def _is_macho_file(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with path.open("rb") as fh:
            magic = fh.read(4)
    except OSError:
        return False
    return magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")


def _sign_nested_machos(root: Path):
    """按由内而外顺序逐一签署内嵌动态库（.dylib/.so）与可执行文件，避免依赖已弃用的 codesign --deep。"""
    libs = []
    bins = []
    for item in sorted(root.rglob("*")):
        if not _is_macho_file(item):
            continue
        item.chmod(0o755)
        if item.suffix in (".dylib", ".so"):
            libs.append(item)
        else:
            bins.append(item)
    for target in libs + bins:
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(target)], check=True)


def build(output, sdk=None, service_manifest=None, offline_rc=False, service_source=None, rc_revision="1", manual_sync_rc=False, rc2_port=18593, channel_profile=None, build_metadata=None, demo_runtime=None, allow_unmanifested_test_bundle=False):
    if sys.platform != "darwin":
        raise RuntimeError("native_app_requires_macos")
    if not service_manifest and not allow_unmanifested_test_bundle:
        raise ValueError("service_manifest_required")
    output = Path(output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="campuskeep-native-") as temporary:
        bundle = Path(temporary) / APP_BUNDLE_NAME
        binary = bundle / "Contents" / "MacOS" / APP_EXECUTABLE_NAME
        binary.parent.mkdir(parents=True)
        resources = bundle / "Contents" / "Resources"
        resources.mkdir()
        shutil.copy2(HERE / "macos" / "Assets" / "CampusKeep.icns", resources / "CampusKeep.icns")
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, check=True, capture_output=True, text=True).stdout.strip()
        info = plist(commit)
        if offline_rc:
            info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc1", CFBundleName="CampusKeep RC1",
                        CFBundleDisplayName="CampusKeep RC1", CampusKeepOfflineRC=True,
                        CFBundleVersion="20261017.1", CampusKeepSourceCommit=commit,
                        CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc1", "CFBundleURLSchemes":["campuskeep-rc1"]}])
            if rc_revision == "1.1":
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc11", CFBundleName="CampusKeep RC1.1",
                            CFBundleDisplayName="CampusKeep RC1.1", CFBundleShortVersionString="1.1",
                            CFBundleVersion="20261017.11", CampusKeepRCPort=18592,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc11", "CFBundleURLSchemes":["campuskeep-rc11"]}])
            if rc_revision == "2":
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc2", CFBundleName="CampusKeep RC2",
                            CFBundleDisplayName="CampusKeep RC2", CFBundleShortVersionString="2.0",
                            CFBundleVersion="20261020.2", CampusKeepRCPort=18593,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc2", "CFBundleURLSchemes":["campuskeep-rc2"]}])
                info['CampusKeepManualSyncRC'] = manual_sync_rc
                if not 18500 <= rc2_port <= 18999:
                    raise ValueError('rc2_candidate_port_required')
                info['CampusKeepRCPort'] = rc2_port
            if rc_revision == "3":
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc3", CFBundleName="CampusKeep RC3",
                            CFBundleDisplayName="CampusKeep RC3", CFBundleShortVersionString="3.0",
                            CFBundleVersion="20261021.3", CampusKeepRCPort=rc2_port,
                            CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc3", "CFBundleURLSchemes":["campuskeep-rc3"]}])
                if not 18500 <= rc2_port <= 18999:
                    raise ValueError('rc_candidate_port_required')
            if rc_revision == "3.2":
                if not 18500 <= rc2_port <= 18999:
                    raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc3p2", CFBundleName="CampusKeep RC3-P2",
                            CFBundleDisplayName="CampusKeep RC3-P2", CFBundleShortVersionString="3.2",
                            CFBundleVersion="20261021.32", CampusKeepRCPort=rc2_port,
                            CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc3p2", "CFBundleURLSchemes":["campuskeep-rc3p2"]}])
            if rc_revision == "4":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc4", CFBundleName="CampusKeep RC4",
                            CFBundleDisplayName="CampusKeep RC4", CFBundleShortVersionString="4.0",
                            CFBundleVersion="20261022.4", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc4", "CFBundleURLSchemes":["campuskeep-rc4"]}])
            if rc_revision == "4.1":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc41", CFBundleName="CampusKeep RC4.1",
                            CFBundleDisplayName="CampusKeep RC4.1", CFBundleShortVersionString="4.1",
                            CFBundleVersion="20261022.41", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc41", "CFBundleURLSchemes":["campuskeep-rc41"]}])
            if rc_revision == "5":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc5", CFBundleName="CampusKeep RC5",
                            CFBundleDisplayName="CampusKeep RC5", CFBundleShortVersionString="5.0",
                            CFBundleVersion="20261023.5", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc5", "CFBundleURLSchemes":["campuskeep-rc5"]}])
            if rc_revision == "5.1":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc51", CFBundleName="CampusKeep RC5.1",
                            CFBundleDisplayName="CampusKeep RC5.1", CFBundleShortVersionString="5.1",
                            CFBundleVersion="20261023.51", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc51", "CFBundleURLSchemes":["campuskeep-rc51"]}])
            if rc_revision == "5.2":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc52", CFBundleName="CampusKeep RC5.2",
                            CFBundleDisplayName="CampusKeep RC5.2", CFBundleShortVersionString="5.2",
                            CFBundleVersion="20261023.52", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc52", "CFBundleURLSchemes":["campuskeep-rc52"]}])
            if rc_revision == "5.3":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc53", CFBundleName="CampusKeep RC5.3",
                            CFBundleDisplayName="CampusKeep RC5.3", CFBundleShortVersionString="5.3",
                            CFBundleVersion="20261023.53", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc53", "CFBundleURLSchemes":["campuskeep-rc53"]}])
            if rc_revision == "5.3.1":
                if not 18500 <= rc2_port <= 18999: raise ValueError('rc_candidate_port_required')
                info.update(CFBundleIdentifier="io.github.537lab.campuskeep.rc531", CFBundleName="CampusKeep RC5.3.1",
                            CFBundleDisplayName="CampusKeep RC5.3.1", CFBundleShortVersionString="5.3.1",
                            CFBundleVersion="20261024.531", CampusKeepRCPort=rc2_port, CampusKeepManualSyncRC=manual_sync_rc,
                            CFBundleURLTypes=[{"CFBundleURLName":"io.github.537lab.campuskeep.rc531", "CFBundleURLSchemes":["campuskeep-rc531"]}])
            if rc_revision == "1.1":
                info["NSDocumentsFolderUsageDescription"] = "Read only this offline candidate’s private saved-course cache in Documents; no Canvas requests or credentials."
            for key in (("NSRemindersFullAccessUsageDescription",) if rc_revision == "1.1" else ("NSRemindersFullAccessUsageDescription", "NSDocumentsFolderUsageDescription")):
                info.pop(key, None)
        if channel_profile is not None:
            if channel_profile['bundle_id'] not in ('io.github.537lab.campuskeep.beta', 'io.github.537lab.campuskeep.app'):
                raise ValueError('unknown_channel_identity')
            metadata = build_metadata or {}
            info.update(CFBundleIdentifier=channel_profile['bundle_id'],
                        CFBundleName=channel_profile['name'], CFBundleDisplayName=channel_profile['name'],
                        CFBundleShortVersionString=metadata['version'], CFBundleVersion=metadata['build_number'],
                        CampusKeepChannel=metadata['channel'], CampusKeepDataDirectory=channel_profile['data_directory'],
                        CampusKeepURLScheme=channel_profile['scheme'], CampusKeepRCPort=0,
                        CampusKeepOfflineRC=True, CampusKeepManualSyncRC=True,
                        CampusKeepNotificationsEnabled=channel_profile.get('notifications', False),
                        CampusKeepSourceCommit=commit, CampusKeepBuildTime=metadata['built_at'],
                        CFBundleURLTypes=[{'CFBundleURLName':channel_profile['bundle_id'], 'CFBundleURLSchemes':[channel_profile['scheme']]}])
            (resources / 'BuildInfo.json').write_text(__import__('json').dumps(metadata, indent=2))
        if demo_runtime is not None:
            if not offline_rc or channel_profile is not None or manual_sync_rc or service_manifest is None:
                raise ValueError('demo_requires_independent_offline_manifest')
            donor = Path(demo_runtime).resolve()
            if not (donor / 'python/bin/python3.13').is_file():
                raise ValueError('demo_runtime_missing')
            shutil.copytree(donor / 'python', resources / 'python', symlinks=True)
            shutil.copy2(donor / 'PythonRuntime.json', resources / 'PythonRuntime.json')
            info.update(CFBundleIdentifier='io.github.537lab.campuskeep.demo.m1.20261122',
                        CFBundleName='CampusKeep Demo', CFBundleDisplayName='CampusKeep Demo',
                        CampusKeepDemo=True, CampusKeepNotificationsEnabled=False,
                        CampusKeepManualSyncRC=False, CampusKeepRCPort=rc2_port,
                        CFBundleURLTypes=[{'CFBundleURLName':'io.github.537lab.campuskeep.demo.m1.20261122',
                                           'CFBundleURLSchemes':['campuskeep-demo-m1']}])
        (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
        if offline_rc:
            shutil.copytree(service_source or HERE / "src", resources / "service", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            for item in (resources / "service").rglob("*"):
                if item.is_dir():
                    item.chmod(0o755)
                elif item.is_file():
                    item.chmod(0o755 if os.access(item, os.X_OK) else 0o644)
            (resources / "service").chmod(0o755)
        if service_manifest:
            # Signed by the same bundle seal as the executable; runtime verifies
            # its complete frozen inventory before any connect or launch.
            import json
            manifest = Path(service_manifest).expanduser().resolve()
            value = json.loads(manifest.read_text())
            required = {"version", "python_executable", "python_sha256", "release_directory", "files", "code_resources_sha256", "root", "root_identity", "root_device", "root_inode", "config_path", "config_identity", "server_sha256", "source_commit"}
            if not required.issubset(value) or value["version"] not in (1, 2):
                raise ValueError("invalid_service_manifest")
            if channel_profile is not None:
                from tools.bundle_python import prepare
                runtime = prepare(resources / 'python')
                # 先由内而外签署全部内嵌 .dylib/.so 与 python 可执行文件，再计算最终 python_sha256 写入清单
                _sign_nested_machos(resources / 'python')
                value['python_executable'] = runtime.relative_to(resources).as_posix()
                value['python_sha256'] = __import__('hashlib').sha256(runtime.read_bytes()).hexdigest()
            (resources / 'ServiceManifest.json').write_text(json.dumps(value, indent=2), encoding='utf-8')
        command = ["xcrun", "swiftc", "-target", "arm64-apple-macosx13.0",
                   "-module-cache-path", str(Path(temporary) / "swift-module-cache")]
        if sdk:
            command += ["-sdk", str(Path(sdk).expanduser())]
        command += [
                        str(HERE / "macos" / "main.swift"),
                        str(HERE / "macos" / "DesktopHost.swift"),
                        str(HERE / "macos" / "LocalService.swift"),
                        str(HERE / "macos" / "NativeNotifications.swift"),
                        "-framework", "AppKit", "-framework", "WebKit",
                        "-framework", "EventKit", "-framework", "UserNotifications",
                        "-o", str(binary)]
        subprocess.run(command, check=True)
        # 显式规范应用包目录与主程序权限，避免异常构建环境 umask=000 产出世界可写目录
        for directory in (bundle, bundle / "Contents", binary.parent, resources):
            directory.chmod(0o755)
        binary.chmod(0o755)
        for plist_or_meta in (bundle / "Contents" / "Info.plist", resources / "ServiceManifest.json", resources / "BuildInfo.json", resources / "PythonRuntime.json"):
            if plist_or_meta.is_file():
                plist_or_meta.chmod(0o644)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
        backup = None
        if output.exists():
            backup = output.with_name(output.name + ".previous")
            if backup.exists():
                shutil.rmtree(backup)
            output.rename(backup)
        try:
            shutil.copytree(bundle, output, symlinks=True)
            subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(output)], check=True)
        except Exception:
            if output.exists():
                shutil.rmtree(output)
            if backup is not None:
                backup.rename(output)
            raise
    return output


def activate_service(bundle, base):
    base = Path(base).expanduser().resolve()
    app = base / "app"
    if not (app / "workbench_server.py").is_file():
        raise FileNotFoundError("install_the_python_app_first")
    agents = user_home() / "Library" / "LaunchAgents"
    preflight_legacy_writers(agents)
    label = LAUNCHD_PREFIX + ".web"
    path = agents / (label + ".plist")
    if not path.is_file():
        raise FileNotFoundError("web_launch_agent_missing")
    settings = plistlib.loads(path.read_bytes())
    settings["ProgramArguments"] = [str(bundle / "Contents" / "MacOS" / APP_EXECUTABLE_NAME), "serve"]
    env = settings.setdefault("EnvironmentVariables", {})
    env["CAMPUSKEEP_PYTHON"] = sys.executable
    env[CONFIG_ENV] = str(base / "config.json")
    backup = path.with_suffix(".plist.before-native")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_bytes(plistlib.dumps(settings))
    domain = "gui/" + str(os.getuid())
    subprocess.run(["/bin/launchctl", "bootout", domain + "/" + label], capture_output=True)
    result = subprocess.run(["/bin/launchctl", "bootstrap", domain, str(path)], capture_output=True)
    if result.returncode:
        shutil.copy2(backup, path)
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(path)], capture_output=True)
        raise RuntimeError("native_web_launch_failed_restored_previous_job")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(user_home() / "Applications" / APP_BUNDLE_NAME))
    parser.add_argument("--sdk", help="Optional matching macOS SDK path if the selected Xcode toolchain and SDK differ")
    parser.add_argument("--service-manifest", required=True, help="Frozen trusted service manifest embedded in signed bundle resources (use tools/develop.py build-stable for full releases)")
    parser.add_argument("--activate-web-service", action="store_true")
    parser.add_argument("--base", default=str(user_home() / "Library" / "Application Support" / "CampusKeep"))
    args = parser.parse_args()
    destination = build(args.output, args.sdk, args.service_manifest)
    if args.activate_web_service:
        activate_service(destination, args.base)
    print(destination)
