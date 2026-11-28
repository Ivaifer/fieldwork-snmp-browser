param(
    [Parameter(Mandatory)][int]$WindowProcessId,
    [Parameter(Mandatory)][string]$Title,
    [Parameter(Mandatory)][string]$Caption,
    [string]$Oid,
    [string]$OidLabel
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$process=Get-Process -Id $WindowProcessId
$desktop=[System.Windows.Automation.AutomationElement]::RootElement
$scope=[System.Windows.Automation.TreeScope]
$element=[System.Windows.Automation.AutomationElement]
$control=[System.Windows.Automation.ControlType]
$byProcess=[System.Windows.Automation.PropertyCondition]::new($element::ProcessIdProperty,$WindowProcessId)
$byTitle=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,$Title)
function Find-Control($parent,$name,$type) {
    $byName=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,$name)
    $byType=[System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty,$type)
    $both=[System.Windows.Automation.AndCondition]::new($byName,$byType)
    return $parent.FindFirst($scope::Descendants,$both)
}
if ($Oid) {
    # Qt WindowShortcut requires an active window, even for PostMessage delivery.
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class FieldworkQaWindow {
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hwnd,uint msg,IntPtr key,IntPtr data);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hwnd,int command);
}
'@
    $hwnd=$process.MainWindowHandle
    if ($hwnd -eq 0) { throw 'Missing main window handle' }
    [void][FieldworkQaWindow]::ShowWindow($hwnd,5)
    [void][FieldworkQaWindow]::SetForegroundWindow($hwnd)
    $mainWindow=[System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    $mainInput=Find-Control $mainWindow $OidLabel $control::Edit
    if ($mainInput) { $mainInput.SetFocus() } else { $mainWindow.SetFocus() }
    Start-Sleep -Milliseconds 150
    [void][FieldworkQaWindow]::PostMessage($hwnd,0x100,[IntPtr]0x77,[IntPtr]0x420001)
    [void][FieldworkQaWindow]::PostMessage($hwnd,0x101,[IntPtr]0x77,[IntPtr](-1069416447))
}
$deadline=[DateTime]::UtcNow.AddSeconds(15)
do {
    foreach ($top in $desktop.FindAll($scope::Children,$byProcess)) {
        $dialog=if ($top.Current.Name -eq $Title) { $top } else { $top.FindFirst($scope::Descendants,$byTitle) }
        if (!$dialog) { continue }
        $button=Find-Control $dialog $Caption $control::Button
        if (!$button -or !$button.Current.IsEnabled) { continue }
        if ($Oid) {
            $inputBox=Find-Control $dialog $OidLabel $control::Edit
            if (!$inputBox) { continue }
            $inputBox.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($Oid)
        }
        $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        if (!$Oid) {
            $dialog.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        }
        Write-Output "Invoked $Caption in $Title"
        exit 0
    }
    Start-Sleep -Milliseconds 150
} until ([DateTime]::UtcNow -gt $deadline -or $process.HasExited)
throw "Could not invoke '$Caption' in '$Title'"

