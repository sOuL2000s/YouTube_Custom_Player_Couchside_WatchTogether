import 'dart:convert';
import 'dart:io';
import 'dart:ui' show Rect;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

String safeName(String name) {
  final clean = name.replaceAll(RegExp(r'[\\/:*?"<>|\x00-\x1f]'), '_').replaceAll(RegExp(r'^\.+'), '').trim();
  if (clean.isEmpty) return 'download';
  return clean.length > 120 ? clean.substring(clean.length - 120) : clean;
}

class _Job {
  _Job(this.file, this.sink);
  final File file;
  final IOSink sink;
}

/// Collects a file in temporary storage, then lets the person choose where to keep it.
class Saver {
  final _jobs = <int, _Job>{};
  var _next = 0;

  /// What is being saved and how much has arrived, for the progress bar.
  final progress = ValueNotifier<({String name, int bytes})?>(null);

  Future<int> start(String name) async {
    final dir = await (await getTemporaryDirectory()).createTemp('save');
    final file = File('${dir.path}/${safeName(name)}');
    final id = ++_next;
    _jobs[id] = _Job(file, file.openWrite());
    progress.value = (name: safeName(name), bytes: 0);
    return id;
  }

  Future<bool> add(int id, List<int> bytes) async {
    final job = _jobs[id];
    if (job == null) return false; // cancelled
    job.sink.add(bytes);
    await job.sink.flush();
    progress.value = (name: job.file.uri.pathSegments.last, bytes: (progress.value?.bytes ?? 0) + bytes.length);
    return true;
  }

  Future<bool> addBase64(int id, String data) => add(id, base64Decode(data));

  Future<void> end(int id, bool ok) async {
    final job = _jobs.remove(id);
    if (job == null) return;
    progress.value = null;
    try {
      await job.sink.close();
      if (!ok) return;
      final name = job.file.uri.pathSegments.last;
      if (FilePicker.supportsSaveFileFromStream) {
        await FilePicker.saveFileFromStream(fileName: name, data: job.file.openRead().map(Uint8List.fromList));
      } else {
        await SharePlus.instance.share(ShareParams(
          files: [XFile(job.file.path)],
          sharePositionOrigin: const Rect.fromLTWH(0, 0, 1, 1), // required on iPad
        ));
      }
    } finally {
      if (await job.file.parent.exists()) await job.file.parent.delete(recursive: true);
    }
  }

  void cancelAll() {
    for (final id in _jobs.keys.toList()) {
      end(id, false);
    }
  }

  /// A plain web download (a file the server holds).
  Future<bool> fetch(Uri url, String name) async {
    final client = HttpClient();
    int? id;
    var ok = false;
    try {
      final res = await (await client.getUrl(url)).close();
      if (res.statusCode != 200) return false;
      id = await start(name);
      await for (final chunk in res) {
        if (!await add(id, chunk)) return true; // cancelled
      }
      ok = true;
    } catch (_) {
      ok = false;
    } finally {
      client.close();
      if (id != null) await end(id, ok);
    }
    return ok;
  }
}
