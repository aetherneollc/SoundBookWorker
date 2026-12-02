param(
    [string]$OutputPath = "output/pixel-story-sample.avi",
    [string]$GodotPath = "",
    [ValidateSet("Godot", "Frames")]
    [string]$Mode = "Godot"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $GodotPath) {
    $godotCommand = Get-Command godot -ErrorAction Stop
    $GodotPath = $godotCommand.Source
}
if (-not (Test-Path -LiteralPath $GodotPath -PathType Leaf)) {
    throw "Godot executable not found: $GodotPath"
}

$stage = Get-Content -LiteralPath (Join-Path $projectRoot "pixel_stage.json") -Raw | ConvertFrom-Json
if ($stage.renderer -ne "godot_pixel" -or $stage.fps -ne 24 -or $stage.total_frames -ne 240) {
    throw "pixel_stage.json does not match the 240-frame, 24-fps sample contract"
}
if ($stage.shots.Count -ne 3 -or $stage.shots[-1].end_frame -ne $stage.total_frames) {
    throw "pixel_stage.json must contain three contiguous shots covering the complete clip"
}

$outputFile = if ([IO.Path]::IsPathRooted($OutputPath)) { $OutputPath } else { Join-Path $projectRoot $OutputPath }
$outputDirectory = Split-Path -Parent $outputFile
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null

if ($Mode -eq "Frames") {
    $pythonCommand = Get-Command python -ErrorAction Stop
    $frameDirectory = Join-Path $outputDirectory "frames"
    & $pythonCommand.Source (Join-Path $projectRoot "render_frames.py") --output $frameDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Offline PNG sequence generation failed with exit code $LASTEXITCODE"
    }
    Get-ChildItem -LiteralPath $frameDirectory -Filter "frame_*.png" | Measure-Object | Select-Object Count
    Get-Item -LiteralPath (Join-Path $outputDirectory "contact-sheet.png") | Select-Object FullName, Length
    return
}

$outputFile = [IO.Path]::ChangeExtension($outputFile, ".avi")

Push-Location $projectRoot
try {
    $godotUserRoot = Join-Path ([IO.Path]::GetTempPath()) "godot-pixel-user"
    New-Item -ItemType Directory -Force -Path $godotUserRoot | Out-Null
    $env:APPDATA = Join-Path $godotUserRoot "Roaming"
    $env:LOCALAPPDATA = Join-Path $godotUserRoot "Local"
    New-Item -ItemType Directory -Force -Path $env:APPDATA, $env:LOCALAPPDATA | Out-Null
    $godotLog = Join-Path $outputDirectory "godot-pixel.log"
    & $GodotPath --path $projectRoot --log-file $godotLog --write-movie $outputFile --fixed-fps 24 --quit-after 241
    $renderExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
if (-not (Test-Path -LiteralPath $outputFile -PathType Leaf)) {
    $diagnostics = Get-Content -LiteralPath $godotLog -Raw -ErrorAction SilentlyContinue
    throw "Godot movie render produced no output (exit code: $renderExitCode). Log: $godotLog. Run with -Mode Frames for the offline preview. $diagnostics"
}
Get-Item -LiteralPath $outputFile | Select-Object FullName, Length
