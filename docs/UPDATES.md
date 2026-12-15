# Updates and release signatures

SolidSeas Viewer can tell you when a newer version is out and, for a copy the
installer put on the PC, install it. The Extensions page downloads extension
packages the same way. This page says what is checked, what is sent, how to
check a release yourself and how an administrator turns it all off. The user
guide's [viewer page](guide/viewer.md#check-for-updates) shows the menus.
SolidSeas Viewer Lite has none of it ([below](#solidseas-viewer-lite)).

## What the viewer does

- **Help > Check for Updates...** asks GitHub for the latest release of
  SolidSeasOrg/Solidseas and says what it found: a newer version, that yours is
  the newest, or why it could not tell.
- **The daily check.** Once a day at most, shortly after the viewer opens, the
  same question is asked in the background. It never holds up the window and
  says nothing when GitHub cannot be reached. Settings > General, Check for
  updates once a day, turns it off; it is on until you change it. The time of
  the last check is kept in the `[Updates]` section of `Viewer.ini`.
- **When a newer version is out**, the status bar says "Update available" with
  its version. That opens the Update Available window: the release's notes,
  Release Page, and Install.
- **Install** is offered only for a copy the installer put there (the
  uninstaller sits beside `SolidSeasViewer.exe`). A copy of the single-file
  `SolidSeasViewer.exe` is offered its release page instead, and a source
  checkout is told a newer version exists.
- A version the same as or older than the one running is never offered.

## What Install checks

1. It downloads the release's `SHA256SUMS.txt` and its signature,
   `SHA256SUMS.txt.minisig`.
2. It checks the signature with the release key SolidSeas carries (below), and
   that the signature's trusted comment names the same version as the release,
   so a list signed for an older release cannot be passed off as a newer one's.
3. It downloads `SolidSeas-Setup-<version>.exe` into a new folder of your own
   in the temporary folder, at most 1 GiB, and checks that its SHA-256 is the
   one the signed list gives.
4. It asks you to confirm, closes SolidSeas' other windows (a drawing that asks
   to be saved and is kept open stops it), and starts the installer silently in
   the copy's own install mode: for you only or for all users, as before. The
   viewer closes, the installer replaces it, and the installer starts it again.

Cancel works at every step until the installer starts. Anything that fails
leaves the installed copy as it was and says why. A release is refused when:

- it has no `SHA256SUMS.txt.minisig`;
- the signature is by another key, or does not match the list;
- the trusted comment was changed, or names another version;
- the installer's SHA-256 is not the one in the signed list, or the list does
  not name it;
- a download is larger than its limit, or a redirect leads anywhere but GitHub.

If an update started and the viewer that opens next is still the old version,
the status bar says so and names the installer's log.

## The release key

Each release's `SHA256SUMS.txt` is signed with [minisign](https://jedisct1.github.io/minisign/)'s
prehashed Ed25519 signature. The public key, built into SolidSeas
(`solidseas_app/update.py`):

```text
RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG
```

Its key id is `B819E63E8DBE5275`. The private key is never stored on GitHub,
and the list is signed by hand once the release workflow has built and attached
everything ([Making a release](guide/building.md#making-a-release)). The
signature is the one check of a release that does not rest on GitHub, so taking
over the repository or a workflow is not enough to make a viewer install a
release.

To check a release you downloaded, put
`SHA256SUMS.txt` and `SHA256SUMS.txt.minisig` in one folder and run:

```text
minisign -Vm SHA256SUMS.txt -P RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG
```

minisign prints the trusted comment, which ends with the release's version,
for example `timestamp:1764720000 file:SHA256SUMS.txt version:0.2.620`. Then
check each file you downloaded against the list:

```text
sha256sum -c --ignore-missing SHA256SUMS.txt
```

On Windows, `Get-FileHash SolidSeas-Setup-0.2.620.exe` gives the SHA-256 to
compare with the list by eye.

SolidSeas checks the signature itself, in Python (`solidseas_app/minisign.py`
and `solidseas_app/ed25519.py`), with no program or library added. The tests
check that code against RFC 8032's test vectors and, where the tools are
installed, against OpenSSL and minisign.

## Extension packages

The Extensions page's Install and Update download `<id>-<version>.zip` from
the release of the SolidSeas you are running. The package's SHA-256 must be in
the list built into SolidSeas when the release was made, as for Add from file,
and when the release's `SHA256SUMS.txt` is signed, it must match that too.
[EXTENSIONS.md](EXTENSIONS.md) has the details.

## What is sent

Every request is HTTPS to GitHub: `api.github.com` for the latest release, and
`github.com`, `objects.githubusercontent.com` or
`release-assets.githubusercontent.com` for a release's files. A redirect to any
other host is refused before it is followed. A request carries the header
`User-Agent: SolidSeas/<version>` and nothing about you, your PC or your files:
no account, no cookie, no file name. GitHub sees the request's address, as any
web server does. The certificate is checked against the Windows certificate
store when `truststore` is installed (the packaged viewer has it), otherwise
against Python's own; TLS 1.2 at least. A proxy set for Windows or in the
environment is used.

## For administrators

The machine policy value `DisableUpdates` (DWORD) under
`HKLM\SOFTWARE\Policies\SolidSeas` turns off Check for Updates, the daily
check, the updater and the Extensions page's downloads. Every request is
refused before anything is reached, and the menu entry says an administrator
set it. Add from file still works. It is read like the other policy values
([ASSISTANT.md](ASSISTANT.md#machine-policy)): a value of the wrong type,
other than 0 or 1, or a key that cannot be read turns it on. To set it on one
PC, from a prompt run as administrator:

```text
SolidSeasViewer.exe --set-policy DisableUpdates=1 | more
```

To deploy a new version yourself, run the installer silently:
`SolidSeas-Setup-<version>.exe /VERYSILENT /ALLUSERS` (or `/CURRENTUSER`). A
silent install that was not started by the viewer does not start the viewer
afterwards.

## SolidSeas Viewer Lite

SolidSeas Viewer Lite ([LITE.md](LITE.md)) has no update check and no
updater: Help > Check for Updates, the daily check, the Update Available
window and the code that downloads anything are not in the program, and it
downloads no extension packages either. Nothing on this page that reaches
GitHub happens in Lite. It is updated by installing the next version, as an
administrator deploys it, which upgrades it in place:

```text
SolidSeas-Lite-Setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

Its installers, `SolidSeas-Lite-Setup-<version>.exe` and the same file named
`SolidSeas-Lite-Setup.exe`, are in each release's signed `SHA256SUMS.txt`
with the full edition's files, so the signature check and the
`sha256sum -c` check above cover them too.

## Making a release

[Building](guide/building.md#making-a-release) has the steps, signing
included.
