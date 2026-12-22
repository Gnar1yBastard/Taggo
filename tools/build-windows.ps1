# Сборка Taggo для Windows. Запуск из папки проекта:
#   powershell -ExecutionPolicy Bypass -File tools\build-windows.ps1
# Нужен Python 3.12 (64-бит) с python.org или: winget install -e --id Python.Python.3.12
# Результат: dist-win\Taggo\Taggo.exe, dist-win\Taggo-<версия>-win64.zip и установщик dist-win\Taggo-<версия>-setup.exe
# Только установщик из уже собранного dist-win\Taggo:  powershell -ExecutionPolicy Bypass -File tools\build-windows.ps1 -InstallerOnly
param([switch]$InstallerOnly)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # иначе Invoke-WebRequest качает очень медленно
Set-Location (Split-Path $PSScriptRoot -Parent)

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "ОШИБКА: $text" -ForegroundColor Red; exit 1 }

function Get-Checked($url, $file, $expected) {
    Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing
    $got = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $expected.ToLower()) { Fail "контрольная сумма $file не сходится: ждал $expected, получил $got" }
}

function Get-Sum($text, $name) {
    foreach ($row in ($text -split "`n")) {
        $parts = $row.Trim() -split "\s+"
        if ($parts.Count -ge 2 -and $parts[-1].TrimStart("*") -eq $name) { return $parts[0] }
    }
    # deno writes it as 'Hash : ...' (PowerShell Get-FileHash format): take the one 64-digit hex value
    $m = [regex]::Match($text, "[0-9A-Fa-f]{64}")
    if ($m.Success) { return $m.Value }
    Fail "нет контрольной суммы для $name"
}

$version = (Select-String -Path src\updater.py -Pattern '^APP_VERSION = "(.+)"').Matches[0].Groups[1].Value
Write-Host "Taggo $version для Windows" -ForegroundColor Green

if (-not $InstallerOnly) {

Step "Python 3.12"
$python = $null
try { $python = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null) } catch {}
if (-not $python) { Fail "нет Python 3.12. Поставь: winget install -e --id Python.Python.3.12  (или с python.org, галочка 'Add to PATH'), потом запусти скрипт снова" }
Write-Host $python

Step "Окружение и библиотеки"
if (-not (Test-Path venv-win\Scripts\python.exe)) { & py -3.12 -m venv venv-win }
$vpy = "venv-win\Scripts\python.exe"
& $vpy -m pip install --upgrade pip --quiet
& $vpy -m pip install -r tools\requirements-windows.txt --quiet
if ($LASTEXITCODE -ne 0) { Fail "pip не поставил библиотеки" }

$deps = "build-deps-win"
New-Item -ItemType Directory -Force -Path "$deps\bin" | Out-Null

Step "ffmpeg (LGPL, сборка BtbN, на неё ссылается ffmpeg.org)"
if (-not (Test-Path "$deps\bin\ffmpeg.exe")) {
    $base = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest"
    $zip = "ffmpeg-n9.1-latest-win64-lgpl-9.1.zip"
    $sums = (Invoke-WebRequest -Uri "$base/checksums.sha256" -UseBasicParsing).Content
    if ($sums -is [byte[]]) { $sums = [Text.Encoding]::UTF8.GetString($sums) }
    Get-Checked "$base/$zip" "$deps\ffmpeg.zip" (Get-Sum $sums $zip)
    Expand-Archive "$deps\ffmpeg.zip" "$deps\ffmpeg" -Force
    foreach ($exe in "ffmpeg.exe", "ffprobe.exe") {
        Copy-Item (Get-ChildItem "$deps\ffmpeg" -Recurse -Filter $exe | Select-Object -First 1).FullName "$deps\bin\$exe"
    }
    & "$deps\bin\ffmpeg.exe" -hide_banner -buildconf | Select-String "enable-gpl|enable-nonfree" | ForEach-Object { Fail "это не LGPL-сборка ffmpeg: $_" }
}
& "$deps\bin\ffmpeg.exe" -hide_banner -version | Select-Object -First 1

