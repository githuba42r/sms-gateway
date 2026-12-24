package com.a42r.smsgateway

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.lifecycle.lifecycleScope
import com.a42r.smsgateway.ui.GatewayApp
import com.a42r.smsgateway.ui.PairViewModel
import dagger.hilt.android.AndroidEntryPoint
import java.io.File

@AndroidEntryPoint
class MainActivity : ComponentActivity() {
    private val vm: PairViewModel by viewModels()

    override fun onResume() { super.onResume(); vm.refreshStatus() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (BuildConfig.DEBUG) {
            // Debug-only FCM probe: `adb shell run-as com.a42r.smsgateway sh -c 'cat > files/dev-fcm.json' < local-dev-pairing.json`
            File(filesDir, "dev-fcm.json").takeIf { it.exists() }?.let { vm.devProbe(it.readText()) }
        }
        setContent {
            MaterialTheme(colorScheme = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()) {
                Surface { GatewayApp(vm) }
            }
        }
    }
}
