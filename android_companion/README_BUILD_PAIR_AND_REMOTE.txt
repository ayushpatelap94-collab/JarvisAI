JARVIS PHONE COMPANION V17.2.0-dev - BUILD, PAIR, AUTO-CONNECT, REMOTE USE
============================================================================

BUILD ID
--------
v17.2-autoconnect-reliability-20260923

WHAT YOU NEED
-------------
- Android Studio / Android SDK 35 for building.
- Java 17-compatible Android Gradle toolchain (project settings are unchanged).
- Tailscale/private networking is still the recommended remote transport.
- NEVER expose TCP 8765 directly to the public Internet.

BUILD APK
---------
1. Open this android_companion folder in Android Studio.
2. Let Gradle/SDK sync.
3. Build -> Build App Bundle(s) / APK(s) -> Build APK(s).
4. Install the newly built V17.2.0-dev APK on your own phone.
5. In the companion diagnostics, verify app version/build/device/APK hash.

DESKTOP STARTUP
---------------
Both normal Jarvis and the deterministic text console now start the desktop
phone bridge automatically. Normally you do NOT type `start phone bridge`.

FIRST PAIRING - MANUAL ON PURPOSE
---------------------------------
Initial pairing is never bypassed.

Laptop:
  python -m src.text_console
  phone pairing code

Phone:
- Laptop address: LAN IP when local, preferably the laptop Tailscale IP for a
  stable remote/private address.
- Port: 8765
- Phone name: e.g. Vivo / Realme
- Enter the fresh 6-digit pairing code.
- Tap SAVE + CONNECT / PAIR once.

The long-lived token is stored in Android Keystore-backed encrypted storage and
the desktop stores its pairing secret using Windows DPAPI. Reconnect uses a
fresh nonce + HMAC challenge.

AFTER FIRST SUCCESSFUL PAIRING - AUTOMATIC
------------------------------------------
- Starting Jarvis automatically starts the desktop bridge.
- Opening the Android app automatically starts/reuses the paired bridge.
- The connected-device foreground service uses START_STICKY.
- BOOT_COMPLETED / MY_PACKAGE_REPLACED can restart the bridge for an already
  paired/configured phone where Android/OEM policy permits it.
- Runtime network callbacks wake reconnect immediately when connectivity returns.
- Retry states use bounded exponential backoff: 2s -> 4s -> 8s -> 16s -> 30s.
- Heartbeat ACKs detect stale/half-open sockets instead of showing stale CONNECTED.
- Reliable notification/SMS/call events remain queued and resume after reconnect.

CONNECTION STATES
-----------------
OFFLINE         Service/configuration unavailable or intentionally stopped.
CONNECTING      Opening the configured private/LAN socket.
AUTHENTICATING  Performing pairing or saved-token HMAC authentication.
CONNECTED       Live authenticated socket + heartbeat path.
RETRYING        Link/network failed; bounded automatic retry is active.

The companion and desktop record last successful connection, retry count, last
error, heartbeat information, versions/build identity and Android/APK identity.

ANDROID LIMITATIONS - REPORTED, NOT BYPASSED
---------------------------------------------
Android force-stop, OEM background restrictions, missing permissions, battery
optimization policy, or OS foreground-service policy can prevent automatic
background startup/recovery. Jarvis must report that condition rather than claim
CONNECTED. The app includes a BATTERY / BACKGROUND SETTINGS shortcut and shows
whether battery optimization is currently ignored for the companion.

Camera Remote Mode is NOT boot-started and still requires the owner to start it.
Screen Share is NOT boot-started and still requires MediaProjection consent each
session. No hidden API or policy bypass is used.

PHONE CONTROL VERIFICATION
--------------------------
V17.2 uses read-after-write. Android returns actual state after supported writes;
desktop Jarvis compares requested vs actual and reports VERIFIED only when the
readback agrees. A mismatch becomes FAILED/PARTIAL/UNKNOWN with diagnostics.

Media/ring/alarm volume responses include stream name, requested percentage,
previous percentage, actual percentage, stream min/max/current/raw target and
fixed-volume policy so OEM/device behavior can be diagnosed.

OWNER-AUTHORIZED CONTROL ACCESS
-------------------------------
ALLOW SYSTEM CONTROL: brightness/auto-brightness/rotation/screen timeout.
ALLOW DND / RINGER CONTROL: DND/ringer changes where Android requires access.
ENABLE REMOTE LOCK: optional device-admin force-lock only.

NOTIFICATION RELAY
------------------
Enable OPEN NOTIFICATION ACCESS manually. It remains revocable at any time.

SMS / CALLS
-----------
SMS sending is confirmation-protected on desktop. Call-state/accept support uses
normal Android permissions. General cellular call-audio routing to laptop is not
implemented; reject can require default-dialer privileges and remains unsupported
when Android denies it.

CAMERA REMOTE MODE
------------------
Owner starts it visibly on the phone. A foreground notification remains visible.
Laptop can then open/capture the remote camera. Stop it when finished.

SCREEN SHARE
------------
Owner must approve Android's screen-capture consent each session. This is not
silently restored after reboot.

REMOTE USE WITH TAILSCALE
-------------------------
Use the laptop's Tailscale IP as the saved Laptop address whenever possible.
That address is normally stable across Wi-Fi/mobile-network changes and avoids
router port forwarding. The Jarvis application HMAC is authentication, but the
private VPN transport remains the Internet exposure boundary.

NEVER port-forward TCP 8765 to the public Internet.

REAL-DEVICE AUDIT REMAINS REQUIRED
----------------------------------
SAFE structural/regression tests do not replace testing on the actual Vivo and
Realme devices. Do not mark V17.2 stable until the real-device matrix is complete.
