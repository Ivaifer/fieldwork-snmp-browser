param([Parameter(Mandatory)][int]$WindowProcessId)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$element=[System.Windows.Automation.AutomationElement]
$scope=[System.Windows.Automation.TreeScope]
$desktop=$element::RootElement
$processCondition=[System.Windows.Automation.PropertyCondition]::new($element::ProcessIdProperty,$WindowProcessId)
$deadline=[DateTime]::UtcNow.AddSeconds(15)
do {
    foreach ($top in $desktop.FindAll($scope::Children,$processCondition)) {
        $dialog=$top
        if ($top.Current.Name -ne 'Управление MIB') {
            $title=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,'Управление MIB')
            $dialog=$top.FindFirst($scope::Descendants,$title)
            if (!$dialog) { continue }
        }
        $name=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,'Поиск модуля или файла…')
        $edit=$dialog.FindFirst($scope::Descendants,$name)
        if (!$edit) { continue }
        $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('SNMP-USER-BASED-SM-MIB')
        Start-Sleep -Milliseconds 300
        $moduleName=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,'SNMP-USER-BASED-SM-MIB')
        $loadedName=[System.Windows.Automation.PropertyCondition]::new($element::NameProperty,'Встроенный · загружен')
        $module=$dialog.FindFirst($scope::Descendants,$moduleName)
        $loaded=$dialog.FindFirst($scope::Descendants,$loadedName)
        if (!$module -or !$loaded) { throw 'The packaged library did not expose the loaded USM module.' }
        $dialog.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        Write-Output 'PASS: packaged MIB Manager, Russian filter, loaded SNMP-USER-BASED-SM-MIB.'
        exit 0
    }
    Start-Sleep -Milliseconds 150
} until ([DateTime]::UtcNow -gt $deadline)
throw 'The packaged MIB Manager search control was not found.'
