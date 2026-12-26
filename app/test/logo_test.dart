// On its own: testWidgets replaces the network of its whole file.
import 'dart:async';
import 'dart:io';

import 'package:boxdeck_app/models.dart';
import 'package:boxdeck_app/ui/logo.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

class _Real extends HttpOverrides {}

void main() {
  testWidgets('a logo that is not there: its initials, and it is not asked for again', (tester) async {
    final asked = <String>[];
    await tester.runAsync(() async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((r) {
        asked.add(r.uri.pathSegments.last);
        r.response.statusCode = 404;
        unawaited(r.response.close());
      });
      debugNetworkImageHttpClientProvider = () => HttpOverrides.runWithHttpOverrides(HttpClient.new, _Real());
      final c = Channel({'ref': 'x', 'name': 'Un HD', 'logo': 'logos/un%20hd.png'});
      final base = Uri.parse('http://127.0.0.1:${server.port}/');
      await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr, child: ChannelLogo(c, base)));
      for (var i = 0; i < 100 && find.text('UH').evaluate().isEmpty; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
        await tester.pump();
      }
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr, child: Column(children: [ChannelLogo(c, base), ChannelLogo(Channel({'ref': 'y', 'name': 'None'}), base)])));
      await Future<void>.delayed(const Duration(milliseconds: 100));
      debugNetworkImageHttpClientProvider = null;
      await server.close(force: true);
    });
    expect(asked, ['un hd.png']);
    expect(find.text('UH'), findsOneWidget);
    expect(find.text('NON'), findsOneWidget);
  });
}
