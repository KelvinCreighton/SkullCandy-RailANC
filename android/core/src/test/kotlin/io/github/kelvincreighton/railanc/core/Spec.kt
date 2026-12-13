package io.github.kelvincreighton.railanc.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import java.io.File

/** The shared data in ../spec (path set by core/build.gradle.kts). */
object Spec {
    val dir: File = File(System.getProperty("railanc.spec") ?: "../../spec")

    fun file(path: String): File = File(dir, path)

    fun json(path: String): JsonElement = Json.parseToJsonElement(file(path).readText())
}
