param([Parameter(Mandatory = $true)][string]$ScriptPath)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
[void][Windows.Media.SpeechSynthesis.SpeechSynthesisStream, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]

$convert = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq "AsTask" -and $_.IsGenericMethodDefinition -and
    $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1
} | Select-Object -First 1
$convert = $convert.MakeGenericMethod([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$available = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices
$voices = @{}
foreach ($name in @("Huihui", "Kangkang", "Yaoyao")) {
    $match = $available | Where-Object { $_.DisplayName -match $name } | Select-Object -First 1
    if ($match) { $voices[$name] = $match }
}
$lines = Get-Content -LiteralPath $ScriptPath -Raw -Encoding UTF8 | ConvertFrom-Json
$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
try {
    foreach ($line in $lines) {
        if (-not $voices.ContainsKey($line.voice)) { throw "Missing Windows voice: $($line.voice)" }
        $synth.Voice = $voices[$line.voice]
        $task = $convert.Invoke($null, @($synth.SynthesizeTextToStreamAsync($line.text)))
        $task.GetAwaiter().GetResult() | Out-Null
        $speech = $task.Result
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($speech)
        try {
            $file = [System.IO.File]::Create($line.path)
            try { $stream.CopyTo($file) } finally { $file.Dispose() }
        } finally {
            $stream.Dispose()
            $speech.Dispose()
        }
    }
} finally {
    $synth.Dispose()
}
