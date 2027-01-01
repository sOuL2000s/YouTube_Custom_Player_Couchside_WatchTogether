# Couchside for Android and iOS

A Flutter app that shows the live Couchside website, so a website redeploy updates the app too.
**Updates:** the app checks GitHub releases when it opens or comes back, downloads inside the app and opens the
installer. Android asks for confirmation (and, once, to allow installs from Couchside). iOS cannot install on its own:
the downloaded `.ipa` is handed to AltStore through the share sheet. Updates need every build signed with the same key.

Native code covers what a phone WebView lacks: Google sign-in, saving files, sharing, external links, camera and
microphone permission, fullscreen rotation and **Check for updates** (in the menu, next to *Backup & restore*).

## First release
1. Make a signing key **once** and keep it safe. Without the same key, a new APK cannot be installed over the old one.

       keytool -genkeypair -v -keystore couchside.jks -alias couchside -keyalg RSA -keysize 2048 -validity 10000
       base64 -w0 couchside.jks        # macOS: base64 -i couchside.jks

2. GitHub repository -> Settings -> Secrets and variables -> Actions -> **Secrets**:
   `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`.
3. Push to `main`, or Actions -> **Mobile release** -> Run workflow.

The repository must be **public** for *Check for updates* to read the latest release.
Optional **Variables**: `SITE_URL` (if the site moves), `GOOGLE_IOS_CLIENT_ID`.

## Google sign-in
In the same Google Cloud project as the website's `GOOGLE_CLIENT_ID`, create:
- an **Android** OAuth client: package `com.inovix.couchside`, SHA-1 from
  `keytool -list -v -keystore couchside.jks -alias couchside`;
- an **iOS** OAuth client: bundle ID `com.inovix.couchside`; put its client ID in the `GOOGLE_IOS_CLIENT_ID` variable.
  Sideloading tools may change the bundle ID, which breaks iOS sign-in.

## iOS
The workflow builds an **unsigned** IPA. Install it with AltStore or Sideloadly (with a free Apple ID it must be
re-signed every 7 days). TestFlight or the App Store need a paid Apple Developer account.

## Differences from the website in a browser
- Screen sharing is not available (the website also hides it on phones).
- Picture-in-picture is weaker than in the installed web app.
- **Background play (Android):** a media service keeps the app alive and shows notification, lock-screen and headset
  controls. YouTube pauses its own player when hidden and the website presses play again, so expect a short gap, and
  it may not resume on every phone. If playback stops after a while, set the app's battery use to *Unrestricted*.
- **Background play (iOS):** torrent and direct audio/video can continue with Lock Screen controls; iOS suspends the
  YouTube player, so YouTube songs stop.
- YouTube's terms do not allow background play of its embedded player: do not publish this app on an app store.
- Invite links open in the browser; paste the link or room code in the app to join there.
- The app keeps its own history and settings. Move them with *Backup & restore*.
