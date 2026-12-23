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
  # Outdoors there is no internet. Windows then still starts it from another network it knows.
  $all = @(@($net) + @([Windows.Networking.Connectivity.NetworkInformation]::GetConnectionProfiles() |
    Sort-Object { "$($_.GetNetworkConnectivityLevel())" -eq 'None' }) | Where-Object { $_ })
  if ($env:RC_HOTSPOT_OFFLINE) { $all = @($all | Where-Object { "$($_.GetNetworkConnectivityLevel())" -ne 'InternetAccess' }) }
  if (-not $all) { 'NoInternet'; exit }
  $why = 'NoInternet'
  $asTask = [WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
  foreach ($p in @($all | Select-Object -First 4)) {
    try { $m = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($p) } catch { continue }
    if ("$($m.TetheringOperationalState)" -eq 'On') { 'On'; exit }
    $t = $asTask.MakeGenericMethod([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]).Invoke(
      $null, @($m.StartTetheringAsync()))
    if (-not $t.Wait(20000)) { 'Timeout'; exit }
    if ("$($t.Result.Status)" -eq 'Success') { 'On'; exit }
    $why = "$($t.Result.Status)"
  }
  $why
} catch { "Error: $($_.Exception.Message)" }
"""

_REASONS = {
    "NoInternet": "Windows wouldn't start the hotspot without internet. Join any WiFi first, for example your phone's hotspot.",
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


HOTSPOT_IP = "192.168.137.1"      # Windows always gives its hotspot this address


def car_should_move(car, hotspot_up, parked_for, since_last):
    """Is the car on a weak home WiFi while this laptop's own hotspot is right here? It picks the
    strongest network when it starts, but the hotspot may have come up after that."""
    return (car.get("state") == "live" and hotspot_up and not car.get("gear") and parked_for > 15
            and since_last > 300 and -127 < car.get("rssi", 0) < -66
            and not str(car.get("ip")).startswith("192.168.137."))
