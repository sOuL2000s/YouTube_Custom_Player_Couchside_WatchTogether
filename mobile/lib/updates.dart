import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:share_plus/share_plus.dart';

import 'config.dart';

const _app = MethodChannel('couchside/app');

/// True when version [latest] ("v1.0.12") is higher than [current] ("1.0.9").
bool isNewer(String latest, String current) {
  List<int> parts(String v) => RegExp(r'\d+').allMatches(v.split('+').first).map((m) => int.parse(m[0]!)).toList();
  final a = parts(latest), b = parts(current);
  for (var i = 0; i < a.length || i < b.length; i++) {
    final x = i < a.length ? a[i] : 0, y = i < b.length ? b[i] : 0;
    if (x != y) return x > y;
  }
  return false;
}

typedef Package = ({String name, Uri url, int size});

/// The file in a GitHub release that this phone can use (".apk" or ".ipa").
Package? pickPackage(Map<String, dynamic> release, String extension) {
  for (final a in (release['assets'] as List? ?? const []).whereType<Map>()) {
    final name = a['name'], url = Uri.tryParse('${a['browser_download_url']}'), size = a['size'];
    if (name is String && name.endsWith(extension) && !name.contains('/') && url?.scheme == 'https' && size is int) {
      return (name: name, url: url!, size: size);
    }
  }
  return null;
}

Future<Map<String, dynamic>?> _latestRelease() async {
  if (githubRepo.isEmpty) return null;
  final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
  try {
    final req = await client.getUrl(Uri.https('api.github.com', '/repos/$githubRepo/releases/latest'));
    req.headers.set(HttpHeaders.userAgentHeader, 'couchside-app');
    req.headers.set(HttpHeaders.acceptHeader, 'application/vnd.github+json');
    final res = await req.close().timeout(const Duration(seconds: 15));
    if (res.statusCode != 200) return null;
    return jsonDecode(await res.transform(utf8.decoder).join()) as Map<String, dynamic>;
  } catch (_) {
    return null;
  } finally {
    client.close();
  }
}

bool _showing = false;
String? _dismissed;
DateTime? _lastCheck;

/// Looks for a newer release. With [quiet] (the automatic check) it only speaks up when there is one that
/// has not been put off with "Later", and at most every few hours.
Future<void> checkForUpdate(BuildContext context, {bool quiet = false}) async {
  if (_showing) return;
  if (quiet && _lastCheck != null && DateTime.now().difference(_lastCheck!) < const Duration(hours: 4)) return;
  _showing = true;
  try {
    final info = await PackageInfo.fromPlatform();
    final release = await _latestRelease();
    if (release != null) _lastCheck = DateTime.now();
    final tag = release?['tag_name'] as String?;
    final newer = tag != null && isNewer(tag, info.version);
    final package = newer ? pickPackage(release!, Platform.isIOS ? '.ipa' : '.apk') : null;
    if (quiet && (package == null || tag == _dismissed)) return;
    if (!context.mounted) return;
    if (package != null) {
      await showDialog<void>(
        context: context,
        barrierDismissible: false,
        builder: (_) => _UpdateDialog(tag: tag!, current: info.version, package: package),
      );
      _dismissed = tag;
    } else {
      await showDialog<void>(
        context: context,
        builder: (dialog) => AlertDialog(
          title: Text(tag == null ? 'Could not check' : (newer ? 'Update on the way' : 'You are up to date')),
          content: Text(tag == null
              ? 'The latest release could not be read. You have ${info.version}.'
              : newer
                  ? 'Version $tag is published, but its download for this phone is not ready yet. Try again later.'
                  : 'You have the latest version, ${info.version}.'),
          actions: [TextButton(onPressed: () => Navigator.pop(dialog), child: const Text('Close'))],
        ),
      );
    }
  } finally {
    _showing = false;
  }
}

/// Downloads the new version inside the app, then hands it to the phone to install.
class _UpdateDialog extends StatefulWidget {
  const _UpdateDialog({required this.tag, required this.current, required this.package});
  final String tag;
  final String current;
  final Package package;

  @override
  State<_UpdateDialog> createState() => _UpdateDialogState();
}

class _UpdateDialogState extends State<_UpdateDialog> {
  HttpClient? _client;
  double? _progress; // null while not downloading
  File? _ready;
  String? _message;

  @override
  void dispose() {
    _client?.close(force: true);
    super.dispose();
  }

  Future<void> _download() async {
    setState(() {
      _progress = 0;
      _message = null;
    });
    final client = _client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    IOSink? sink;
    try {
      final dir = Directory('${(await getTemporaryDirectory()).path}/updates');
      if (await dir.exists()) await dir.delete(recursive: true); // old downloads
      await dir.create(recursive: true);
      final file = File('${dir.path}/${widget.package.name}');
      final res = await (await client.getUrl(widget.package.url)).close();
      if (res.statusCode != 200) throw HttpException('HTTP ${res.statusCode}');
      sink = file.openWrite();
      var received = 0, shown = 0.0;
      await for (final chunk in res.timeout(const Duration(seconds: 30))) {
        sink.add(chunk);
        received += chunk.length;
        final done = received / widget.package.size;
        if (mounted && done - shown >= 0.01) setState(() => _progress = shown = done.clamp(0, 1));
      }
      await sink.close();
      sink = null;
      if (received != widget.package.size) throw const HttpException('incomplete');
      _ready = file;
      if (mounted) {
        setState(() => _progress = null);
        await _install();
      }
    } catch (_) {
      await sink?.close();
      if (mounted) {
        setState(() {
          _progress = null;
          _message = 'The download did not finish. Check your connection and try again.';
        });
      }
    } finally {
      client.close();
    }
  }

  Future<void> _install() async {
    try {
      if (Platform.isAndroid) {
        // The first time, Android asks the person to allow installs from this app.
        if (!await Permission.requestInstallPackages.request().isGranted) {
          setState(() => _message = 'Allow Couchside to install apps, then tap Install.');
          return;
        }
        await _app.invokeMethod<void>('install', {'path': _ready!.path});
      } else {
        // iOS does not let an app install itself: hand the file to AltStore or Sideloadly's companion.
        await SharePlus.instance.share(ShareParams(
          files: [XFile(_ready!.path)],
          sharePositionOrigin: const Rect.fromLTWH(0, 0, 1, 1),
        ));
      }
    } catch (_) {
      if (mounted) setState(() => _message = 'The installer could not be opened.');
    }
  }

  @override
  Widget build(BuildContext context) {
    final busy = _progress != null;
    return AlertDialog(
      title: const Text('Update available'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        spacing: 12,
        children: [
          Text('Version ${widget.tag} is ready. You have ${widget.current}.'
              '${Platform.isIOS ? '\nAfter downloading, choose AltStore in the share sheet.' : ''}'),
          if (busy) ...[
            LinearProgressIndicator(value: _progress),
            Text('Downloading… ${((_progress ?? 0) * 100).round()}%'),
          ],
          if (_message != null) Text(_message!),
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: Text(busy ? 'Cancel' : 'Later')),
        if (!busy)
          FilledButton(
            onPressed: _ready == null ? _download : _install,
            child: Text(_ready == null ? 'Update now' : (Platform.isIOS ? 'Share file' : 'Install')),
          ),
      ],
    );
  }
}
