// RailANC for Android. Two modules:
//   core  plain Kotlin, no Android parts: the protocol (mirrors linux/railanc), tested against ../spec
//   app   the Android app: Bluetooth connection, auto-apply on connect, the screen, the tile
buildscript {
    repositories {
        google()
        mavenCentral()
    }
    dependencies {
        classpath("com.android.tools.build:gradle:9.1.1")
        classpath(kotlin("gradle-plugin", version = "2.4.0"))
    }
}
