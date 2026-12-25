package com.a42r.smsgateway.ui

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * UI state that is read from slow places (plain and encrypted prefs, system services): [load] always runs on [io], never on the caller's
 * (main) thread. [state] starts at [initial] and each [refresh] replaces it with a fresh [load]. Refreshes run one at a time in call order,
 * so an older read can never overwrite a newer one. [before] runs on [io] first (work that must precede the read).
 */
class AsyncState<T>(
    initial: T,
    private val scope: CoroutineScope,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val before: () -> Unit = {},
    private val load: () -> T,
) {
    private val _state = MutableStateFlow(initial)
    val state: StateFlow<T> = _state.asStateFlow()
    private val order = Mutex()

    fun refresh() {
        scope.launch {
            order.withLock {
                val next = withContext(io) { try { before() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { }; load() }
                _state.value = next
            }
        }
    }
}
