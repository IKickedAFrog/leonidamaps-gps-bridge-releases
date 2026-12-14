# Build the Leonida Maps GPS Bridge

The bridge connects a single-player game to Leonida Maps in a browser on the same computer. The supported game title build is 1.0.2.1. The player packages target Windows x64 and Linux x64. See [the installation guide](release/START-HERE.txt) and [the website compatibility contract](release/PROTOCOL.md) in the source archive.

LarpCity 1.3.0 uses the built-in installer. VODKA 0.7.2 uses a manual installation in the mods folder beside vodka.exe, confirmed on Linux with Proton. The two sets of player instructions are in START-HERE.txt and the [GPS Bridge setup guide](https://leonidamaps.net/gps-bridge/).

The desktop bridge and game adapter in this archive are licensed under the GNU General Public License, version 3. See COPYING. The bridge installs one bundled mod, mods/leonida_gps.dll. Stock LarpCity loads it directly.

On Linux, install the MinGW-w64 x86-64 C compiler and run `./build-adapter`. For Windows packaging, copy the resulting `build/leonida_gps.dll` into the same relative folder on Windows. To run from source, install PyQt6 in Python 3.12 and run `python desktop.py`.

The release candidate builds the game mod with Debian 13's `gcc-mingw-w64-x86-64-win32`. Its game-tested DLL has SHA-256 `8849437cf217527f6119281a959c41d616c12e658aef5f4781f6283845c3832e`. You can check it with `sha256sum build/leonida_gps.dll`.

To make the Windows or Linux desktop package, install the versions in `release/requirements.txt` with pip. Linux also uses python-xlib 0.33 and the system XCB libraries. On Ubuntu install libegl1, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1 and libxcb-shape0. Run `python package-desktop.py` on the target platform. Distribute the entire resulting folder under `build/desktop`. The licenses folder in each binary package lists its runtime components, notices and upstream sources.

Start the extracted application and follow START-HERE.txt. The game and the hosted map are separate from this build.

## Verify a public GitHub release

For releases with an endorsement, use the GitHub CLI to verify a downloaded file. Set `TAG` to the exact tag from the official release page and substitute your archive name.

```sh
repo=IKickedAFrog/leonidamaps-gps-bridge-releases
gh attestation verify LeonidaMapsGPS-Linux-x64.tar.gz --repo "$repo" \
  --signer-workflow "$repo/.github/workflows/endorse-release.yml" \
  --source-ref "refs/tags/$TAG" --deny-self-hosted-runners \
  --predicate-type https://leonidamaps.net/attestations/gps-bridge-release/v1
```

The endorsement confirms that the downloaded file matches an archive approved for this tag. Authenticating the process connected to a browser requires separate runtime evidence.

For maintainers, copy the reviewed SHA256SUMS from the tested build to `release/<tag>/SHA256SUMS` in the clean public repository and commit it before tagging. Keep the manifest outside the corresponding source ZIP so its digest can be computed first. Tags use a version such as `v0.1.0` or `v0.1.0-rc.1`. Attach the three tested archives to the draft release before publishing. Publishing starts the signing job. Confirm that the job succeeded before announcing the release. The private build workflow can continue to run without signing permissions.
