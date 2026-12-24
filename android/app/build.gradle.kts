import java.util.Properties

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
val displayVersionName = if (branch.isEmpty() || branch == "main" || branch == "master") {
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
        applicationId = "com.a42r.smsgateway"
        minSdk = 26
        targetSdk = 36
        versionCode = appVersionCode
        versionName = stableVersionName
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
            isMinifyEnabled = false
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
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
}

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
}
