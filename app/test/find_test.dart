// Finding the receiver: which addresses are asked, and who is recognised.
import 'dart:io';

import 'package:boxdeck_app/find.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('the addresses of home networks only, each network once', () {
    final all = addressesAround(['192.168.1.20', '192.168.1.7', '10.0.2.15', '127.0.0.1', '169.254.3.4', '8.8.8.8', '100.127.1.2', 'box.local', 'fd00::1']);
    expect(all.length, 2 * 254);
    expect((all.first, all[253], all[254]), ('192.168.1.1', '192.168.1.254', '10.0.2.1'));
  });

  test('BoxDeck is told from what else answers, or does not', () async {
    var answer = '{"login_needed": false}';
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((r) {
      r.response.statusCode = r.uri.path == '/api/session' ? 200 : 404;
      r.response.write(answer);
      r.response.close();
    });
    final base = Uri.parse('http://127.0.0.1:${server.port}/');
    expect(await isBoxDeck(base), true);
    answer = '{"hello": 1}';
    expect(await isBoxDeck(base), false);
    answer = '<html>a printer</html>';
    expect(await isBoxDeck(base), false);
    await server.close(force: true);
    expect(await isBoxDeck(base), false);
  });
}
