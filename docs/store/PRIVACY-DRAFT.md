# Undertow Sound Stream privacy policy draft

Publisher review required before adoption. Confirm the support contact and publish the approved policy at a public URL for the Store listing.

Undertow Sound Stream is a desktop application from Passages Converge that captures audio selected by you and sends it to a Discord voice channel through a bot you configure.

## Audio and Discord connections

While streaming, Undertow captures the selected application's audio or selected audio input device, encodes it locally, and transmits it to Discord. People with access to the selected voice channel can hear that audio. Undertow does not intentionally save recordings to disk or send audio to a Passages Converge server. Stop streaming or close Undertow to stop capture and disconnect.

Your bot token is sent to Discord to authenticate the bot. Undertow receives server and voice-channel information from Discord to let you choose where to stream. Discord processes this information under its own terms and privacy policy: https://discord.com/privacy.

## Information stored on your computer

Undertow saves your bot token and preferences in a local JSON configuration file, normally at `%USERPROFILE%\.undertow\config.json` on Windows. Settings include your selected audio source, bitrate, and interface preferences. The token is not encrypted by Undertow; anyone who can read the file may be able to use it. Keep your Windows account and bot token secure.

Undertow enumerates running applications and audio devices locally to populate its source picker. Status messages appear in the app and can be copied by you. Review copied logs before sharing them.

## Developer collection and support

Undertow does not include developer-operated analytics, advertising, or automatic crash-report uploads. If you voluntarily submit a support issue at https://github.com/PassagesConverge/undertow/issues, the information you post is handled by GitHub and may be public. Do not post bot tokens, private audio, or other sensitive information. GitHub's privacy statement applies to use of that service.

## Your controls

You choose what audio is shared and which Discord channel receives it. Stop streaming to stop sending audio, or close the application to disconnect the bot. To remove saved settings, quit Undertow and delete its configuration file. Windows may redirect packaged-app file locations; deleting the app's data through Windows may also be necessary. Reset the bot token in the Discord Developer Portal if it has been exposed; removing the local file does not revoke the token at Discord. Removing the app does not delete information already held by Discord or support information posted on GitHub.

## Contact

Support and privacy inquiries: https://github.com/PassagesConverge/undertow/issues. Do not include sensitive personal information in a public issue; the publisher should provide a private contact method before publishing this policy if needed.
