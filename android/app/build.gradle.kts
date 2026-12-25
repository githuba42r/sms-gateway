import java.util.Properties
import java.util.zip.ZipFile

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
}

// version.properties at the repository root represents the main-branch release;
// feature-branch builds never edit it and display "<next patch>-rc.N" instead.
val versionProps = Properties().apply {
    val f = rootProject.file("../version.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}
val vMajor = versionProps.getProperty("MAJOR")?.toIntOrNull() ?: 0
val vMinor = versionProps.getProperty("MINOR")?.toIntOrNull() ?: 1
val vPatch = versionProps.getProperty("PATCH")?.toIntOrNull() ?: 0
val appVersionCode = versionProps.getProperty("VERSION_CODE")?.toIntOrNull() ?: 1
val stableVersionName = "$vMajor.$vMinor.$vPatch"

fun git(vararg args: String): Pair<Int, String> = try {
    val p = ProcessBuilder("git", *args).directory(rootProject.projectDir).redirectErrorStream(false).start()
    val out = p.inputStream.bufferedReader().readText().trim()
    p.waitFor() to out
} catch (_: Exception) { 1 to "" }

val branch = git("rev-parse", "--abbrev-ref", "HEAD").second
// CI release builds pass -Psmsgw.versionName=<tag version> (a detached tag checkout has no branch name to derive it from).
val versionNameOverride = (findProperty("smsgw.versionName") as String?)?.takeIf { it.isNotBlank() }
val displayVersionName = if (versionNameOverride != null) {
    versionNameOverride
} else if (branch.isEmpty() || branch == "main" || branch == "master") {
    stableVersionName
} else {
    val base = listOf("main", "master").firstOrNull { git("rev-parse", "--verify", "--quiet", it).first == 0 }
    val count = (if (base != null) git("rev-list", "--count", "HEAD", "^$base") else git("rev-list", "--count", "HEAD"))
        .second.toIntOrNull()?.coerceAtLeast(1) ?: 1
    "$vMajor.$vMinor.${vPatch + 1}-rc.$count"
}

val keystorePropertiesFile = rootProject.file("keystore.properties")
val keystoreProperties = Properties().apply {
    if (keystorePropertiesFile.exists()) keystorePropertiesFile.inputStream().use { load(it) }
}

android {
    namespace = "com.a42r.smsgateway"
    compileSdk = 36

    defaultConfig {
        // Default Firebase client options (JSON {projectId, applicationId, apiKey, gcmSenderId}) come from the gitignored
        // local.properties (`smsgw.defaultFcm=...`) or a Gradle property (-Psmsgw.defaultFcm=...). Never committed.
        // Empty means "no default": pairing then needs the server's `fcm` block (NoFcmOptions otherwise).
        val defaultFcm = (findProperty("smsgw.defaultFcm") as String?)
            ?: Properties().apply { rootProject.file("local.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) } }
                .getProperty("smsgw.defaultFcm").orEmpty()
        buildConfigField("String", "DEFAULT_FCM_JSON", "\"" + defaultFcm.trim().replace("\\", "\\\\").replace("\"", "\\\"") + "\"")
        applicationId = "com.a42r.smsgateway"
        minSdk = 26
        targetSdk = 36
        versionCode = appVersionCode
        versionName = versionNameOverride ?: stableVersionName
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        resValue("string", "version_display", displayVersionName)
    }

    signingConfigs {
        create("release") {
            if (keystorePropertiesFile.exists()) {
                storeFile = rootProject.file(keystoreProperties.getProperty("storeFile"))
                storePassword = keystoreProperties.getProperty("storePassword")
                keyAlias = keystoreProperties.getProperty("keyAlias")
                keyPassword = keystoreProperties.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (keystorePropertiesFile.exists()) signingConfig = signingConfigs.getByName("release")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    testOptions { unitTests.isReturnDefaultValues = true }
    // Room schema history (app/schemas, committed): MigrationTestHelper in androidTest reads it from the test APK's assets.
    sourceSets.getByName("androidTest").assets.srcDir("$projectDir/schemas")
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
}

// Every Room schema version is exported and committed: a version bump must ship a Migration tested against the old JSON.
ksp { arg("room.schemaLocation", "$projectDir/schemas") }

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)
    implementation(libs.hilt.navigation.compose)
    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    ksp(libs.androidx.room.compiler)
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.security.crypto)
    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    implementation(platform(libs.firebase.bom))
    implementation(libs.firebase.messaging)
    implementation(libs.play.services.code.scanner)

    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.kotlinx.serialization.json)
    debugImplementation(libs.androidx.ui.tooling)
    // Real-SQLite DAO tests and the Room migration scaffold (compiled by assembleDebugAndroidTest; run with connectedDebugAndroidTest).
    androidTestImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.room.testing)
}

// Release artifacts must not contain any debug-only probe code (src/debug). Scans every release APK and AAB (dex + manifest).
// Runs after assembleRelease and bundleRelease, and as part of `check` (which builds the release APK for it).
val checkReleaseHasNoDebugCode by tasks.registering {
    group = "verification"
    description = "Fails if a release APK/AAB mentions the debug-only FCM / doorbell / heartbeat probes."
    val outputs = listOf(layout.buildDirectory.dir("outputs/apk/release"), layout.buildDirectory.dir("outputs/bundle/release"))
    doLast {
        val needles = listOf("DebugDoorbellReceiver", "DebugFcmProbe", "DebugHeartbeatReceiver", "DebugProbeEntryPoint", "GwProbe", "dev-fcm.json", "devProbe")
        val files = outputs.flatMap { d -> d.get().asFile.takeIf { it.exists() }?.walkTopDown()?.filter { it.extension == "apk" || it.extension == "aab" }?.toList().orEmpty() }
        check(files.isNotEmpty()) { "no release APK or AAB found in ${outputs.map { it.get().asFile }}" }
        files.forEach { apk ->
            ZipFile(apk).use { zip ->
                zip.entries().asSequence().filter { it.name.endsWith(".dex") || it.name.endsWith("AndroidManifest.xml") }.forEach { e ->
                    val bytes = zip.getInputStream(e).readBytes()
                    val text8 = String(bytes, Charsets.ISO_8859_1); val text16 = String(bytes, Charsets.UTF_16LE)
                    needles.forEach { n ->
                        check(!text8.contains(n) && !text16.contains(n)) { "release APK ${apk.name} (${e.name}) contains debug-only reference '$n'" }
                    }
                }
            }
            println("checkReleaseHasNoDebugCode: ${apk.name} clean")
        }
    }
}
tasks.matching { it.name == "assembleRelease" || it.name == "bundleRelease" }.configureEach { finalizedBy(checkReleaseHasNoDebugCode) }
checkReleaseHasNoDebugCode.configure { mustRunAfter("assembleRelease", "bundleRelease") }
tasks.named("check") { dependsOn("assembleRelease", checkReleaseHasNoDebugCode) }
