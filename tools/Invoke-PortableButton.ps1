param([Parameter(Mandatory)][int]$WindowProcessId, [Parameter(Mandatory)][string]$Caption)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$process=Get-Process -Id $WindowProcessId
$deadline=[DateTime]::UtcNow.AddSeconds(30)
do {
    $process.Refresh()
    if ($process.HasExited) { throw "Fieldwork exited with $($process.ExitCode)" }
    if ($process.MainWindowHandle -ne 0) {
        $root=[System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
        $byName=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::NameProperty,$Caption)
        $byType=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)
        $condition=[System.Windows.Automation.AndCondition]::new($byName,$byType)
        $button=$root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$condition)
        if ($null -ne $button -and $button.Current.IsEnabled) {
            $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            Write-Output "Invoked $Caption in Fieldwork"
            exit 0
        }
    }
    Start-Sleep -Milliseconds 150
} until ([DateTime]::UtcNow -gt $deadline)
throw "Button '$Caption' missing in '$($process.MainWindowTitle)'"

