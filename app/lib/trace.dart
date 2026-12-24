/// What happens to a stream, step by step, in a file (`--log=FILE`): to find out why a channel is slow or stops.
library;

import 'dart:io';

File? _file;

void traceTo(String path) => _file = File(path)..writeAsStringSync('');

void trace(String what) => _file?.writeAsStringSync('${DateTime.now().toIso8601String().substring(11, 23)}  $what\n', mode: FileMode.append);
