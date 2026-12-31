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

  test('file names are safe', () {
    expect(safeName('../../etc/passwd'), '_.._etc_passwd');
    expect(safeName(''), 'download');
    expect(safeName('a:b?.mp4'), 'a_b_.mp4');
  });
}
