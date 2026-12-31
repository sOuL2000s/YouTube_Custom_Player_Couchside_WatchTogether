/// Build-time settings, passed with --dart-define (the GitHub workflow does this).
const siteUrl = String.fromEnvironment('SITE_URL', defaultValue: 'https://couchside-watch-party.onrender.com');
const githubRepo = String.fromEnvironment('GITHUB_REPO'); // "owner/name", used by "Check for updates"
const googleIosClientId = String.fromEnvironment('GOOGLE_IOS_CLIENT_ID');
