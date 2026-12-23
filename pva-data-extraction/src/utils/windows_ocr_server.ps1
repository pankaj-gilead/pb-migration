$ErrorActionPreference = 'Stop'
# Persistent variant of windows_ocr.ps1: same engine and recognition, but the
# process stays alive and handles many images, avoiding PowerShell start-up
# per page. Protocol over stdin/stdout (little-endian):
#   request:  int32 length, then PNG bytes (length 0 = exit)
#   response: byte status (0 ok, 1 error), int32 length, then UTF-8 text
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1

function Wait-Operation($operation, [type]$resultType) {
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    throw 'Windows OCR has no usable recognition language. Install an OCR language in Windows settings.'
}

$utf8 = New-Object System.Text.UTF8Encoding($false)
$reader = New-Object System.IO.BinaryReader([Console]::OpenStandardInput())
$output = New-Object System.IO.BinaryWriter([Console]::OpenStandardOutput())

function Send-Response([byte]$status, [string]$text) {
    $bytes = $utf8.GetBytes($text)
    $output.Write($status)
    $output.Write([int32]$bytes.Length)
    $output.Write($bytes)
    $output.Flush()
}

while ($true) {
    try { $length = $reader.ReadInt32() } catch { break }
    if ($length -le 0) { break }
    $imageBytes = $reader.ReadBytes($length)
    $stream = $null; $writer = $null; $bitmap = $null
    try {
        $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
        $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
        $writer.WriteBytes($imageBytes)
        $null = Wait-Operation ($writer.StoreAsync()) ([uint32])
        $null = $writer.DetachStream()
        $stream.Seek(0)
        $decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        Send-Response 0 (($result.Lines | ForEach-Object { $_.Text }) -join "`n")
    } catch {
        Send-Response 1 ($_.Exception.Message)
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        if ($writer) { $writer.Dispose() }
        if ($stream) { $stream.Dispose() }
    }
}
