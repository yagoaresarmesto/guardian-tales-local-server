# Windows launcher

Extract the complete Windows x64 ZIP into a writable folder and double-click **Launcher.exe**. Python, OpenSSL and the dashboard readers are included. Keep the emulator installation and your downloaded game files separate. The launcher stores your profile in **Player data**, next to **Application**.

**First use.** A new profile opens in **Setup**. Choose the downloaded Drive folder, or pick the content manifest and account ZIP individually. Unpack a Drive wrapper ZIP first. Keep the manifest next to its original ZIP parts. Leave room for the expanded content (approximately 10 GB) and temporary files. The importer verifies the manifest hashes and the save's companion checksums and SQLite integrity before installing. Once both are ready, the launcher switches to **Play** and opens there on subsequent starts. Both views use the same dark interface.

Before extraction, the launcher checks the ZIP parts, available disk space and Windows path lengths. It also tries creating and renaming a folder inside **Player data/local**. The progress bar shows the count for the current phase, including resource verification. If Windows blocks the final folder move, close anything using that folder and select **Setup → Retry installation**. You can close and reopen the launcher first. It keeps the verified pack and resumes the final move. If you also selected a save ZIP, keep it available until the account import finishes.

**Try the dashboard.** Select **Server only**, start the local session, then open the web panel. This profile uses separate host ports and can run alongside the regular installation. Close the launcher or choose **Stop session** to stop its services. Each service writes its log under **Player data/logs**.

In **Setup**, the **Game files** row shows the current phase, resource count and any installation retry. When the importer checks the save, progress moves to **Local account**. In **Play**, click the large destination name to switch instances. The primary button changes from **Play** to **Open web panel** once the session is running. Session messages appear below the destination. The footer shows the installed version, update check and data folder.

Use the **Play** and **Setup** controls in the header to switch views. The highlighted control marks the current view. Keyboard users can move focus with **Tab** and activate a focused button with **Space**.

**Play on Windows.** Start a dedicated non-main MuMu Player 12 Android 12 instance and leave it at the Android home screen. Select it from the list. If needed, use **Install APK files** to select the matching European Google Play 3.57.0/431 `.apks` archive directly, or select the base APK and its splits together. Choose **Play** to start the local services and open Guardian Tales on that instance once the connection is ready. The game session needs the usual game ports free. The [MuMu bridge](mumu-client.md) temporarily configures the selected instance and restores it on stop.

On startup and when you choose **Refresh MuMu**, the launcher looks for `nx_main/mumu-cli.exe` under both `%ProgramFiles%/Netease/MuMuPlayerGlobal-12.0` and `%ProgramFiles%/Netease/MuMuPlayer`, in that order. A working path saved through **Setup → Locate MuMu** takes priority.

**If Play fails.** The launcher shows which step failed and an action beside the message. Start an offline instance in MuMu, then choose **Refresh MuMu**. For a service failure, **Open log** opens that service's log. Use **Restore MuMu** if an interrupted session needs recovery. If only the Android app failed to open, **Retry opening game** uses the running session.

**Return to a source checkout.** Stop the launcher and open the usual checkout. Keep **Player data** to use the same portable profile later.

**Update the portable launcher.** Stop your local session, choose **Check for updates** at the bottom of the window and confirm the download. The launcher checks the published size and SHA-256 from GitHub, tests the new runtime and restarts into it. Continue to open the original **Launcher.exe**. The account, resources, certificates and selected instance stay in the same **Player data** folder. An interrupted download can be retried from the same button.

**If an older launcher reports `CERTIFICATE_VERIFY_FAILED` during an update.** Download the [latest Windows ZIP](https://github.com/yagoaresarmesto/guardian-tales-local-server/releases/latest/download/Guardian-Tales-Launcher-Windows-x64.zip) in your browser and extract it to a new folder. Stop the session and close the old launcher. Copy its **Player data** folder next to the new **Launcher.exe**, then open that executable. Copying just the profile keeps your progress and starts the freshly downloaded runtime. The updated launcher uses the system trust store plus the public certificate authorities bundled with certifi for GitHub release checks and downloads.

**Launcher icon on older installations.** Checking for updates also updates the window icon. If the original **Launcher.exe** still shows the old icon in File Explorer, close the launcher and copy just **Launcher.exe** from the new ZIP over the original file.

**Updating a preview.** Build 10 can install version 1.0 using **Check for updates**. Its confirmation shows the internal build number. After restarting, the footer shows the public version. For older previews that lack the button, close the launcher and copy **Launcher.exe** and **Application** from the new ZIP into the existing folder. Keep **Player data**.

## Verified on Windows with MuMu

On December 3, 2026, a tester imported the Drive pack and account into an empty launcher profile on an existing Windows installation. The launcher verified 15,941 resources and 43 references. In a new MuMu instance, the tester reached the lobby with the expected heroes and completed **Download All**.

After closing the game, launcher and emulator, the tester reopened the same instance and launcher. The instance was still selected, and the game returned to the lobby with the expected heroes. The account import and resource download were each needed only once.

The one-click launch was also checked in a running dedicated MuMu instance using a temporary profile. Android reported Guardian Tales as the foreground activity after the local session became ready. An offline instance was checked separately in the launcher UI.

## Building and publishing

Use Windows x64 CPython 3.11+ with Tcl/Tk, Git for Windows (OpenSSL 3), the .NET Framework C# compiler and the Visual Studio C++ x64 build tools. The packager locates Microsoft's x64 redistributable CRT with `vswhere`. For a custom build environment, pass its `x64/Microsoft.VC*.CRT` directory with `--vc-crt-dir`. The launcher includes the C++ DLLs used for web panel textures beside its Python executable.

In the build environment install the project's `panel-art`, `static-data`, `lobby-notice` and `hero-trials` extras, plus `packaging` and `certifi`. Run `python scripts/build_windows_launcher.py <new-output-folder>`. The output is a portable directory and a ZIP beside it.

To publish a Windows update, open the [Windows launcher workflow](https://github.com/yagoaresarmesto/guardian-tales-local-server/actions/workflows/windows-launcher.yml), select **Run workflow**, choose **main** and enter a new version such as `1.1` or `1.0.1`. The workflow packages the launcher and backend at that commit, checks the Windows runtime and publishes the ZIP to [Releases](https://github.com/yagoaresarmesto/guardian-tales-local-server/releases). This also delivers changes confined to the backend or web panel. Ordinary pushes run the project tests. Pull requests affecting the launcher or its packaging also build a test ZIP.

For a correction that keeps the current public version, enter that exact version and select **Publish a new build of the same public version**. The higher internal build number lets existing installations receive the correction through **Check for updates**.
