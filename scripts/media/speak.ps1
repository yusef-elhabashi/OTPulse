# Speaks text with a voice that is installed in Windows, offline, and saves it as a WAV file.
param([Parameter(Mandatory)][string]$TextFile, [Parameter(Mandatory)][string]$Output,
      [string]$Voice = 'Mark', [double]$Rate = 1.0)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$operation = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Operation($Call, $Type) {
    $task = $operation.MakeGenericMethod($Type).Invoke($null, @($Call)); $task.Wait(); $task.Result
}
$speaker = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$chosen = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices |
    Where-Object { $_.DisplayName -like "*$Voice*" } | Select-Object -First 1
if (-not $chosen) { throw "The voice $Voice is not installed." }
$speaker.Voice = $chosen
$body = [System.IO.File]::ReadAllText($TextFile, [System.Text.Encoding]::UTF8)
$ssml = '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US"><prosody rate="' +
    $Rate.ToString([cultureinfo]::InvariantCulture) + '">' + $body + '</prosody></speak>'
$stream = Wait-Operation ($speaker.SynthesizeSsmlToStreamAsync($ssml)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
$size = Wait-Operation ($reader.LoadAsync([uint32]$stream.Size)) ([uint32])
$bytes = New-Object byte[] $size
$reader.ReadBytes($bytes)
[System.IO.File]::WriteAllBytes($Output, $bytes)
$chosen.DisplayName
