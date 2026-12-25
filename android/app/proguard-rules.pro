# R8 is enabled for release. Libraries (Hilt, WorkManager, kotlinx.serialization, Firebase, OkHttp) ship consumer rules.
# Components the framework instantiates by name from the manifest or by WorkManager reflection:
-keep class com.a42r.smsgateway.work.*Worker { <init>(android.content.Context, androidx.work.WorkerParameters); }
-keep class com.a42r.smsgateway.sms.SmsResultReceiver
-keep class com.a42r.smsgateway.sms.SmsReceiver
# Room: room-runtime's consumer rules keep the generated GatewayDb_Impl / OutboxDao_Impl (found by name at runtime).
-keep class com.a42r.smsgateway.fcm.GatewayMessagingService
# Serializable ledger / FCM option models are reflected by kotlinx.serialization plugin-generated serializers (consumer rules keep them);
# Keep source file names and line numbers in release stack traces (retrace them with build/outputs/mapping/release/mapping.txt).
-keepattributes SourceFile,LineNumberTable
-dontwarn org.slf4j.**
# Secure-storage self-heal (data/SecureKv.kt StoreFailure): library exception classes it recognises keep their names (it matches them
# by reference too, but `describe()` logs and the name fallback need the real name). Pinned by StoreFailureKeepRulesTest.
-keepnames class com.google.crypto.tink.shaded.protobuf.InvalidProtocolBufferException
# Readable exception names in every release log line that prints a class name (cheap: names only, no members kept).
-keepnames class * extends java.lang.Throwable
# Release builds drop debug and verbose logging (timing and metadata for logcat readers); info, warn and error stay.
-assumenosideeffects class android.util.Log {
    public static int d(...);
    public static int v(...);
}
