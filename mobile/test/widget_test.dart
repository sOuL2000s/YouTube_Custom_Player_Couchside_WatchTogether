import 'package:audio_service/audio_service.dart';
import 'package:couchside/media.dart';
import 'package:couchside/saver.dart';
import 'package:couchside/updates.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('version comparison', () {
    expect(isNewer('v1.0.10', '1.0.9'), isTrue);
    expect(isNewer('v1.0.9', '1.0.9'), isFalse);
    expect(isNewer('v1.0.8', '1.0.9'), isFalse);
    expect(isNewer('v1.1.0', '1.0.99'), isTrue);
  });

  test('media controls follow what the website offers', () {
    final state = SiteMedia.buildState({
      'state': 'playing',
      'position': 12.5,
      'actions': ['nexttrack', 'pause', 'play', 'previoustrack', 'seekto'],
    });
    expect(state.playing, isTrue);
    expect(state.controls, [MediaControl.skipToPrevious, MediaControl.pause, MediaControl.skipToNext]);
    expect(state.updatePosition, const Duration(milliseconds: 12500));
    expect(state.systemActions, {MediaAction.seek});
    expect(SiteMedia.buildState({'state': 'paused'}).controls, [MediaControl.play]);
    expect(SiteMedia.seconds(double.nan), Duration.zero);
  });

  test('picks the package for this phone from a release', () {
    final release = {
      'assets': [
        {'name': 'Couchside-1.0.9.apk', 'browser_download_url': 'https://github.com/o/r/a.apk', 'size': 10},
        {'name': 'bad.ipa', 'browser_download_url': 'http://example.com/a.ipa', 'size': 10},
      ],
    };
    expect(pickPackage(release, '.apk')?.name, 'Couchside-1.0.9.apk');
    expect(pickPackage(release, '.ipa'), isNull);
    expect(pickPackage({}, '.apk'), isNull);
  });

  test('file names are safe', () {
    expect(safeName('../../etc/passwd'), '_.._etc_passwd');
    expect(safeName(''), 'download');
    expect(safeName('a:b?.mp4'), 'a_b_.mp4');
  });
}
