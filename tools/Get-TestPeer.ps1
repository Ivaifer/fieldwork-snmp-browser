$ErrorActionPreference = 'Stop'
$target = Join-Path $PSScriptRoot '..\.tools'
New-Item -Type Directory -Force $target | Out-Null
Invoke-WebRequest 'https://repo.maven.apache.org/maven2/org/snmp4j/snmp4j/3.9.6/snmp4j-3.9.6.jar' -OutFile (Join-Path $target 'snmp4j-3.9.6.jar')
if ((Get-FileHash (Join-Path $target 'snmp4j-3.9.6.jar')).Hash -ne '9DA8CE9700330BE9C873ADFA8706AE31182423E17FF071FF2A0EC0D4BA72631C') {
    throw 'SNMP4J checksum mismatch.'
}

