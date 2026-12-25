import 'dart:io';

import 'package:boxdeck_app/trace.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late Directory dir;
  late File file;
  setUp(() => file = File('${(dir = Directory.systemTemp.createTempSync('boxdeck')).path}/log.txt'));
  tearDown(() {
    try {
      dir.deleteSync(recursive: true);
    } on FileSystemException {
      // still open, as after a crash
    }
  });

  test('what came before a crash is there at the next start', () {
    final first = AppLog();
    addTearDown(first.close);
    first
      ..open(file)
      ..add('play One')
      ..add('last words');
    final next = AppLog()..open(file);
    expect(next.crashed.last, endsWith('last words'));
    expect(next.report('10.0.0.9', ['box']), allOf(contains('stopped without being closed'), contains('last words')));
    next.close();
    final third = AppLog()..open(file);
    expect(third.crashed, isEmpty);
    third.close();
  });

  test('the receiver address stays out of a report', () {
    final log = AppLog()..add('no answer from tv.example:8443');
    expect(log.report('tv.example', const []), allOf(contains('RECEIVER:8443'), isNot(contains('tv.example'))));
  });

  test('the file and the memory stay small', () {
    final log = AppLog()..open(file);
    for (var i = 0; i < 3000; i++) {
      log.add('x' * 700);
    }
    expect(log.lines.length, AppLog.kept);
    expect(file.lengthSync(), lessThanOrEqualTo(AppLog.maxBytes));
    log.close();
  });

  test('a folder that is not there is no reason to fail', () {
    AppLog()
      ..open(File('${dir.path}/none/log.txt'))
      ..add('x');
  });

  test('the version is the package\'s', () {
    expect(File('pubspec.yaml').readAsStringSync(), contains('version: $appVersion'));
  });
}
