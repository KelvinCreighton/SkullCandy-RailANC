package io.github.kelvincreighton.railanc

import android.content.Context
import android.os.Build
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Every conversation with the earbuds, one file per session, the newest 30 kept. Lines read like the Linux
 * version's logs ("TX [cmd nv_read] 05 5A ..."), so a log can become a shared test vector (docs/CONTRIBUTING.md).
 */
class Logs(private val context: Context) {
    private val dir = File(context.filesDir, "logs").apply { mkdirs() }
    private var current: File? = null
    private val stamp = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US)
    private val clock = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)

    @Synchronized
    fun begin(label: String) {
        current = File(dir, "${stamp.format(Date())}-${label.replace(Regex("[^a-z0-9-]"), "-")}.log").apply {
            writeText("== ${clock.format(Date())} $label\n")
        }
        dir.listFiles()?.sortedBy { it.name }?.dropLast(30)?.forEach { it.delete() }
    }

    @Synchronized
    fun line(text: String) {
        val f = current ?: File(dir, "${stamp.format(Date())}-app.log").also { current = it }
        f.appendText(text + "\n")
    }

    @Synchronized
    fun end() {
        current = null
    }

    /** A note outside any session (the self-check, auto-apply decisions). */
    @Synchronized
    fun note(text: String) {
        File(dir, "app-notes.txt").apply {
            if (length() > 200_000) writeText("")
            appendText("${clock.format(Date())} $text\n")
        }
    }

    /** The pairing diary (PairingLog). Its own file, so it goes back weeks: the newest 200 KB or so. */
    @Synchronized
    fun pairing(text: String) {
        File(dir, "pairing.txt").apply {
            if (length() > 400_000) writeText("(older lines dropped)\n" + readText().takeLast(200_000).substringAfter("\n"))
            appendText("${clock.format(Date())} $text\n")
        }
    }

    /** One text file with the device facts and the newest sessions, for sharing. */
    fun bundle(): File {
        val out = File(context.cacheDir, "share").apply { mkdirs() }.let { File(it, "railanc-log.txt") }
        val sb = StringBuilder()
        val pi = context.packageManager.getPackageInfo(context.packageName, 0)
        sb.append("RailANC ${pi.versionName} (${pi.longVersionCode}) on Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT}), ")
            .append("${Build.MANUFACTURER} ${Build.MODEL}\nwritten ${clock.format(Date())}\n\n")
        sb.append("== profile\n").append(context.rail.store.profileText()).append("\n")
        File(dir, "pairing.txt").takeIf { it.exists() }?.let { sb.append("== pairing\n").append(it.readText().takeLast(100_000)).append("\n") }
        File(dir, "app-notes.txt").takeIf { it.exists() }?.let { sb.append("== notes\n").append(it.readText().takeLast(20_000)).append("\n") }
        dir.listFiles { f -> f.name.endsWith(".log") }?.sortedBy { it.name }?.takeLast(15)?.forEach {
            sb.append(it.readText()).append("\n")
        }
        out.writeText(sb.toString())
        return out
    }
}
