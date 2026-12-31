import 'dart:io';

import 'package:google_sign_in/google_sign_in.dart';

import 'config.dart';

/// Answers the website's Google token request using the phone's own sign-in.
class GoogleAuth {
  Future<void>? _ready;

  Future<void> _init(String webClientId) => _ready ??= GoogleSignIn.instance.initialize(
        clientId: Platform.isIOS && googleIosClientId.isNotEmpty ? googleIosClientId : null,
        serverClientId: webClientId,
      );

  Future<Map<String, Object>> token(String webClientId, String scope, bool interactive) async {
    final scopes = scope.split(' ').where((s) => s.isNotEmpty).toList();
    try {
      await _init(webClientId);
      final client = GoogleSignIn.instance.authorizationClient;
      var auth = await client.authorizationForScopes(scopes);
      if (auth == null && interactive) auth = await client.authorizeScopes(scopes);
      if (auth == null) return {'error': 'popup'};
      return {'access_token': auth.accessToken, 'scope': scope, 'expires_in': 3600};
    } on GoogleSignInException catch (e) {
      return {'error': e.code == GoogleSignInExceptionCode.canceled ? 'popup_closed' : 'popup'};
    } catch (_) {
      _ready = null;
      return {'error': 'popup'};
    }
  }

  Future<void> signOut() async {
    try {
      await GoogleSignIn.instance.signOut();
    } catch (_) {
      // Not signed in.
    }
  }
}
