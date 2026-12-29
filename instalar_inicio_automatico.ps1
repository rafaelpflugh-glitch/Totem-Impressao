# Faz o PrintFácil iniciar junto com o Windows, sem ninguém precisar entrar na conta.
# Execute UMA vez no computador do totem: botão direito > Executar com o PowerShell (como Administrador).
# Para desfazer: Unregister-ScheduledTask -TaskName PrintFacil
#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
$pasta  = $PSScriptRoot
$python = Join-Path $pasta "venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Abra o iniciar_totem.bat uma vez antes, para instalar as dependências." }

$acao     = New-ScheduledTaskAction -Execute $python -Argument "supervisor.py" -WorkingDirectory $pasta
$gatilho  = New-ScheduledTaskTrigger -AtStartup
$conta    = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
$opcoes   = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
              -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
              -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "PrintFacil" -Action $acao -Trigger $gatilho -Principal $conta -Settings $opcoes -Force | Out-Null

# Na tomada, o computador do totem não pode dormir
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

Start-ScheduledTask -TaskName "PrintFacil"
Write-Host "Pronto: o PrintFácil inicia com o Windows e se recupera sozinho."
Write-Host "Na BIOS, ative 'Restore on AC Power Loss' para ligar sozinho depois de queda de energia."
