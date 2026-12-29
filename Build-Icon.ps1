$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$frames=@()
foreach($size in @(16,24,32,48,64,128,256)){
    $bitmap=New-Object Drawing.Bitmap $size,$size
    $graphics=[Drawing.Graphics]::FromImage($bitmap)
    $graphics.Clear([Drawing.ColorTranslator]::FromHtml('#101821'))
    $graphics.TextRenderingHint=[Drawing.Text.TextRenderingHint]::AntiAliasGridFit
    $font=New-Object Drawing.Font 'Segoe UI',([single]($size*0.68)),([Drawing.FontStyle]::Bold),([Drawing.GraphicsUnit]::Pixel)
    $brush=New-Object Drawing.SolidBrush ([Drawing.ColorTranslator]::FromHtml('#63dfbe'))
    $format=New-Object Drawing.StringFormat
    $format.Alignment=[Drawing.StringAlignment]::Center;$format.LineAlignment=[Drawing.StringAlignment]::Center
    $graphics.DrawString('R',$font,$brush,([Drawing.RectangleF]::new(0,-$size*0.025,$size,$size)),$format)
    $stream=New-Object IO.MemoryStream
    $bitmap.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
    $frames+=,@{size=$size;bytes=$stream.ToArray()}
    $stream.Dispose();$format.Dispose();$brush.Dispose();$font.Dispose();$graphics.Dispose();$bitmap.Dispose()
}
$output=[IO.File]::Create((Join-Path $PSScriptRoot 'native\Remmie.ico'))
$writer=New-Object IO.BinaryWriter $output
$writer.Write([uint16]0);$writer.Write([uint16]1);$writer.Write([uint16]$frames.Count)
$offset=6+16*$frames.Count
foreach($frame in $frames){
    $dimension=if($frame.size -eq 256){0}else{$frame.size}
    $writer.Write([byte]$dimension);$writer.Write([byte]$dimension);$writer.Write([byte]0);$writer.Write([byte]0)
    $writer.Write([uint16]1);$writer.Write([uint16]32);$writer.Write([uint32]$frame.bytes.Length);$writer.Write([uint32]$offset)
    $offset+=$frame.bytes.Length
}
foreach($frame in $frames){$writer.Write([byte[]]$frame.bytes)}
$writer.Dispose();$output.Dispose()
