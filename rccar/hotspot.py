"""Windows' own Mobile hotspot, switched on from the app (Settings > Connection)."""

import subprocess
import sys

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]
  $null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]
  $net = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
  if (-not $net) { 'NoInternet'; exit }
  $m = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($net)
  if ("$($m.TetheringOperationalState)" -eq 'On') { 'On'; exit }
  $asTask = [WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
  $t = $asTask.MakeGenericMethod([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]).Invoke(
    $null, @($m.StartTetheringAsync()))
  if (-not $t.Wait(20000)) { 'Timeout'; exit }
  if ("$($t.Result.Status)" -eq 'Success') { 'On' } else { "$($t.Result.Status)" }
} catch { "Error: $($_.Exception.Message)" }
"""

_REASONS = {
    "NoInternet": "Windows only starts its hotspot when the laptop is online. Connect the laptop to the internet.",
    "WiFiDeviceOff": "The laptop's WiFi is off. Turn it on so the hotspot can start.",
    "Timeout": "The laptop's hotspot is slow to start. Trying again…",
}


def ensure_on():
    """Start the hotspot if it's off. Returns "" when it's on, else what's wrong in plain words."""
    if sys.platform != "win32":
        return "The automatic hotspot only works on Windows."
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
                             capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = "Timeout"
    if out == "On":
        return ""
    return _REASONS.get(out, "The laptop's hotspot didn't start. Turn it on in Windows Settings, Mobile hotspot.")
