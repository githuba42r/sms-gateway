package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseGateway

class FakeStore : PairingStore {
    var current: Pairing? = null
    override var lastError: String? = null
    override fun load() = current
    override fun save(pairing: Pairing) { current = pairing }
    var clearFails = false
    override fun clear(): Boolean { if (clearFails) return false; current = null; return true }
}

class FakeSigner : DeviceSigner {
    val log = mutableListOf<String>()
    val signed = mutableListOf<String>()
    var exists = false
    override fun generate(): String { log += "generate"; exists = true; return "PUBPEM" }
    override fun sign(data: ByteArray): String { signed += String(data); return "SIG(" + String(data) + ")" }
    override fun delete() { log += "delete"; exists = false }
    override fun hasKey() = exists
}

class FakeGateway : FirebaseGateway {
    val log = mutableListOf<String>()
    var options: FcmOptions? = null
    var token: String = "FCMTOKEN"
    var tokenError: Throwable? = null
    override fun currentOptions() = options
    override fun initialize(options: FcmOptions) { log += "init:${options.projectId}"; this.options = options }
    override suspend fun fetchToken(): String { log += "token"; tokenError?.let { throw it }; return token }
    override suspend fun deleteToken() { log += "deleteToken" }
    override fun deleteApp() { log += "deleteApp"; options = null }
}

class FakeApi : PairingApi {
    var response: Result<RegisterResponse> = Result.success(RegisterResponse("dev1", "smsgwd_x", "cHVzaA=="))
    val requests = mutableListOf<Pair<String, RegisterRequest>>()
    var bootstrapBody: String = ""
    var bootstrapError: Throwable? = null
    val bootstrapCalls = mutableListOf<String>()
    override suspend fun bootstrap(serverUrl: String): String {
        bootstrapCalls += serverUrl; bootstrapError?.let { throw it }; return bootstrapBody
    }
    override suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse {
        requests += serverUrl to request
        return response.getOrThrow()
    }
}

class FakeSims(var sims: List<SimInfo> = emptyList()) : SimReader {
    override fun read() = sims
}
