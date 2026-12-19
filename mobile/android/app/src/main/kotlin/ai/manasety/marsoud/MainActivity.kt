package ai.manasety.marsoud

import io.flutter.embedding.android.FlutterFragmentActivity

// MARSOUD-MOBILE-BIOMETRIC-FIX-01 (2026-12-19) — local_auth on
// Android requires a FragmentActivity host; with plain
// FlutterActivity authenticate() throws no_fragment_activity and
// the fingerprint toggle could never turn on.
class MainActivity : FlutterFragmentActivity()
