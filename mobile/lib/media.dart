import 'dart:io';

import 'package:audio_service/audio_service.dart';

/// The phone's media notification, lock-screen and headset controls. Button presses go back to the website.
class SiteMedia extends BaseAudioHandler {
  /// Runs one of the website's media session actions.
  void Function(String action, double? seekTime)? onAction;

  bool get playing => playbackState.value.playing;

  static Future<SiteMedia?> start() async {
    if (!Platform.isAndroid) return null; // iOS: WebKit provides Now Playing itself.
    try {
      return await AudioService.init(
        builder: SiteMedia.new,
        config: const AudioServiceConfig(
          androidNotificationChannelId: 'com.inovix.couchside.playback',
          androidNotificationChannelName: 'Playback',
          androidNotificationIcon: 'drawable/ic_stat_couchside',
          // Stay in the foreground while paused: Android may refuse to restart the service from the background.
          androidNotificationOngoing: false,
          androidStopForegroundOnPause: false,
        ),
      );
    } catch (_) {
      return null; // The app still works, without the notification.
    }
  }

  /// Takes the website's latest media session snapshot.
  void show(Map<String, dynamic> data) {
    final state = data['state'] as String? ?? 'none';
    if (state == 'none') {
      clear();
      return;
    }
    final title = data['title'] as String? ?? '';
    final art = data['art'] as String? ?? '';
    final duration = seconds(data['duration']);
    final item = MediaItem(
      id: title,
      title: title.isEmpty ? 'Couchside' : title,
      artist: data['artist'] as String?,
      album: data['album'] as String?,
      artUri: art.startsWith('http') ? Uri.parse(art) : null,
      duration: duration > Duration.zero ? duration : null,
    );
    final old = mediaItem.value;
    if (old == null || old.title != item.title || old.artist != item.artist || old.artUri != item.artUri || old.duration != item.duration) {
      mediaItem.add(item);
    }
    playbackState.add(buildState(data));
  }

  void clear() {
    if (playbackState.value.processingState == AudioProcessingState.idle) return;
    playbackState.add(PlaybackState());
    mediaItem.add(null);
  }

  static Duration seconds(Object? value) =>
      value is num && value.isFinite && value > 0 ? Duration(milliseconds: (value * 1000).round()) : Duration.zero;

  static PlaybackState buildState(Map<String, dynamic> data) {
    final playing = data['state'] == 'playing';
    final actions = (data['actions'] as List?)?.cast<String>() ?? const <String>[];
    final controls = [
      if (actions.contains('previoustrack')) MediaControl.skipToPrevious,
      playing ? MediaControl.pause : MediaControl.play,
      if (actions.contains('nexttrack')) MediaControl.skipToNext,
    ];
    return PlaybackState(
      controls: controls,
      androidCompactActionIndices: List.generate(controls.length, (i) => i),
      systemActions: {if (actions.contains('seekto')) MediaAction.seek},
      processingState: AudioProcessingState.ready,
      playing: playing,
      updatePosition: seconds(data['position']),
      speed: (data['rate'] as num?)?.toDouble() ?? 1,
    );
  }

  @override
  Future<void> play() async => onAction?.call('play', null);
  @override
  Future<void> pause() async => onAction?.call('pause', null);
  @override
  Future<void> skipToNext() async => onAction?.call('nexttrack', null);
  @override
  Future<void> skipToPrevious() async => onAction?.call('previoustrack', null);
  @override
  Future<void> seek(Duration position) async => onAction?.call('seekto', position.inMilliseconds / 1000);
  @override
  Future<void> fastForward() async => onAction?.call('seekforward', null);
  @override
  Future<void> rewind() async => onAction?.call('seekbackward', null);

  /// Swiping the notification away (or a stop button) pauses the site and removes the controls.
  @override
  Future<void> stop() async {
    onAction?.call('pause', null);
    clear();
    await super.stop();
  }
}
