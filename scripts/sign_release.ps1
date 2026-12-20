[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string[]]$Installer,
    [Parameter(Mandatory=$true)][string]$Thumbprint,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$SignTool,
    [string]$TimestampUrl = 'http://timestamp.digicert.com',
    [switch]$MachineStore
)
$ErrorActionPreference = 'Stop'
$fingerprint = $Thumbprint.Replace(' ', '')
if ($fingerprint -notmatch '^[0-9a-fA-F]{40}$') { throw '请输入代码签名证书的有效指纹。' }
$store = if ($MachineStore) { 'Cert:\LocalMachine\My' } else { 'Cert:\CurrentUser\My' }
$certificate = Get-Item -LiteralPath "$store\$fingerprint"
if (!$certificate.HasPrivateKey) { throw '证书没有可用私钥。' }
if ($certificate.NotAfter -le (Get-Date) -or $certificate.NotBefore -gt (Get-Date)) { throw '证书不在有效期内。' }
if (@($certificate.EnhancedKeyUsageList | Where-Object { $_.ObjectId.Value -eq '1.3.6.1.5.5.7.3.3' }).Count -eq 0) { throw '证书不具备代码签名用途。' }
if (!$SignTool) {
    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($command) { $SignTool = $command.Source }
    else {
        $SignTool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
}
if (!$SignTool -or !(Test-Path -LiteralPath $SignTool)) { throw '未找到 Windows SDK SignTool。' }
$sources = @($Installer | ForEach-Object { (Resolve-Path -LiteralPath $_).Path })
if (@($sources | ForEach-Object { Split-Path $_ -Leaf } | Select-Object -Unique).Count -ne $sources.Count) { throw '安装包文件名重复。' }
$destination = [IO.Path]::GetFullPath($OutputDirectory)
foreach ($source in $sources) {
    if ([IO.Path]::GetExtension($source) -ne '.exe') { throw '仅接受 exe 安装包。' }
    if (Test-Path -LiteralPath (Join-Path $destination (Split-Path $source -Leaf))) { throw '输出文件已存在，请选择新的输出目录。' }
}
New-Item -ItemType Directory -Path $destination -Force | Out-Null
$checksums = @()
foreach ($source in $sources) {
    $target = Join-Path $destination (Split-Path $source -Leaf)
    Copy-Item -LiteralPath $source -Destination $target
    $arguments = @('sign', '/s', 'My', '/sha1', $fingerprint, '/fd', 'SHA256', '/tr', $TimestampUrl, '/td', 'SHA256')
    if ($MachineStore) { $arguments += '/sm' }
    & $SignTool @arguments $target
    if ($LASTEXITCODE -ne 0) { throw "签名失败，禁止发布 $target" }
    & $SignTool verify /pa /all /v $target
    if ($LASTEXITCODE -ne 0) { throw "可信签名验证失败，禁止发布 $target" }
    $signature = Get-AuthenticodeSignature -LiteralPath $target
    if ($signature.Status -ne 'Valid' -or !$signature.TimeStamperCertificate -or $signature.SignerCertificate.Thumbprint -ne $certificate.Thumbprint) {
        throw "签名、签名者或时间戳验证失败，禁止发布 $target"
    }
    $checksums += (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLower() + '  ' + (Split-Path $target -Leaf)
}
$checksums | Set-Content -LiteralPath (Join-Path $destination 'SHA256SUMS.txt') -Encoding utf8
Write-Output "签名与验证完成，输出目录 $destination"
