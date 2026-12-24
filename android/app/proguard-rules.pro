# R8 is enabled for release. Libraries (Hilt, WorkManager, kotlinx.serialization, Firebase, OkHttp) ship consumer rules.
# Components the framework instantiates by name from the manifest or by WorkManager reflection:
-keep class com.a42r.smsgateway.work.*Worker { <init>(android.content.Context, androidx.work.WorkerParameters); }
-keep class com.a42r.smsgateway.sms.SmsResultReceiver
-keep class com.a42r.smsgateway.fcm.GatewayMessagingService
# Serializable ledger / FCM option models are reflected by kotlinx.serialization plugin-generated serializers (consumer rules keep them);
# keep line numbers out of the release stack traces but keep the file names for debugging.
-keepattributes SourceFile,LineNumberTable
-dontwarn org.slf4j.**
