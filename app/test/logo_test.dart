// On its own: testWidgets replaces the network of its whole file.
import 'dart:async';
import 'dart:io';

import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/logo.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

class _Real extends HttpOverrides {}

void main() {
  testWidgets('a logo is looked for under each of its names', (tester) async {
    final asked = <String>[];
    await tester.runAsync(() async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((r) {
        asked.add(r.uri.pathSegments.last);
        r.response.statusCode = 404;
        unawaited(r.response.close());
      });
      debugNetworkImageHttpClientProvider = () => HttpOverrides.runWithHttpOverrides(HttpClient.new, _Real());
      final c = Channel({'ref': '1:0:19:9:2:3:4:0:0:0:', 'name': 'Un HD'});
      final base = Uri.parse('http://127.0.0.1:${server.port}/');
      await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr, child: ChannelLogo(c, base)));
      for (var i = 0; i < 100 && find.text('UH').evaluate().isEmpty; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
        await tester.pump();
      }
      debugNetworkImageHttpClientProvider = null;
      await server.close(force: true);
    });
    expect(asked, ['1_0_19_9_2_3_4_0_0_0.png', '1_0_1_9_2_3_4_0_0_0.png', 'unhd.png', 'un.png']);
    expect(find.text('UH'), findsOneWidget); // none exists: its initials
  });
}
