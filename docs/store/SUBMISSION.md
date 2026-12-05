# Undertow Sound Stream Microsoft Store submission

This kit contains an unsigned x64 MSIX for Partner Center, the matching FFmpeg and Opus source archive, third-party notices, package identity and checksum records, a listing draft, and a privacy-policy draft. Upload the MSIX itself, not this entire kit. Microsoft signs Store-distributed packages. This kit is not a completed Store certification.

## Identity

- Package name: PassagesConverge.UndertowSoundStream
- Publisher: CN=58C0DB67-1697-46F7-BA31-03B515E73A84
- Publisher display name: Passages Converge
- Display name: Undertow Sound Stream
- Candidate version: 1.0.5.0
- Architecture: x64
- Minimum OS: Windows 11 build 22000

## Before submission

1. Confirm these values against Partner Center and confirm the version is greater than any package previously submitted.
2. Publish the exact `Undertow-ffmpeg-sources-windows.tar.gz` from this kit as a release asset at `https://github.com/PassagesConverge/undertow/releases/download/v1.0.5/Undertow-ffmpeg-sources-windows.tar.gz`. That is the source link embedded in this candidate. Verify an unauthenticated download works. Workflow artifacts expire and are not a permanent source host. Do not substitute sources from a different build.
3. Review the listing and privacy drafts, select the contact information and host the approved privacy policy publicly. Enter its URL in Partner Center.
4. Take genuine Windows screenshots, hiding the bot token. Choose pricing, markets and complete the age-rating questionnaire.
5. Sign a copy of the MSIX with a local development certificate for installation on a clean Windows 11 x64 test machine. Keep the original unsigned MSIX for upload and keep private keys out of this kit. Test launch, bot setup, app/device capture, stopping, window close, settings persistence, upgrade and uninstall. Run the Windows App Certification Kit and review its report. Test keyboard and screen-reader operation. These interactive tests are not replaced by the automated encoder tests.
6. Upload the unsigned MSIX to the reserved app in Partner Center. Supply the certification notes below and review all submission fields before submitting. Keep publishing on hold until ready.

## Restricted capability explanation

`runFullTrust` is required because Undertow is a packaged Win32 desktop application. It runs a Python/Tk desktop UI, loads a native WASAPI process-loopback helper to capture audio from an application selected by the user, and starts the bundled FFmpeg executable to encode that audio for Discord. It enumerates applications and audio devices locally. It stores the user's bot token and preferences locally. It does not require administrator privileges for normal use.

## Certification instructions

1. Launch Undertow Sound Stream. Open its setup instructions.
2. Use a dedicated test Discord account/server and create a test bot in the Discord Developer Portal. Authorize the bot for that server with permission to view the channel, connect and speak. Provide any private test credentials to Microsoft only through the submission's private certification notes; never include a token in the package, public issue, or screenshot.
3. Enter the bot token, click Connect, choose the test server and a voice channel, then join it.
4. Play non-protected test audio in an ordinary Windows desktop application. Refresh Undertow's sources, select that app, and start streaming. Listen from another Discord client in the voice channel.
5. Stop streaming and verify audio stops. Start again, close Undertow's main window, and verify the bot leaves the channel. Reopen the app and confirm settings persist.
6. Test a capture device if available. Streaming requires a configured Discord bot and network access; no sample token is shipped.

## Reference requirements

- https://learn.microsoft.com/en-us/windows/apps/publish/store-readiness-checklist
- https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msix/upload-app-packages
- https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msix/screenshots-and-images
- https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msix/app-certification-process
