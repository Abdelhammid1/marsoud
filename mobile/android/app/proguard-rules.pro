# MARSOUD-MOBILE-REALTIME-SCREENS-01 (ب7) — R8 keep rules.
# Flutter engine / embedding entry points.
-keep class io.flutter.app.** { *; }
-keep class io.flutter.plugin.** { *; }
-keep class io.flutter.util.** { *; }
-keep class io.flutter.view.** { *; }
-keep class io.flutter.** { *; }
-keep class io.flutter.plugins.** { *; }
-dontwarn io.flutter.embedding.**
# Firebase (core + messaging) — reflection/ServiceLoader entry points.
-keep class com.google.firebase.** { *; }
-keep class com.google.android.gms.** { *; }
-dontwarn com.google.firebase.**
-dontwarn com.google.android.gms.**
# Local notifications receivers referenced from the manifest.
-keep class com.dexterous.flutterlocalnotifications.** { *; }
-dontwarn com.dexterous.flutterlocalnotifications.**
# Geolocator platform interface.
-keep class com.baseflow.geolocator.** { *; }
-dontwarn com.baseflow.geolocator.**
# Kotlin coroutines / metadata.
-keepattributes Signature, InnerClasses, EnclosingMethod
-keepattributes RuntimeVisibleAnnotations, RuntimeVisibleParameterAnnotations
-dontwarn kotlinx.coroutines.**
