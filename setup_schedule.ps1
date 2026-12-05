# 建立（或更新）兩個 Windows 排程工作：週一～週五 08:30 開盤前預測、17:45 盤後總結報告。
# 用法：在本資料夾開 PowerShell 執行  powershell -ExecutionPolicy Bypass -File .\setup_schedule.ps1
# 移除：Unregister-ScheduledTask -TaskName "併武_開盤前預測","併武_盤後總結報告" -Confirm:$false
# 只在你登入 Windows 時執行（不必存密碼）；電腦睡眠時會被喚醒，錯過時間會在開機後補跑。

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = "C:\Users\mikelee\AppData\Local\Programs\Python\Python39\python.exe"   # 和 start_dashboard.bat 用的同一個 Python
if (-not (Test-Path $python)) { $python = (Get-Command python).Source }

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
  -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$days = "Monday","Tuesday","Wednesday","Thursday","Friday"

$jobs = @(
  @{ Name = "併武_開盤前預測";   Time = "08:30"; Arg = "daily_report.py preopen" },
  @{ Name = "併武_盤後總結報告"; Time = "17:45"; Arg = "daily_report.py post" }
)
foreach ($j in $jobs) {
  $action  = New-ScheduledTaskAction -Execute $python -Argument $j.Arg -WorkingDirectory $dir
  $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $j.Time
  Register-ScheduledTask -TaskName $j.Name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "每日台股報告（$($j.Arg)），由 daily_report.py 產生" -Force | Out-Null
  Write-Host "已建立排程：$($j.Name)  每週一～五 $($j.Time)"
}
