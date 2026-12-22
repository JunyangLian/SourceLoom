# Windows publishing helper. Only verified installer bytes enter the same-origin package.
param([string]$Installer, [switch]$StatsOnly)
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'public'
$out = Join-Path $PSScriptRoot 'dist'
$filename = 'SourceLoom_0.12.0_x64-setup.exe'
$sha = 'aa5121dce1505ee7b35b923dc005be4db3994dbbeb8d8a832ab364ed61b9e858'
New-Item -ItemType Directory -Path $out -Force | Out-Null
$statsFiles = @('index.html','stats.js','admin/index.php','admin/panel.css','admin/event.php','admin/common.php','admin/cli.php')
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Export-StatsPatch {
    $temp = Join-Path $out ([guid]::NewGuid().ToString()+'.zip')
    $zip = [IO.Compression.ZipFile]::Open($temp,'Create')
    try {
        foreach ($file in $statsFiles) {
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,(Join-Path $source $file),"SourceLoom/$file") | Out-Null
        }
    } finally { $zip.Dispose() }
    $path = Join-Path $out 'SourceLoom-Stats-Update.zip'
    Move-Item -LiteralPath $temp -Destination $path -Force
    Get-Item -LiteralPath $path | Select-Object FullName,Length
}
Export-StatsPatch
if ($StatsOnly) { return }
function Export-WebsiteArchive($target, $dir) {
    $path = Join-Path $out $target
    $files = $statsFiles + @('site.css','site.js') + @(Get-ChildItem (Join-Path $source 'assets') -File | Where-Object Extension -ne '.exe' | ForEach-Object { "assets/$($_.Name)" })
    $files += "assets/$filename"
    & tar.exe -a -cf $path -C $dir @files
    if ($LASTEXITCODE -ne 0) { throw "Cannot create $target" }
    Get-Item -LiteralPath $path | Select-Object FullName, Length
}
$local = Join-Path $source "assets/$filename"
if (!$Installer) { $Installer=$local }
if (!(Test-Path -LiteralPath $Installer -PathType Leaf)) { throw "Supply -Installer with the path to $filename" }
if ((Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash -ne $sha) {
    throw 'Installer SHA256 is different from v0.12.0 on GitHub Releases.'
}
$mirror=Join-Path $out 'server'
$assets=Join-Path $mirror 'assets'
New-Item -ItemType Directory -Path $assets -Force | Out-Null
if ((Resolve-Path -LiteralPath $Installer).Path -ne $local) { Copy-Item -LiteralPath $Installer -Destination $local -Force }
Get-ChildItem (Join-Path $source 'assets') -File | Where-Object Extension -ne '.exe' | Copy-Item -Destination $assets -Force
Copy-Item -LiteralPath (Join-Path $source site.js),(Join-Path $source site.css) -Destination $mirror -Force
$serverFile=Join-Path $assets $filename
if (!(Test-Path $serverFile) -or (Get-FileHash $serverFile).Hash -ne $sha) {
    Copy-Item -LiteralPath $local -Destination $serverFile -Force
}
$html=[IO.File]::ReadAllText((Join-Path $source index.html))
if (!$html.Contains("./assets/$filename") -or !$html.Contains($sha)) { throw 'Check download paths before packaging.' }
Copy-Item -LiteralPath (Join-Path $source index.html) -Destination $mirror -Force
New-Item -ItemType Directory -Path (Join-Path $mirror admin) -Force | Out-Null
foreach ($file in $statsFiles) {
    Copy-Item -LiteralPath (Join-Path $source $file) -Destination (Join-Path $mirror $file) -Force
}
Export-WebsiteArchive 'SourceLoom-Web-Aliyun.zip' $mirror
# The panel can unpack this archive at the parent site's root without touching its homepage.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$folderZip=Join-Path $out 'SourceLoom.zip'
$newZip=Join-Path $out ([guid]::NewGuid().ToString()+'.zip')
$archive=[IO.Compression.ZipFile]::Open($newZip,'Create')
try {
    $items=$statsFiles + @('site.css','site.js') + @(Get-ChildItem (Join-Path $source 'assets') -File | Where-Object { $_.Extension -ne '.exe' -or $_.Name -eq $filename } | ForEach-Object { "assets/$($_.Name)" })
    foreach ($item in $items) {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,(Join-Path $mirror $item),"SourceLoom/$item",[IO.Compression.CompressionLevel]::NoCompression) | Out-Null
    }
} finally { $archive.Dispose() }
Move-Item -LiteralPath $newZip -Destination $folderZip -Force
