# Read-only compatibility check. Never changes Windows security policy.
function Test-PfdmInstallationSecurity {
    $policyPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy'
    $state = $null
    try {
        $policy = Get-ItemProperty -LiteralPath $policyPath -ErrorAction Stop
        $state = $policy.VerifiedAndReputablePolicyState
    } catch [System.Management.Automation.ItemNotFoundException] {
        # This setting is absent on Windows versions without Smart App Control.
    } catch {
        Write-Warning ('Could not read Smart App Control status: ' + $_.Exception.Message + '. Setup will continue, but application compatibility is not confirmed.')
    }
    if ($null -ne $state -and [int]$state -eq 1) {
        throw @'
Smart App Control is On. This release contains an unsigned PFDMHeadset.exe and unsigned native Python modules used by Pillow, NumPy and PyAV. Windows can block the launcher and these modules; setup cannot deliver a working installation in this state.
This installer has not changed Windows security settings. Options: use a distribution whose launcher and native dependencies are signed and accepted by your Windows policy, or use a separate development/test Windows environment configured by its owner. A signed distribution requires a publisher certificate and is not provided by this release. Keep Smart App Control enabled on your main PC if you need its protection. Setup has stopped before downloads or installation changes.
'@
    }
    if ($null -ne $state -and [int]$state -eq 2) {
        Write-Warning 'Smart App Control is in Evaluation mode. If Windows later turns it On, it may block this unsigned launcher and its native Python modules. This installer does not change security settings.'
    }
}
