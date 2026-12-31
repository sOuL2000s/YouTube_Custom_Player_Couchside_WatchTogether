# Couchside for Android and iOS

A Flutter app that shows the live Couchside website, so a website redeploy updates the app too.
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
- Picture-in-picture, lock-screen media controls and staying alive for long in the background are weaker than in the
  installed web app, especially on Android.
- Invite links open in the browser; paste the link or room code in the app to join there.
- The app keeps its own history and settings. Move them with *Backup & restore*.
