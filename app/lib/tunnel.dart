// "Use from anywhere" (desktop): a Cloudflare quick tunnel gives this computer's phone-sync server a temporary
// https address; it's registered in the account so the account's phones can stream and download from anywhere.
// Requests still need the phone-sync token, which only the account's devices receive.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;

import 'account.dart';
import 'paths.dart';
import 'phone_sync.dart';

class Tunnel extends ChangeNotifier {
  final PhoneSyncServer server;
  Process? _proc;
  Timer? _heartbeat;
  String? url;
  String status = 'Off';
  bool _wanted = false;

  Tunnel(this.server);

  bool get running => _proc != null && url != null;

  /// The pinned cloudflared release and the SHA-256 of each asset it publishes. A download is kept only if it matches.
  /// Each value is the hash of the downloaded file as GitHub lists it for the asset; for the .tgz that is the archive,
  /// not the binary inside (the release notes list the binary's hash).
  static const _cloudflaredVersion = '2026.11.2';
  static const _cloudflaredSha256 = {
    'cloudflared-windows-amd64.exe': '555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113',
    'cloudflared-darwin-arm64.tgz': 'f6d58eeec91ad1ec5fd1f7e4a587303772929b2625be5d24068033851c36ff55',
    'cloudflared-linux-amd64': '56f13335143ec0e22772963290683a84a04114a35ec64cbc794a4d39ff9bb8cf',
  };

  static String get _asset => Platform.isWindows
      ? 'cloudflared-windows-amd64.exe'
      : (Platform.isMacOS ? 'cloudflared-darwin-arm64.tgz' : 'cloudflared-linux-amd64');

  // The version is part of the file name, so a binary from another release is never picked up.
  static File get binary => File(p.join(AppPaths.settingsDir.path,
      Platform.isWindows ? 'cloudflared-$_cloudflaredVersion.exe' : 'cloudflared-$_cloudflaredVersion'));

  /// Downloads the pinned cloudflared release once (≈ 40 MB) into the app's folder.
  static Future<void> _ensureBinary(void Function(String) log) async {
    if (await binary.exists()) return;
    final asset = _asset;
    log('Downloading Cloudflare tunnel tool…');
    final url = 'https://github.com/cloudflare/cloudflared/releases/download/$_cloudflaredVersion/$asset';
    final r = await http.get(Uri.parse(url));
    if (r.statusCode != 200) throw Exception('download failed (${r.statusCode})');
    // Verify the downloaded bytes before anything is written, unpacked or run.
    if (sha256.convert(r.bodyBytes).toString() != _cloudflaredSha256[asset]) {
      throw Exception('Cloudflare tunnel tool failed its checksum; it was not installed');
    }
    await binary.parent.create(recursive: true);
    // Written under a temporary name and made executable first, so only a complete, runnable file gets the real name.
    final part = File('${binary.path}.part');
    if (asset.endsWith('.tgz')) {
      final tmp = await Directory.systemTemp.createTemp('cloudflared-unpack');
      try {
        final tgz = File(p.join(tmp.path, asset));
        await tgz.writeAsBytes(r.bodyBytes, flush: true);
        final x = await Process.run('tar', ['-xzf', tgz.path, '-C', tmp.path]);
        if (x.exitCode != 0) throw Exception('unpack failed');
        await File(p.join(tmp.path, 'cloudflared')).copy(part.path);
      } finally {
        await tmp.delete(recursive: true);
      }
    } else {
      await part.writeAsBytes(r.bodyBytes, flush: true);
    }
    if (!Platform.isWindows) {
      final c = await Process.run('chmod', ['+x', part.path]);
      if (c.exitCode != 0) throw Exception('install failed');
    }
    await part.rename(binary.path);
  }

  Future<void> start() async {
    _wanted = true;
    if (_proc != null) return;
    if (!Account.signedIn) {
      status = 'Sign in to your WreckBox account first.';
      notifyListeners();
      return;
    }
    try {
      await server.start();
      await _ensureBinary((s) {
        status = s;
        notifyListeners();
      });
      status = 'Connecting…';
      notifyListeners();
      final proc = await Process.start(binary.path,
          ['tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:${PhoneSyncServer.port}']);
      _proc = proc;
      // cloudflared prints the quick-tunnel address on stderr.
      final found = Completer<String>();
      void scan(String line) {
        final m = RegExp(r'https://[a-z0-9-]+\.trycloudflare\.com').firstMatch(line);
        if (m != null && !found.isCompleted) found.complete(m.group(0));
      }
      proc.stderr.transform(utf8.decoder).transform(const LineSplitter()).listen(scan);
      proc.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen(scan);
      proc.exitCode.then((_) {
        _proc = null;
        url = null;
        _heartbeat?.cancel();
        status = _wanted ? 'Reconnecting…' : 'Off';
        notifyListeners();
        if (_wanted) Future.delayed(const Duration(seconds: 10), start); // dropped: bring it back
      });
      url = await found.future.timeout(const Duration(seconds: 45));
      await _register();
      _heartbeat?.cancel();
      _heartbeat = Timer.periodic(const Duration(minutes: 5), (_) => _register().catchError((_) {}));
      status = 'Reachable from anywhere';
      notifyListeners();
    } catch (e) {
      await stop(keepWanted: true);
      status = "Couldn't connect: $e"; // after stop(), which resets the status
      notifyListeners();
    }
  }

  Future<void> _register() async {
    await Account.registerComputer(name: 'WreckBox on ${Platform.localHostname}', platform: Platform.operatingSystem, url: url, syncToken: server.token);
    await Account.uploadLibrary(server.store).catchError((_) {}); // keep the account's copy current
  }

  Future<void> stop({bool keepWanted = false}) async {
    _wanted = keepWanted;
    _heartbeat?.cancel();
    _proc?.kill();
    _proc = null;
    url = null;
    status = 'Off';
    // Tell the account this computer is no longer reachable.
    if (Account.signedIn) {
      await Account.registerComputer(name: 'WreckBox on ${Platform.localHostname}', platform: Platform.operatingSystem).catchError((_) {});
    }
    notifyListeners();
  }
}