Step "deno (официальный релиз)"
if (-not (Test-Path "$deps\bin\deno.exe")) {
    $base = "https://github.com/denoland/deno/releases/download/v2.9.9"
    $zip = "deno-x86_64-pc-windows-msvc.zip"
    $sum = (Invoke-WebRequest -Uri "$base/$zip.sha256sum" -UseBasicParsing).Content
    if ($sum -is [byte[]]) { $sum = [Text.Encoding]::UTF8.GetString($sum) }
    Get-Checked "$base/$zip" "$deps\deno.zip" (Get-Sum $sum $zip)
    Expand-Archive "$deps\deno.zip" "$deps\deno" -Force
    Copy-Item "$deps\deno\deno.exe" "$deps\bin\deno.exe"
}
& "$deps\bin\deno.exe" --version | Select-Object -First 1

Step "Сборка Taggo.exe"
Remove-Item -Recurse -Force build-win, dist-win -ErrorAction SilentlyContinue
& "venv-win\Scripts\pyinstaller.exe" tools\taggo-win.spec --distpath dist-win --workpath build-win --noconfirm --log-level WARN
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller не собрал программу" }

Step "Самопроверка"
$report = Join-Path (Get-Location) "dist-win\selftest.txt"
$proc = Start-Process -FilePath "dist-win\Taggo\Taggo.exe" -ArgumentList "--selftest", "`"$report`"" -Wait -PassThru
Get-Content $report -Encoding UTF8
if ($proc.ExitCode -ne 0) { Fail "самопроверка не прошла, пришли этот текст" }

Step "Архив"
$out = "dist-win\Taggo-$version-win64.zip"
Remove-Item $out -Force -ErrorAction SilentlyContinue
# Windows' own tar (bsdtar, Windows 10 1803+) writes zip paths with "/" as the zip standard says;
# Compress-Archive of PowerShell 5 writes "\", which some unpackers outside Windows trip over
$tar = Join-Path $env:SystemRoot "System32\tar.exe"
if (Test-Path $tar) {
    & $tar -a -c -f $out -C dist-win Taggo
    if ($LASTEXITCODE -ne 0) { Fail "tar не собрал архив" }
} else {
    Compress-Archive -Path "dist-win\Taggo" -DestinationPath $out -Force
}
Write-Host "Архив: $out"
}

Step "Установщик (Inno Setup)"
if (-not (Test-Path "dist-win\Taggo\Taggo.exe")) { Fail "нет dist-win\Taggo\Taggo.exe: сначала собери программу (без -InstallerOnly)" }

function Find-Iscc {
    foreach ($base in @(${env:ProgramFiles(x86)}, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA "Programs"))) {
        if (-not $base) { continue }
        foreach ($name in "Inno Setup 7", "Inno Setup 6") {
            $candidate = Join-Path $base "$name\ISCC.exe"
            if (Test-Path $candidate) { return $candidate }
        }
    }
    $command = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return $null
}

$iscc = Find-Iscc
if (-not $iscc) {
    Write-Host "Inno Setup не найден, ставлю через winget (Windows может спросить разрешение, жми «Да»)"
    & winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
    $iscc = Find-Iscc
}
if (-not $iscc) { Fail "не нашёл Inno Setup. Поставь сам: winget install -e --id JRSoftware.InnoSetup  (или с jrsoftware.org), потом запусти скрипт снова с -InstallerOnly" }
Write-Host $iscc

$root = (Get-Location).Path
& $iscc /Qp "/DAppVersion=$version" "/DAppDir=$root\dist-win\Taggo" "/DRoot=$root" "/DOutDir=$root\dist-win" "$root\tools\taggo.iss"
if ($LASTEXITCODE -ne 0) { Fail "Inno Setup не собрал установщик" }
$setup = "dist-win\Taggo-$version-setup.exe"
if (-not (Test-Path $setup)) { Fail "установщика $setup нет после сборки" }

Write-Host ""
Write-Host "ГОТОВО:" -ForegroundColor Green
Write-Host "  Установщик: $setup"
if (Test-Path "dist-win\Taggo-$version-win64.zip") { Write-Host "  Архив:      dist-win\Taggo-$version-win64.zip" }
Write-Host "  Программа:  dist-win\Taggo\Taggo.exe"
