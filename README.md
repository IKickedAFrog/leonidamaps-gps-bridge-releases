# Leonida Maps GPS Bridge

See your player on the live Leonida Maps website while you play. Download the package for the computer running the game and browser, extract the entire archive, and follow the instructions for your launcher.

[Download for Windows x64](https://github.com/IKickedAFrog/leonidamaps-gps-bridge-releases/releases/latest/download/LeonidaMapsGPS-Windows-x64.zip) · [Download for Linux x64](https://github.com/IKickedAFrog/leonidamaps-gps-bridge-releases/releases/latest/download/LeonidaMapsGPS-Linux-x64.tar.gz) · [Release notes and checksums](https://github.com/IKickedAFrog/leonidamaps-gps-bridge-releases/releases/latest)

## LarpCity 1.3.0

1. Close LarpCity and open **Leonida Maps GPS Bridge** from the extracted download.
2. Choose **Set up LarpCity GPS** or **GPS sources…**. Select the `mods` folder beside `bin/larp.exe` in the installation you play. If you need to create `mods`, select the folder containing `bin`.
3. Confirm the destination ends in `mods/leonida_gps.dll` and click **Install** or **Update**. Start LarpCity and load a save.
4. Click **Connect** in the bridge. Allow the browser to connect to this device if prompted. Move your character to see the blue dot move.

## VODKA 0.7.2

1. Close VODKA. In the extracted bridge folder, find `_internal/build/leonida_gps.dll`.
2. Copy that DLL into the `mods` folder beside the `vodka.exe` you normally launch. Create `mods` if needed. To update, replace the same DLL while VODKA is closed.
3. Open the extracted **Leonida Maps GPS Bridge** app and click **Connect**. The **Set up LarpCity GPS** button is for LarpCity.
4. Start VODKA, load a save and move your character. Allow the browser to connect to this device if prompted.

Both launchers use game title build 1.0.2.1. VODKA gameplay was confirmed on Linux with Proton. Native Windows VODKA gameplay still needs confirmation. The [illustrated setup guide](https://leonidamaps.net/gps-bridge/) has a Proton troubleshooting section if the bridge shows **Signal stale**.

## Source and contributions

Each release includes the corresponding GPLv3 source, build instructions, and SHA-256 checksums. For a Git checkout, invoke the adapter build with `bash build-adapter` on Linux. The [build guide](release/BUILD.md) lists prerequisites. The downloadable apps include their component licenses. Repository changes and official releases are maintained by the project. [Report a problem](https://leonidamaps.net/contact/).
