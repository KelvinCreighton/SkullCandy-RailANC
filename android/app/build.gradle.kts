// The RailANC Android app. The protocol itself lives in :core (plain Kotlin, shared tests in ../spec).
import java.util.Properties

plugins {
    id("com.android.application")
    kotlin("plugin.compose") version "2.4.0"
}

// The signing key lives outside the repository (../../keystore next to the checkout, or RAILANC_KEYSTORE_PROPS).
// Without it the build is signed with this computer's debug key, which can't update an installed release.
val keystoreProps = (System.getenv("RAILANC_KEYSTORE_PROPS")?.let { file(it) } ?: rootProject.file("../../keystore/keystore.properties"))
    .takeIf { it.exists() }
    ?.let { f -> Properties().apply { f.inputStream().use { load(it) } } to f.parentFile }

android {
    namespace = "io.github.kelvincreighton.railanc"
    compileSdk = 37

    defaultConfig {
        applicationId = "io.github.kelvincreighton.railanc"
        minSdk = 33 // Android 13: the companion-device and notification APIs auto-apply needs
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
    }

    signingConfigs {
        if (keystoreProps != null) {
            create("release") {
                val (p, dir) = keystoreProps
                storeFile = File(dir, p.getProperty("storeFile"))
                storePassword = p.getProperty("storePassword")
                keyAlias = p.getProperty("keyAlias")
                keyPassword = p.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }

    buildFeatures { compose = true }

    // The shared profiles and frames ship inside the app: built-in profiles, and the EQ self-check.
    sourceSets.getByName("main").assets.srcDir(rootProject.file("../spec"))
    androidResources { ignoreAssetsPatterns += listOf("!peq.json", "!README.md", "<dir>conversations") }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging { resources.excludes += setOf("META-INF/*.version", "kotlin/**", "DebugProbesKt.bin") }

    dependenciesInfo {
        // no Google-encrypted dependency blob in the APK (F-Droid style, reproducible)
        includeInApk = false
        includeInBundle = false
    }
}

dependencies {
    implementation(project(":core"))
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation(platform("androidx.compose:compose-bom:2025.11.01"))
    implementation("androidx.compose.material3:material3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    testImplementation(kotlin("test-junit"))
    testImplementation("junit:junit:4.13.2")
}
