#requires -Version 7.2
[CmdletBinding()]
param(
    [switch]$TestOnly,
    [switch]$Offline,
    [string]$KeyStore,
    [string]$KeyAlias,
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$BuildToolsVersion = '35.0.0'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-AlbumTool {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$(Split-Path -Leaf $Executable) failed with exit code $LASTEXITCODE."
    }
}

function Assert-AlbumInput {
    param([string]$File)
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "Missing required file: $File" }
}

function Get-AlbumDependency {
    param([string]$Name, [string]$Url, [string]$Sha256)
    $file = Join-Path $cache $Name
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        if ($Offline) { throw "Missing offline dependency: $file. See BUILD.md." }
        $download = Join-Path $work "$Name.part"
        Invoke-WebRequest -Uri $Url -OutFile $download -TimeoutSec 90
        if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $Sha256) {
            throw "Downloaded $Name failed SHA-256 verification."
        }
        Move-Item -LiteralPath $download -Destination $file
    }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Unexpected SHA-256 for $file. Replace it with the verified upstream file."
    }
    return $file
}

function New-AlbumTestCertificate {
    param([string]$Destination)
    # Only the public DER bytes of this short-lived fixture are exported.
    $key = [Security.Cryptography.ECDsa]::Create()
    try {
        $request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
            'CN=Local Protocol Test', $key, [Security.Cryptography.HashAlgorithmName]::SHA256)
        $now = [DateTimeOffset]::UtcNow
        $cert = $request.CreateSelfSigned($now.AddMinutes(-1), $now.AddHours(1))
        try { [IO.File]::WriteAllBytes($Destination, $cert.RawData) }
        finally { $cert.Dispose() }
    } finally { $key.Dispose() }
}

