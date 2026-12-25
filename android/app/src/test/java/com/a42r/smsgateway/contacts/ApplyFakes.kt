package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.heartbeat.HeartbeatPayload
import com.a42r.smsgateway.net.AccountOutcome
import com.a42r.smsgateway.net.ContactChangesOutcome
import com.a42r.smsgateway.net.ContactResultsOutcome
import com.a42r.smsgateway.net.ContactsPageOutcome
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.net.SignedJob
import com.a42r.smsgateway.net.TokenUpdateOutcome
import com.a42r.smsgateway.net.UploadItem
import java.io.File

/** A server that offers scripted pages (one list of pages per fresh pass) and records every posted batch. */
class ApplyApi : GatewayApi {
    /** Each element is the answer to one fetch, in order; when exhausted the answer is an empty page. */
    val fetches = ArrayDeque<ContactChangesOutcome>()
    val fetchCalls = mutableListOf<Pair<Int, String?>>()
    val posted = mutableListOf<List<ContactChangeResult>>()
    val postAnswers = ArrayDeque<ContactResultsOutcome>()
    var fetchThrow: Throwable? = null

    override suspend fun fetchContactChanges(limit: Int, cursor: String?): ContactChangesOutcome {
        fetchCalls += limit to cursor; fetchThrow?.let { throw it }
        return fetches.removeFirstOrNull() ?: ContactChangesOutcome.Ok(ContactChangesPage(emptyList(), null))
    }
    override suspend fun postContactChangeResults(results: List<ContactChangeResult>): ContactResultsOutcome {
        posted += results; return postAnswers.removeFirstOrNull() ?: ContactResultsOutcome.Ok
    }
    override suspend fun heartbeat(payload: HeartbeatPayload): HeartbeatOutcome = TODO()
    override suspend fun updateFcmToken(token: String): TokenUpdateOutcome = TODO()
    override suspend fun pullJob(): SignedJob? = TODO()
    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = TODO()
    override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<Contact>): ContactsPageOutcome = TODO()
    override suspend fun uploadMessages(items: List<UploadItem>): MessagesOutcome = TODO()
    override suspend fun syncCursor(): CursorOutcome = TODO()
    override suspend fun account(): AccountOutcome = TODO()
}

/** An in-memory address book: contacts by lookup key (with their raw contacts and rows), created contacts by client id. */
class FakeBook : ContactsBook {
    var edit = true
    val contacts = LinkedHashMap<String, ContactHandle>()
    val byClient = LinkedHashMap<String, String>()
    val batches = mutableListOf<List<ProviderOp>>()
    var throwOnExecute: Throwable? = null
    var nextKey = "new-key-1"
    /** Called after a batch was applied but before the caller records anything: the place to simulate a crash. */
    var afterExecute: (() -> Unit)? = null

    override fun canEdit() = edit
    /** Keys that now resolve to a contact with a different key (merged, re-created): [resolve] says Stale. */
    val stale = mutableSetOf<String>()
    override fun resolve(key: String): KeyLookup = when {
        key in stale -> KeyLookup.Stale
        else -> contacts[key]?.let { KeyLookup.Found(it) } ?: KeyLookup.Gone
    }
    override fun findByClientId(clientId: String): String? = byClient[clientId]
    override fun execute(ops: List<ProviderOp>): String? {
        throwOnExecute?.let { throw it }
        batches += ops
        val raw = ops.filterIsInstance<ProviderOp.InsertRaw>().firstOrNull()
        val key = raw?.let { nextKey.also { k -> byClient[raw.sourceId.removePrefix(ContactOpBuilder.SOURCE_PREFIX)] = k } }
        ops.filterIsInstance<ProviderOp.DeleteRaw>().forEach { d -> contacts.entries.removeIf { e -> e.value.rawContacts.any { it.id == d.rawContactId } } }
        afterExecute?.invoke()
        return key
    }
}

fun contactHandle(raw: Long = 1, vararg rows: Pair<Long, String>) =
    ContactHandle(listOf(RawRef(raw, null, null)), rows.map { DataRowRef(it.first, raw, it.second) })

fun applyVectors(): kotlinx.serialization.json.JsonObject {
    val f = File("../../docs/test-vectors-contacts-apply.json").takeIf { it.exists() } ?: File("docs/test-vectors-contacts-apply.json")
    return kotlinx.serialization.json.Json.parseToJsonElement(f.readText()) as kotlinx.serialization.json.JsonObject
}
