package io.github.kelvincreighton.railanc.ui

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.FileProvider
import io.github.kelvincreighton.railanc.ApplyService
import io.github.kelvincreighton.railanc.Bt
import io.github.kelvincreighton.railanc.CompanionLink
import io.github.kelvincreighton.railanc.PairingLog
import io.github.kelvincreighton.railanc.Store
import io.github.kelvincreighton.railanc.core.Profile
import io.github.kelvincreighton.railanc.rail
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    /** Whether Android still has the companion link auto-apply needs (re-pairing the earbuds removes it). */
    private val linked = MutableStateFlow(true)
    private lateinit var permissions: ActivityResultLauncher<Array<String>>

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val app = rail
        val pi = packageManager.getPackageInfo(packageName, 0)
        app.earbuds.selfCheck(pi.longVersionCode)

        permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            app.scope.launch { app.earbuds.refresh() }
        }
        if (!Bt.hasPermission(this)) askPermissions()

        setContent {
            val dark = isSystemInDarkTheme()
            val ctx = LocalContext.current
            MaterialTheme(colorScheme = if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)) {
                Surface(Modifier.fillMaxSize()) {
                    val st by app.earbuds.state.collectAsState()
                    val last by app.store.last.collectAsState()
                    val autoApply by app.store.autoApply.collectAsState()
                    val isLinked by linked.collectAsState()
                    val profile by app.store.profile.collectAsState()
                    var showDevices by remember { mutableStateOf(false) }

                    val linkLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { r ->
                        if (r.resultCode == Activity.RESULT_OK) {
                            checkLink()
                            app.store.setAutoApply(true) // the onLinked callback writes the note
                        } else {
                            toast("Auto-apply needs that permission; it stays off.")
                        }
                    }
                    val importLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
                        if (uri == null) return@rememberLauncherForActivityResult
                        try {
                            val text = contentResolver.openInputStream(uri)!!.bufferedReader().use { it.readText() }
                            val p = Profile.fromToml(text)
                            val problems = p.check()
                            if (problems.isNotEmpty()) toast("That profile has problems: ${problems.first()}")
                            else {
                                app.store.saveProfile(p)
                                toast("Profile imported. Tap Apply now to send it.")
                            }
                        } catch (e: Exception) {
                            toast("Couldn't read that file: ${e.message}")
                        }
                    }
                    val exportLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/toml")) { uri ->
                        if (uri == null) return@rememberLauncherForActivityResult
                        contentResolver.openOutputStream(uri)?.use { it.write(app.store.profileText().toByteArray()) }
                        toast("Profile saved.")
                    }

                    val actions = object : Actions {
                        override fun retry() { app.scope.launch { app.earbuds.refresh() } }
                        override fun chooseDevice() { showDevices = true }
                        override fun applyNow() { app.scope.launch { app.earbuds.apply("button") } }
                        override fun forceApply() { app.scope.launch { app.earbuds.apply("force", force = true) } }
                        override fun changeProfile(p: Profile, part: Profile) = app.earbuds.changeProfile(p, part)
                        override fun startWith(p: Profile) = app.store.saveProfile(p)
                        override fun setNoise(mode: String) = app.earbuds.setNoise(mode)
                        override fun importProfile() = importLauncher.launch(arrayOf("*/*"))
                        override fun exportProfile() = exportLauncher.launch("railanc-profile.toml")
                        override fun shareLog() = share()
                        override fun askPermissions() = this@MainActivity.askPermissions()

                        override fun setAutoApply(on: Boolean) {
                            if (!on) {
                                app.store.setAutoApply(false)
                                return
                            }
                            val address = app.store.address ?: return toast("Choose your earbuds first.")
                            if (CompanionLink.isLinked(this@MainActivity, address)) {
                                checkLink()
                                app.store.setAutoApply(true)
                                return
                            }
                            CompanionLink.link(
                                this@MainActivity, address,
                                onPrompt = { linkLauncher.launch(IntentSenderRequest.Builder(it).build()) },
                                onLinked = {
                                    checkLink()
                                    app.store.setAutoApply(true)
                                    app.logs.note("linked to the earbuds as their companion app; auto-apply on")
                                },
                                onFailure = { toast("Android couldn't link RailANC to the earbuds: $it") },
                            )
                        }
                    }

                    androidx.compose.foundation.layout.Box(Modifier.safeDrawingPadding().verticalScroll(rememberScrollState())) {
                        Screen(
                            st = st, last = last, autoApply = autoApply, linked = isLinked, profile = profile,
                            builtIns = app.store.builtInProfiles(), loadBuiltIn = app.store::builtInProfile, factory = Store.FACTORY,
                            version = pi.versionName ?: "",
                            selfCheck = app.earbuds::selfCheckResult,
                            devices = ::pairedNames,
                            pickDevice = { address -> Bt.device(this@MainActivity, address)?.let { app.earbuds.choose(it) } },
                            a = actions, showDevices = showDevices, setShowDevices = { showDevices = it },
                        )
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        rail.earbuds.screenVisible = true
        checkLink()
        rail.scope.launch { PairingLog.snapshot(this@MainActivity, "RailANC opened", always = true) }
        rail.scope.launch { rail.earbuds.refresh() }
    }

    override fun onStop() {
        rail.earbuds.screenVisible = false
        super.onStop()
    }

    private fun checkLink() {
        linked.value = rail.store.address?.let { CompanionLink.isLinked(this, it) } ?: true
        if (linked.value) ApplyService.clearUnlinked(this)
    }

    private fun askPermissions() =
        permissions.launch(arrayOf(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS))

    @SuppressLint("MissingPermission")
    private fun pairedNames(): List<Pair<String, String>> = Bt.paired(this).map { it.address to (it.name ?: it.address) }

    private fun toast(text: String) = runOnUiThread { Toast.makeText(this, text, Toast.LENGTH_LONG).show() }

    private fun share() {
        val file = rail.logs.bundle()
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_STREAM, uri)
            .putExtra(Intent.EXTRA_SUBJECT, "RailANC log").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        startActivity(Intent.createChooser(send, "Share the RailANC log"))
    }
}
