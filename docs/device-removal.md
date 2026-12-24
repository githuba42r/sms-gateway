# Removing a device

Devices page, trash/unlink button, opens an in-page confirmation (tick "I understand", Cancel or Escape aborts) and then calls
`DELETE /api/v1/devices/{id}` with `{"confirm":"remove"}`. Revoke and Delete are the same action; the row is always deleted.

1. The server rings a best-effort `unpair` doorbell (one attempt, 5 s timeout, no retries). The phone wipes its pairing on receipt.
2. The device row is hard-deleted whatever its status, with SIMs, jobs, messages, synced contacts, bound webhooks and bound API tokens.
   The audit entry `device.remove` (with `phone_notified`) is the only trace.
3. The answer says whether the phone was notified: `phone_notified: true`, or `false` with `reason` `fcm_unconfigured`, `push_failed`
   (error, timeout or FCM refusal) or `not_pushable` (no FCM token, FCM said unregistered, device blocked).

If the phone was not notified it still resets itself: its next signed call gets `401 device_unknown` (or `device_revoked`), and the
app wipes its pairing. Generic 401s (clock skew, bad signature, blocked) never wipe. Contract and security notes:
[api.md, Device authentication errors](api.md#device-authentication-errors). Vectors for the doorbell: `test-vectors-unpair.json`
(regenerate with `python server/tests/crypto/vectors_unpair.py`).

Admin "Block" is separate and reversible: the row stays (status `blocked`), the phone gets the generic 401.
Admin "Remove device" (type the name) also rings `unpair` first and then deletes.
