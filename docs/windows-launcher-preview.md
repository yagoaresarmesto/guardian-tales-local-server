# Windows launcher preview

Extract the complete Windows x64 ZIP into a writable folder and double-click **Launcher.exe**. Python, OpenSSL and the dashboard readers are included. Keep the emulator installation and your downloaded game files separate. The launcher writes its preview profile to **Player data**, next to **Application**.

**First use.** A new profile opens in **Setup**. Choose the downloaded Drive folder, or pick the content manifest and account ZIP individually. Unpack a Drive wrapper ZIP first. Keep the manifest next to its original ZIP parts. Leave room for the expanded content (approximately 10 GB) and temporary files. The importer verifies the manifest hashes and the save's companion checksums and SQLite integrity before installing. A prepared profile opens in **Play** on subsequent starts.

Before extraction, the launcher checks the ZIP parts, available disk space and Windows path lengths. It also tries creating and renaming a folder inside **Player data/local**. The progress bar shows the count for the current phase, including resource verification. If Windows blocks the final folder move, close anything using that folder and select **Setup → Retry installation**. You can close and reopen the launcher first. It keeps the verified pack and resumes the final move. If you also selected a save ZIP, keep it available until the account import finishes.

**Try the dashboard.** Select **Server only**, start the local session, then open the web panel. This profile uses separate host ports and can run alongside the regular installation. Close the preview or choose **Stop session** to stop its services. Each service writes its log under **Player data/logs**.

**Play on Windows.** Start a dedicated non-main MuMu Player 12 Android 12 instance. Select it from the list; use **Setup → Locate MuMu** for a custom installation path. If needed, use **Install APK files** to select the matching European Google Play 3.57.0/431 `.apks` archive directly, or select the base APK and its splits together. The launcher unpacks a single APK set temporarily and installs it in one operation. The game session needs the usual game ports free. Keep the game closed until the launcher reports ready. The existing [MuMu bridge](mumu-client.md) temporarily configures the selected instance and restores it on stop. **Restore MuMu** recovers an interrupted preview bridge. Keep the usual installation's bridge stopped during an emulator test.

**Return to the previous setup.** Stop the preview and open the usual checkout as before. Keep **Player data** if you want to retain play in the preview.

**Update the portable launcher.** Stop your local session, choose **Check for updates** at the bottom of the window and confirm the download. The launcher checks the published size and SHA-256 from GitHub, tests the new runtime and restarts into it. Continue to open the original **Launcher.exe**. The account, resources, certificates and selected instance stay in the same **Player data** folder. An interrupted download can be retried from the same button.

Each successful Windows packaging run on the experimental launcher branch publishes a numbered [Windows preview](https://github.com/yagoaresarmesto/guardian-tales-local-server/releases). Older previews without the button need a one-time migration: close the launcher, copy **Launcher.exe** and **Application** from a new Windows ZIP into its existing folder, and keep **Player data**.

## Verified on Windows with MuMu

On December 3, 2026, a tester imported the Drive pack and account into an empty launcher profile on an existing Windows installation. The launcher verified 15,941 resources and 43 references. In a new MuMu instance, the tester reached the lobby with the expected heroes and completed **Download All**.

After closing the game, launcher and emulator, the tester reopened the same instance and launcher. The instance was still selected, and the game returned to the lobby with the expected heroes. The account import and resource download were each needed only once.

## Building the preview

Use Windows x64 CPython 3.11+ with Tcl/Tk, Git for Windows (OpenSSL 3), and the .NET Framework C# compiler. In the build environment install the project's `panel-art`, `static-data`, `lobby-notice` and `hero-trials` extras, plus `packaging`. Run `python scripts/build_windows_launcher.py <new-output-folder>`. The output is a portable directory and a ZIP beside it. Windows and MuMu are the targets of this preview.