if (-not $IsWindows) { throw 'This script targets Windows. See BUILD.md.' }
if (-not $env:JAVA_HOME) { throw 'Set JAVA_HOME to a JDK 17 installation.' }
if (([bool]$KeyStore -ne [bool]$KeyAlias) -or ($TestOnly -and $KeyStore)) {
    throw 'Supply both -KeyStore and -KeyAlias only for a signed build.'
}
if ($KeyStore) {
    $KeyStore = (Resolve-Path -LiteralPath $KeyStore).ProviderPath
    Assert-AlbumInput $KeyStore
    $repo = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
    if ($KeyStore.StartsWith(($repo.TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Keep your signing key outside the source repository.'
    }
}
$jdk = Join-Path $env:JAVA_HOME 'bin'
$java = Join-Path $jdk 'java.exe'
$javac = Join-Path $jdk 'javac.exe'
$jar = Join-Path $jdk 'jar.exe'
Assert-AlbumInput $java
Assert-AlbumInput $javac
if (-not $TestOnly) {
    if (-not $env:ANDROID_SDK_ROOT) { throw 'Set ANDROID_SDK_ROOT to the Android SDK directory.' }
    $tools = Join-Path $env:ANDROID_SDK_ROOT "build-tools\$BuildToolsVersion"
    $api = Join-Path $env:ANDROID_SDK_ROOT 'platforms\android-35\android.jar'
    $aapt = Join-Path $tools 'aapt2.exe'
    $stubs = Join-Path $tools 'core-lambda-stubs.jar'
    $d8 = Join-Path $tools 'lib\d8.jar'
    $align = Join-Path $tools 'zipalign.exe'
    $signer = Join-Path $tools 'lib\apksigner.jar'
    foreach ($file in @($api, $aapt, $stubs, $d8, $align, $jar)) { Assert-AlbumInput $file }
    if ($KeyStore) { Assert-AlbumInput $signer }
    Assert-AlbumInput (Join-Path $PSScriptRoot 'assets\world.ne')
}

$buildRoot = Join-Path $PSScriptRoot '.build'
$cache = Join-Path $buildRoot 'cache'
$work = Join-Path $buildRoot ('run-' + [Guid]::NewGuid().ToString('N'))
$output = Join-Path $PSScriptRoot 'out'
$environment = @{}
foreach ($name in @('TEMP', 'TMP', 'ANDROID_USER_HOME', 'JAVA_TOOL_OPTIONS')) {
    $environment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

Push-Location -LiteralPath $PSScriptRoot
try {
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    New-Item -ItemType Directory -Path $work | Out-Null
    $env:TEMP = $work
    $env:TMP = $work
    $env:ANDROID_USER_HOME = $work
    $env:JAVA_TOOL_OPTIONS = ('"-Djava.io.tmpdir={0}" "-Duser.home={0}" -Dfile.encoding=UTF-8 -XX:-UsePerfData' -f $work)

    $zxing = Get-AlbumDependency 'core-3.5.3.jar' 'https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar' '8D8064C1636FDAEF7189DD9055C7D59950A8940A12F2293956446EC3C109FD82'
    $license = Get-AlbumDependency 'ZXing-LICENSE.txt' 'https://raw.githubusercontent.com/zxing/zxing/zxing-3.5.3/LICENSE' '3F62881F0566227A24B12E5A754CC79F39AAA94883038E95C94812E1F50AF42F'
    New-Item -ItemType Directory -Path "$work\tests" | Out-Null
    New-AlbumTestCertificate "$work\test.cer"
    Invoke-AlbumTool $javac @('-encoding', 'UTF-8', '-classpath', $zxing, '-d', "$work\tests",
        'src\Peer.java', 'src\VideoRanges.java', 'tests\ProtocolCheck.java')
    Invoke-AlbumTool $java @('-ea', '-cp', "$work\tests;$zxing",
        'local.shiguang.album.ProtocolCheck', "$work\test.cer")
    if ($TestOnly) { return }

    New-Item -ItemType Directory -Path "$work\generated", "$work\classes", "$work\dex", "$work\assets" | Out-Null
    # Restrict APK assets to the public basemap and its attribution.
    Copy-Item -LiteralPath 'assets\world.ne' -Destination "$work\assets"
    if (Test-Path -LiteralPath 'assets\MAP-SOURCES.txt' -PathType Leaf) {
        Copy-Item -LiteralPath 'assets\MAP-SOURCES.txt' -Destination "$work\assets"
    }
    Invoke-AlbumTool $aapt @('compile', '--dir', 'res', '-o', "$work\res.zip")
    # Give AAPT2 a relative platform JAR path, even for non-ASCII SDK directories.
    Push-Location -LiteralPath (Split-Path -LiteralPath $api)
    try {
        Invoke-AlbumTool $aapt @('link', '-I', 'android.jar', '-A', "$work\assets",
            '--manifest', "$PSScriptRoot\AndroidManifest.xml", '--java', "$work\generated",
            '-o', "$work\base.apk", "$work\res.zip")
    } finally { Pop-Location }

    $sources = @(Get-ChildItem -LiteralPath 'src', "$work\generated" -Recurse -File -Filter '*.java' |
        Sort-Object FullName | Select-Object -ExpandProperty FullName)
    Invoke-AlbumTool $javac (@('-encoding', 'UTF-8', '-source', '8', '-target', '8',
        '-bootclasspath', "$api;$stubs", '-classpath', $zxing, '-d', "$work\classes") + $sources)
    Invoke-AlbumTool $jar @('cf', "$work\compiled.jar", '-C', "$work\classes", '.')
    Invoke-AlbumTool $java @('-Xmx768m', '-cp', $d8, 'com.android.tools.r8.D8', '--min-api', '26',
        '--release', '--lib', $api, '--output', "$work\dex", "$work\compiled.jar", $zxing)
    Invoke-AlbumTool $jar @('u0f', "$work\base.apk", '-C', "$work\dex", 'classes.dex',
        '-C', $cache, (Split-Path -Leaf $license))
    Invoke-AlbumTool $align @('-f', '4', "$work\base.apk", "$work\aligned.apk")
    $result = "$work\aligned.apk"
    $name = 'album-unsigned.apk'
    if ($KeyStore) {
        # apksigner owns the interactive password prompt. No passphrase is stored.
        $result = "$work\signed.apk"
        $name = 'album-signed.apk'
        Invoke-AlbumTool $java @('-jar', $signer, 'sign', '--ks', $KeyStore,
            '--ks-key-alias', $KeyAlias, '--v4-signing-enabled', 'false',
            '--out', $result, "$work\aligned.apk")
        Invoke-AlbumTool $java @('-jar', $signer, 'verify', '--verbose', $result)
    }
    Invoke-AlbumTool $align @('-c', '4', $result)
    New-Item -ItemType Directory -Force -Path $output | Out-Null
    $dest = Join-Path $output $name
    Copy-Item -LiteralPath $result -Destination $dest -Force
    Get-FileHash -LiteralPath $dest -Algorithm SHA256
} finally {
    Pop-Location
    foreach ($name in $environment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $environment[$name], 'Process')
    }
    # Clean only the disposable run directory created above. Preserve the cache.
    if (Test-Path -LiteralPath $work -PathType Container) {
        $run = Get-Item -LiteralPath $work -Force
        if ($run.Parent.FullName -eq $buildRoot -and $run.Name -match '^run-[0-9a-f]{32}$' -and
            -not ($run.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $run.FullName -Recurse -Force
        }
    }
}
