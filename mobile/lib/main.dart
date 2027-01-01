import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_inappwebview/flutter_inappwebview.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import 'config.dart';
import 'google_auth.dart';
import 'media.dart';
import 'saver.dart';
import 'updates.dart';

const _background = Color(0xFF0F0F0F);
const _app = MethodChannel('couchside/app');

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final bridge = await rootBundle.loadString('assets/bridge.js');
  final media = await SiteMedia.start();
  runApp(MaterialApp(
    title: 'Couchside',
    debugShowCheckedModeBanner: false,
    theme: ThemeData.dark(useMaterial3: true).copyWith(scaffoldBackgroundColor: _background),
    home: SitePage(bridge: bridge, media: media),
  ));
}

class SitePage extends StatefulWidget {
  const SitePage({super.key, required this.bridge, this.media});
  final String bridge;
  final SiteMedia? media;

  @override
  State<SitePage> createState() => _SitePageState();
}

class _SitePageState extends State<SitePage> with WidgetsBindingObserver {
  final _site = Uri.parse(siteUrl);
  final _nonce = List.generate(24, (_) => Random.secure().nextInt(36).toRadixString(36)).join();
  final _google = GoogleAuth();
  final _saver = Saver();
  InAppWebViewController? _web;
  var _failed = false;
  var _loading = true;
  var _fullscreen = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    // Tell people about a new version, a few seconds after opening so it does not cover the splash.
    Future.delayed(const Duration(seconds: 5), _lookForUpdate);
    widget.media?.onAction = (action, seekTime) => _web?.evaluateJavascript(
        source: 'window.__couchsideMedia && window.__couchsideMedia(${jsonEncode(action)}, ${jsonEncode(seekTime)})');
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.media?.onAction = null;
    widget.media?.clear();
    super.dispose();
  }

  void _lookForUpdate() {
    if (mounted && !_fullscreen) checkForUpdate(context, quiet: true);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _lookForUpdate();
  }

  String get _script => widget.bridge.replaceAll('__NONCE__', _nonce).replaceAll('__ORIGIN__', _site.origin);

  bool _ours(Uri? url) => url != null && url.scheme == _site.scheme && url.host == _site.host && url.port == _site.port;

  Future<void> _openOutside(Uri url) async {
    if (const {'http', 'https', 'mailto', 'tel', 'magnet'}.contains(url.scheme)) {
      try {
        await launchUrl(url, mode: LaunchMode.externalApplication);
      } catch (_) {
        _say('No app on this phone can open that link.');
      }
    }
  }

  void _say(String text) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  /// Registers a handler that only the website's own main page can use.
  void _on(String name, Future<Object?> Function(List<dynamic> args) run) {
    _web!.addJavaScriptHandler(
      handlerName: name,
      callback: (args) async {
        if (args.isEmpty || args.first != _nonce) return null;
        return run(args.sublist(1));
      },
    );
  }

  void _registerHandlers() {
    _on('share', (a) async {
      final text = a[0] as String;
      if (text.isNotEmpty) {
        await SharePlus.instance.share(ShareParams(
          text: text,
          subject: a[1] as String,
          sharePositionOrigin: const Rect.fromLTWH(0, 0, 1, 1),
        ));
      }
      return null;
    });
    _on('open', (a) async {
      await _openOutside(Uri.parse(a[0] as String));
      return null;
    });
    _on('googleToken', (a) => _google.token(a[0] as String, a[1] as String, a[2] as bool));
    _on('googleSignOut', (a) => _google.signOut());
    _on('saveStart', (a) => _saver.start(a[0] as String));
    _on('saveChunk', (a) => _saver.addBase64(a[0] as int, a[1] as String));
    _on('saveEnd', (a) async {
      if (a[0] != null) await _saver.end(a[0] as int, a[1] as bool);
      if (a[1] == false) _say('Could not save the file.');
      return null;
    });
    _on('download', (a) async {
      final url = Uri.parse(a[0] as String);
      final given = a[1] as String? ?? '';
      final name = given.isNotEmpty ? given : (url.pathSegments.isEmpty ? 'download' : url.pathSegments.last);
      if (!await _saver.fetch(url, name)) _say('Could not save the file.');
      return null;
    });
    _on('media', (a) async {
      widget.media?.show(Map<String, dynamic>.from(a[0] as Map));
      return null;
    });
    _on('checkUpdate', (a) async {
      if (mounted) await checkForUpdate(context);
      return null;
    });
  }

  Future<PermissionResponse> _permission(PermissionRequest request) async {
    var allowed = _ours(Uri.tryParse(request.origin.toString()));
    // Android also needs the app itself to hold the camera / microphone permission (iOS asks on its own).
    if (allowed && Platform.isAndroid) {
      final wanted = [
        if (request.resources.contains(PermissionResourceType.CAMERA)) Permission.camera,
        if (request.resources.contains(PermissionResourceType.MICROPHONE)) Permission.microphone,
      ];
      for (final p in wanted) {
        allowed = (await p.request()).isGranted && allowed;
      }
    }
    return PermissionResponse(
      resources: request.resources,
      action: allowed ? PermissionResponseAction.GRANT : PermissionResponseAction.DENY,
    );
  }

  Future<void> _setFullscreen(bool on) async {
    _fullscreen = on;
    await SystemChrome.setEnabledSystemUIMode(on ? SystemUiMode.immersiveSticky : SystemUiMode.edgeToEdge);
    await SystemChrome.setPreferredOrientations(
        on ? [DeviceOrientation.landscapeLeft, DeviceOrientation.landscapeRight] : []);
    if (mounted) setState(() {});
  }

  Future<void> _back() async {
    final web = _web;
    if (_fullscreen) {
      await web?.evaluateJavascript(source: 'document.exitFullscreen && document.exitFullscreen()');
    } else if (web != null && await web.canGoBack()) {
      await web.goBack();
    } else if (Platform.isAndroid && (widget.media?.playing ?? false)) {
      // Closing the screen would stop the music: go to the home screen instead.
      await _app.invokeMethod<void>('background');
    } else {
      await SystemNavigator.pop();
    }
  }

  @override
  Widget build(BuildContext context) {
    final webView = InAppWebView(
      initialUrlRequest: URLRequest(url: WebUri(siteUrl)),
      initialUserScripts: UnmodifiableListView([
        UserScript(source: _script, injectionTime: UserScriptInjectionTime.AT_DOCUMENT_START, forMainFrameOnly: true),
      ]),
      initialSettings: InAppWebViewSettings(
        mediaPlaybackRequiresUserGesture: false,
        // Android: never tell the page it is hidden. Without this YouTube stops as soon as the app is left.
        allowBackgroundAudioPlaying: true,
        allowsInlineMediaPlayback: true,
        allowsPictureInPictureMediaPlayback: true,
        useShouldOverrideUrlLoading: true,
        useOnDownloadStart: true,
        javaScriptCanOpenWindowsAutomatically: true,
        supportMultipleWindows: true,
        supportZoom: false,
        transparentBackground: true,
        applicationNameForUserAgent: 'CouchsideApp',
        // iOS only runs service workers (offline app, in-browser torrents) for app-bound domains.
        limitsNavigationsToAppBoundDomains: Platform.isIOS,
        iframeAllow: 'camera; microphone; autoplay; fullscreen; picture-in-picture',
        iframeAllowFullscreen: true,
      ),
      onWebViewCreated: (c) {
        _web = c;
        _registerHandlers();
      },
      shouldOverrideUrlLoading: (c, action) async {
        final url = action.request.url;
        if (!action.isForMainFrame || url == null || _ours(url) || url.scheme == 'about') {
          return NavigationActionPolicy.ALLOW;
        }
        await _openOutside(url);
        return NavigationActionPolicy.CANCEL;
      },
      onCreateWindow: (c, action) async {
        final url = action.request.url;
        if (url != null) await _openOutside(url);
        return false;
      },
      onDownloadStartRequest: (c, request) async {
        final url = request.url;
        if (url.scheme != 'http' && url.scheme != 'https') return;
        if (_ours(url) && url.path.contains('/__bt/')) return;
        if (!await _saver.fetch(url, request.suggestedFilename ?? 'download')) _say('Could not save the file.');
      },
      onPermissionRequest: (c, request) => _permission(request),
      onEnterFullscreen: (c) => _setFullscreen(true),
      onExitFullscreen: (c) => _setFullscreen(false),
      onLoadStart: (c, url) {
        widget.media?.clear();
        setState(() => _failed = false);
      },
      onLoadStop: (c, url) => setState(() => _loading = false),
      onReceivedError: (c, request, error) {
        if (request.isForMainFrame ?? false) {
          setState(() {
            _failed = true;
            _loading = false;
          });
        }
      },
      onRenderProcessGone: (c, detail) {
        widget.media?.clear();
        setState(() => _loading = true);
        c.reload();
      },
      onWebContentProcessDidTerminate: (c) {
        setState(() => _loading = true);
        c.reload();
      },
    );

    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _back();
      },
      child: Scaffold(
        body: SafeArea(
          top: !_fullscreen,
          bottom: !_fullscreen,
          left: !_fullscreen,
          right: !_fullscreen,
          child: Stack(children: [
            webView,
            // Fades away once the website has loaded.
            IgnorePointer(
              ignoring: !_loading,
              child: AnimatedOpacity(
                opacity: _loading ? 1 : 0,
                duration: const Duration(milliseconds: 350),
                child: _loading ? const _Splash() : const ColoredBox(color: _background, child: SizedBox.expand()),
              ),
            ),
            if (_failed)
              _Cover(children: [
                const Text('Couchside could not be reached.'),
                FilledButton(
                  onPressed: () {
                    setState(() {
                      _failed = false;
                      _loading = true;
                    });
                    _web?.loadUrl(urlRequest: URLRequest(url: WebUri(siteUrl)));
                  },
                  child: const Text('Try again'),
                ),
                TextButton(onPressed: () => checkForUpdate(context), child: const Text('Check for updates')),
              ]),
            Positioned(
              left: 0,
              right: 0,
              bottom: 0,
              child: ValueListenableBuilder(
                valueListenable: _saver.progress,
                builder: (context, job, _) => job == null
                    ? const SizedBox.shrink()
                    : Material(
                        child: ListTile(
                          title: Text(job.name, maxLines: 1, overflow: TextOverflow.ellipsis),
                          subtitle: Text('Saving… ${(job.bytes / 1048576).toStringAsFixed(1)} MB'),
                          trailing: IconButton(icon: const Icon(Icons.close), onPressed: _saver.cancelAll),
                        ),
                      ),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

/// The logo, gently pulsing, with a progress line: shown while the website loads.
class _Splash extends StatefulWidget {
  const _Splash();

  @override
  State<_Splash> createState() => _SplashState();
}

class _SplashState extends State<_Splash> with SingleTickerProviderStateMixin {
  late final _pulse = AnimationController(vsync: this, duration: const Duration(milliseconds: 1100))..repeat(reverse: true);
  late final _scale = Tween(begin: 0.94, end: 1.04).animate(CurvedAnimation(parent: _pulse, curve: Curves.easeInOut));

  @override
  void dispose() {
    _pulse.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _Cover(children: [
        ScaleTransition(scale: _scale, child: Image.asset('assets/splash.png', width: 112, height: 112)),
        const Text('Couchside', style: TextStyle(fontSize: 22, fontWeight: FontWeight.w600)),
        const SizedBox(width: 140, child: LinearProgressIndicator(minHeight: 3)),
      ]);
}

class _Cover extends StatelessWidget {
  const _Cover({required this.children});
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => ColoredBox(
        color: _background,
        child: Center(
          child: Column(mainAxisSize: MainAxisSize.min, spacing: 16, children: children),
        ),
      );
}
