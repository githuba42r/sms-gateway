package com.a42r.smsgateway.ui

import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import com.a42r.smsgateway.R
import com.a42r.smsgateway.data.Pairing

/** What a settings page needs; built once by the shell. */
class SettingsEnv(
    val pairing: Pairing, val state: UiState, val hb: HeartbeatUi,
    val vm: PairViewModel, val hvm: HeartbeatViewModel,
)

/** One settings page: a drawer entry and the screen it opens. [id] is persisted, so never rename one. */
class SettingsPage(val id: String, @StringRes val titleRes: Int, val content: @Composable (SettingsEnv) -> Unit)

/**
 * The page list as data: the drawer and the navigation are generated from it, so adding a page is one entry here.
 * Task 42 adds the "contacts" entry (title string + content composable) after "limits"; nothing else changes.
 */
object SettingsPages {
    val all: List<SettingsPage> = listOf(
        SettingsPage("setup", R.string.page_setup) { SetupPage(it) },
        SettingsPage("heartbeat", R.string.page_heartbeat) { HeartbeatPage(it) },
        SettingsPage("messages", R.string.page_messages) { MessagesPage(it) },
        SettingsPage("limits", R.string.page_limits) { LimitsPage(it) },
        SettingsPage("signin", R.string.page_signin) { SignInPage(it) },
        SettingsPage("server", R.string.page_server) { ServerPage(it) },
        SettingsPage("about", R.string.page_about) { AboutPage(it) },
    )

    fun byId(id: String?): SettingsPage? = all.firstOrNull { it.id == id }
}

/** Pure navigation model: main screen (current == null) or one page. [savedId] is what survives rotation and process death. */
class SettingsNav private constructor(val current: SettingsPage?) {
    constructor() : this(null)

    val onMain get() = current == null
    val drawerEntries: List<SettingsPage> get() = SettingsPages.all
    val savedId: String? get() = current?.id

    fun open(id: String): SettingsNav = SettingsPages.byId(id)?.let { SettingsNav(it) } ?: this
    fun back(): SettingsNav = SettingsNav(null)

    companion object {
        fun restore(savedId: String?): SettingsNav = SettingsPages.byId(savedId)?.let { SettingsNav(it) } ?: SettingsNav(null)
    }
}
