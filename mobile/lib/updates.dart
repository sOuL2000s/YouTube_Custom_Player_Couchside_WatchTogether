import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import 'config.dart';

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

Future<Map<String, dynamic>?> _latestRelease() async {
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

Future<void> checkForUpdate(BuildContext context) async {
  final info = await PackageInfo.fromPlatform();
  final release = githubRepo.isEmpty ? null : await _latestRelease();
  if (!context.mounted) return;
  final tag = release?['tag_name'] as String?;
  final newer = tag != null && isNewer(tag, info.version);
  final page = githubRepo.isEmpty ? null : Uri.https('github.com', '/$githubRepo/releases/latest');
  await showDialog<void>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: Text(newer ? 'Update available' : (tag == null ? 'Could not check' : 'You are up to date')),
      content: Text(newer
          ? 'Version $tag is available. You have ${info.version}.'
          : tag == null
              ? 'The latest release could not be read. You have ${info.version}.'
              : 'You have the latest version, ${info.version}.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialog), child: const Text('Close')),
        if (page != null)
          FilledButton(
            onPressed: () {
              Navigator.pop(dialog);
              launchUrl(page, mode: LaunchMode.externalApplication);
            },
            child: Text(newer ? 'Download' : 'Open releases'),
          ),
      ],
    ),
  );
}
