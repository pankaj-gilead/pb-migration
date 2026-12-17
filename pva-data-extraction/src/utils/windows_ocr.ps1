# Batch OCR using the OCR engine built into Windows 10/11 (Windows.Media.Ocr).
# Adapted from rajneesh-gilead/ocr extractors/windows_ocr.ps1.
#
# Input  (stdin, binary, little-endian): int32 image count, then for each image
#        int32 byte length + PNG bytes. Images are never written to disk.
# Output (stdout, UTF-8): JSON array of recognized text, one string per image.
# Runs entirely on this computer; nothing is sent to any external service.

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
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

$reader = New-Object System.IO.BinaryReader([Console]::OpenStandardInput())
$count = $reader.ReadInt32()
$texts = New-Object System.Collections.Generic.List[string]

for ($index = 0; $index -lt $count; $index++) {
    $length = $reader.ReadInt32()
    $bytes = $reader.ReadBytes($length)
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
    try {
        $writer.WriteBytes($bytes)
        $null = Wait-Operation ($writer.StoreAsync()) ([uint32])
        $null = $writer.DetachStream()
        $stream.Seek(0)
        $decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $texts.Add((($result.Lines | ForEach-Object { $_.Text }) -join "`n"))
        }
        finally {
            $bitmap.Dispose()
        }
    }
    finally {
        $writer.Dispose()
        $stream.Dispose()
    }
}

[Console]::Out.Write((ConvertTo-Json -InputObject @($texts.ToArray()) -Compress))
