"""Check GitHub Releases and stage a Windows update."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile


INSTALL_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$install = $env:JAPP_INSTALL_DIR
$staging = $env:JAPP_INSTALL_STAGE
$source = $env:JAPP_INSTALL_SOURCE
$log = Join-Path $install 'update_log.txt'
$items = @('_internal', 'JApp.exe')
$previous = @()
$installed = @()

function Write-UpdateLog($message) {
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) $message" -Encoding UTF8 -ErrorAction SilentlyContinue
}

try {
    if ($env:JAPP_INSTALL_PARENT -ne '0') {
        $parent = Get-Process -Id ([int]$env:JAPP_INSTALL_PARENT) -ErrorAction SilentlyContinue
        if ($null -ne $parent -and -not $parent.WaitForExit(30000)) {
            throw 'JApp did not close within 30 seconds.'
        }
    }

    $next = New-Item -ItemType Directory -Path (Join-Path $staging 'next')
    $backup = New-Item -ItemType Directory -Path (Join-Path $staging 'previous')
    foreach ($item in $items) {
        Copy-Item -LiteralPath (Join-Path $source $item) -Destination $next.FullName -Recurse
    }
    foreach ($item in $items) {
        $destination = Join-Path $install $item
        if (Test-Path -LiteralPath $destination) {
            Move-Item -LiteralPath $destination -Destination $backup.FullName
            $previous += $item
        }
        Move-Item -LiteralPath (Join-Path $next.FullName $item) -Destination $destination
        $installed += $item
    }
    if ($env:JAPP_INSTALL_RESTART -eq '1') {
        Start-Process -FilePath (Join-Path $install 'JApp.exe') -WorkingDirectory $install
    }
} catch {
    Write-UpdateLog "Update failed: $_"
    foreach ($item in $installed) {
        $destination = Join-Path $install $item
        Move-Item -LiteralPath $destination -Destination $next.FullName -ErrorAction Continue
    }
    foreach ($item in $previous) {
        $saved = Join-Path $backup.FullName $item
        Move-Item -LiteralPath $saved -Destination (Join-Path $install $item) -ErrorAction Continue
    }
    Write-UpdateLog "Recovery files: $staging"
    exit 1
}

Write-UpdateLog 'Update installed successfully.'
$resolvedStage = (Resolve-Path -LiteralPath $staging).Path
$resolvedInstall = (Resolve-Path -LiteralPath $install).Path
if ([IO.Path]::GetDirectoryName($resolvedStage) -eq $resolvedInstall -and
    [IO.Path]::GetFileName($resolvedStage).StartsWith('.japp-install-')) {
    Remove-Item -LiteralPath $resolvedStage -Recurse -Force -ErrorAction SilentlyContinue
}
'''


class VersionManager:
    GITHUB_REPO = 'Lucienwooo/ChroLens-JApp'
    API_URL = f'https://api.github.com/repos/{GITHUB_REPO}/releases/latest'
    RELEASE_PREFIX = f'https://github.com/{GITHUB_REPO}/releases/download/'

    def __init__(self, current_version, logger=None):
        self.current_version = current_version
        self._logger = logger or (lambda msg: print(f'[VersionManager] {msg}'))
        self.app_dir = os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__))
        self._release_asset = None

    def log(self, msg):
        self._logger(msg)

    def check_for_updates(self):
        self._release_asset = None
        try:
            req = urllib.request.Request(self.API_URL, headers={'User-Agent': 'ChroLens-JApp'})
            with urllib.request.urlopen(req, timeout=10) as response:
                data = json.load(response)
            latest = data['tag_name'].lstrip('vV')
            if not self._is_newer_version(latest, self.current_version):
                return {'has_update': False, 'latest_version': latest, 'download_url': '', 'release_notes': ''}
            assets = [item for item in data.get('assets', [])
                      if re.fullmatch(r'(?:ChroLens[-_])?JApp(?:[-_](?:v?\d+(?:\.\d+)+|Windows|x64))*\.zip',
                                      item.get('name', ''), re.I)
                      and item.get('browser_download_url', '').startswith(self.RELEASE_PREFIX)
                      and item.get('state', 'uploaded') == 'uploaded']
            if not assets:
                self.log('Release has no JApp Windows build.')
                return None
            asset = min(assets, key=lambda item: item['name'].casefold() != 'japp.zip')
            self._release_asset = asset
            return {'has_update': True, 'version': latest, 'download_url': asset['browser_download_url'],
                    'release_notes': data.get('body', ''), 'published_at': data.get('published_at', ''),
                    'html_url': data.get('html_url', '')}
        except (OSError, KeyError, TypeError, ValueError) as error:
            self.log(f'Update check failed: {error}')
            return None

    @staticmethod
    def _is_newer_version(latest, current):
        try:
            from packaging.version import Version
            return Version(latest) > Version(current)
        except ImportError:
            def numeric(version):
                values = tuple(map(int, version.split('.')))
                while len(values) > 1 and values[-1] == 0:
                    values = values[:-1]
                return values

            return numeric(latest) > numeric(current)

    def download_update(self, download_url, progress_callback=None):
        asset = self._release_asset
        if not asset or download_url != asset['browser_download_url']:
            self.log('The download URL does not match the checked release.')
            return None
        temp_dir = tempfile.mkdtemp(prefix='japp_update_')
        zip_path = Path(temp_dir) / 'update.zip'
        try:
            req = urllib.request.Request(download_url, headers={'User-Agent': 'ChroLens-JApp'})
            digest = hashlib.sha256()
            size = 0
            with urllib.request.urlopen(req, timeout=30) as response, zip_path.open('wb') as output:
                total = int(asset.get('size') or response.headers.get('Content-Length') or 0)
                while chunk := response.read(256 * 1024):
                    size += len(chunk)
                    if total and size > total:
                        raise ValueError('Release asset size exceeds the announced size.')
                    output.write(chunk)
                    digest.update(chunk)
                    if progress_callback:
                        progress_callback(size, total)
            if not size or (total and size != total):
                raise ValueError('Release asset was truncated.')
            expected = asset.get('digest')
            if expected and 'sha256:' + digest.hexdigest() != expected.casefold():
                raise ValueError('Release asset SHA-256 does not match.')
            return str(zip_path)
        except Exception as error:
            self.log(f'Download failed: {error}')
            shutil.rmtree(temp_dir, ignore_errors=True)
            return None

    def extract_update(self, zip_path):
        extract_dir = Path(zip_path).parent / 'extracted'
        try:
            with zipfile.ZipFile(zip_path) as archive:
                files = archive.infolist()
                if sum(file.file_size for file in files) > 1024 ** 3:
                    raise ValueError('Update archive exceeds the extraction limit.')
                for file in files:
                    parts = file.filename.replace('\\', '/').rstrip('/').split('/')
                    mode = file.external_attr >> 16
                    if (not parts or any(part in ('', '.', '..') or ':' in part or
                                         part.rstrip(' .') != part or Path(part).is_reserved() for part in parts)
                            or stat.S_ISLNK(mode)):
                        raise ValueError('Update archive contains an invalid Windows path.')
                extract_dir.mkdir()
                archive.extractall(extract_dir)
            if not self._find_update_source(extract_dir):
                raise ValueError('Archive has no complete JApp Windows build.')
            return str(extract_dir)
        except Exception as error:
            self.log(f'Extraction failed: {error}')
            return None

    @staticmethod
    def _find_update_source(extract_dir):
        root = Path(extract_dir)
        candidates = [root, *root.glob('*'), *root.glob('*/*')]
        for entry in candidates:
            exe, internal = entry / 'JApp.exe', entry / '_internal'
            if exe.is_file() and internal.is_dir() and any(internal.iterdir()):
                return entry
        return None

    def apply_update(self, extract_dir, restart_after=True):
        staging = None
        try:
            source = self._find_update_source(extract_dir)
            if not source or not getattr(sys, 'frozen', False):
                raise ValueError('Applying updates requires a packaged JApp Windows installation.')
            install = Path(self.app_dir).resolve()
            if Path(sys.executable).resolve() != install / 'JApp.exe':
                raise ValueError('The running executable is not the packaged JApp.exe.')
            staging = Path(tempfile.mkdtemp(prefix='.japp-install-', dir=install))
            payload = staging / 'payload'
            payload.mkdir()
            shutil.copy2(source / 'JApp.exe', payload / 'JApp.exe')
            shutil.copytree(source / '_internal', payload / '_internal')
            script = staging / 'install.ps1'
            script.write_text(INSTALL_SCRIPT, encoding='utf-8-sig')
            env = {**os.environ, 'JAPP_INSTALL_DIR': str(install), 'JAPP_INSTALL_STAGE': str(staging),
                   'JAPP_INSTALL_SOURCE': str(payload), 'JAPP_INSTALL_PARENT': str(os.getpid()),
                   'JAPP_INSTALL_RESTART': '1' if restart_after else '0'}
            powershell = Path(os.environ['SystemRoot']) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
            subprocess.Popen([str(powershell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                              '-File', str(script)], cwd=install, env=env,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return True
        except Exception as error:
            self.log(f'Could not stage the update: {error}')
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
            return False
