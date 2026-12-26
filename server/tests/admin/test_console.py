"""Admin console: users, devices, privacy, audit log."""
import json

from smsgw.db.repos import Device, Sim

from e2e_helpers import DeviceClient, google_link, pair_device


def _csrf(c):
    return {"X-CSRF-Token": c.get("/api/v1/auth/csrf").json["csrf_token"]}


def _cloud(env, uid="g-1", status="active", email=None):
    return env.ns.repos.accounts.create(f"firebase:{uid}", status=status, google_link=google_link(uid), now=2000,
                                        email=email, email_verified=bool(email))


def test_users_list_filters_local_and_cloud(env):
    env.user("localone")
    env.user("localtwo")
    _cloud(env, "g-1", email="g1@example.com")
    _cloud(env, "g-2", status="pending")
    a = env.admin
    allu = a.get("/api/v1/admin/users").json
    assert {u["type"] for u in allu["users"]} == {"local", "cloud"}
    assert allu["smtp_configured"] in (True, False) and allu["total"] == 5     # boss + 2 local + 2 cloud
    cloud = a.get("/api/v1/admin/users?type=cloud").json["users"]
    assert len(cloud) == 2 and all(u["type"] == "cloud" for u in cloud)
    local = a.get("/api/v1/admin/users?type=local").json["users"]
    assert {u["username"] for u in local} == {"boss", "localone", "localtwo"}
    pend = a.get("/api/v1/admin/users?status=pending").json["users"]
    assert len(pend) == 1 and pend[0]["type"] == "cloud"
    q = a.get("/api/v1/admin/users?q=g1@exam").json["users"]
    assert len(q) == 1 and q[0]["email"] == "g1@example.com"
    assert len(a.get("/api/v1/admin/users?q=LOCALT").json["users"]) == 1
    p1 = a.get("/api/v1/admin/users?page=1&page_size=2").json
    p3 = a.get("/api/v1/admin/users?page=3&page_size=2").json
    assert len(p1["users"]) == 2 and len(p3["users"]) == 1 and p1["total"] == 5
    assert a.get("/api/v1/admin/users?type=bogus").status_code == 400
    u = next(x for x in allu["users"] if x["username"] == "boss")
    assert u["totp_enabled"] is False and "device_count" in u and "last_seen_ts" in u


def test_block_user_stops_sessions_tokens_devices_webhooks(env):
    c, csrf, dev = env.user_with_device("alice")
    raw = c.post("/api/v1/tokens", headers=csrf, json={"scopes": ["send", "read"]}).json["token"]
    assert c.post("/api/v1/webhooks", headers=csrf, json={"url": "https://hooks.example.com/x",
                                                          "events": ["message.sent"]}).status_code == 201
    assert c.get("/api/v1/devices").status_code == 200
    bearer = {"Authorization": f"Bearer {raw}"}
    assert env.app.test_client().get("/api/v1/devices", headers=bearer).status_code == 200
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200
    alice = env.account("alice")
    r = env.admin.post(f"/api/v1/admin/users/{alice.id}/block", headers=env.acsrf)
    assert r.status_code == 200
    assert env.account("alice").status == "disabled"
    assert c.get("/api/v1/devices").status_code == 401                            # session dead
    assert env.app.test_client().get("/api/v1/devices", headers=bearer).status_code == 401   # token dead
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 401           # device dead
    assert env.app.test_client().post("/api/v1/auth/login", json={"username": "alice",
                              "password": "correct horse battery"}).status_code == 401
    # webhooks of a blocked owner do not fire
    hook_calls = len(env.hook.calls)
    env.app.extensions["scheduler"].tick(env.clock.t + 5)
    assert len(env.hook.calls) == hook_calls
    # unblock restores everything
    assert env.admin.post(f"/api/v1/admin/users/{alice.id}/unblock", headers=env.acsrf).status_code == 200
    assert env.account("alice").status == "active"
    assert env.app.test_client().get("/api/v1/devices", headers=bearer).status_code == 200
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200


def test_block_only_applies_to_active_and_unblock_to_disabled(env):
    pend = _cloud(env, "g-9", status="pending")
    assert env.admin.post(f"/api/v1/admin/users/{pend.id}/block", headers=env.acsrf).status_code == 409
    assert env.admin.post(f"/api/v1/admin/users/{pend.id}/unblock", headers=env.acsrf).status_code == 409
    assert env.admin.post("/api/v1/admin/users/nope/block", headers=env.acsrf).status_code == 404


def test_delete_user_requires_typed_confirmation_and_cascades(env):
    c, csrf, dev = env.user_with_device("alice")
    c.post("/api/v1/tokens", headers=csrf, json={"scopes": ["send"]})
    c.post("/api/v1/webhooks", headers=csrf, json={"url": "https://hooks.example.com/x", "events": ["message.sent"]})
    assert c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "hi"}).status_code == 202
    dev.post("/api/v1/device/messages", {"messages": [{"device_msg_id": "m1", "direction": "in",
             "address": "+61400000001", "body": "secret body", "sim_subscription_id": 1, "ts_ms": 1}]})
    alice = env.account("alice")
    repos = env.ns.repos
    url = f"/api/v1/admin/users/{alice.id}"
    assert env.admin.delete(url, headers=env.acsrf).status_code == 422
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "wrong"}).status_code == 422
    assert env.account("alice") is not None
    r = env.admin.delete(url, headers=env.acsrf, json={"confirm": "alice"})
    assert r.status_code == 200
    assert env.account("alice") is None
    assert repos.devices.list_for_account(alice.id) == []
    assert repos.tokens.list_for_account(alice.id) == []
    assert repos.webhooks.list_for_account(alice.id) == []
    assert repos.jobs.list_for_account(alice.id) == []
    assert repos.messages.list_for_account(alice.id) == []
    assert repos.devices.get(dev.device_id) is None
    assert c.get("/api/v1/devices").status_code == 401
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "alice"}).status_code == 404


def test_delete_cloud_user_confirms_with_email_or_username(env):
    g = _cloud(env, "g-7", email="g7@example.com")
    url = f"/api/v1/admin/users/{g.id}"
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "nobody"}).status_code == 422
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "g7@example.com"}).status_code == 200


def test_cannot_block_or_delete_self_or_last_admin(env):
    from smsgw.identity import hash_password
    me = env.account("boss")
    r = env.admin.post(f"/api/v1/admin/users/{me.id}/block", headers=env.acsrf)
    assert r.status_code == 409 and r.json["error"] == "cannot_modify_self"
    r = env.admin.delete(f"/api/v1/admin/users/{me.id}", headers=env.acsrf, json={"confirm": "boss"})
    assert r.status_code == 409 and r.json["error"] == "cannot_modify_self"
    assert env.account("boss").status == "active"
    # with a second admin, each may block/delete the OTHER one (never themselves, so one active admin always remains)
    env.ns.repos.accounts.create("second", role="admin", status="active", now=1,
                                 password_hash=hash_password("correct horse battery", 1000))
    c2 = env.app.test_client()
    h2 = {"X-CSRF-Token": c2.post("/api/v1/auth/login", json={"username": "second",
                                  "password": "correct horse battery"}).json["csrf_token"]}
    sec = env.account("second")
    assert c2.post(f"/api/v1/admin/users/{sec.id}/block", headers=h2).json["error"] == "cannot_modify_self"
    assert c2.post(f"/api/v1/admin/users/{me.id}/block", headers=h2).status_code == 200
    assert env.admin.get("/api/v1/admin/users").status_code == 401                # boss is blocked now
    assert c2.delete(f"/api/v1/admin/users/{sec.id}", headers=h2, json={"confirm": "second"}).status_code == 409
    assert env.account("second").status == "active"
    assert c2.post(f"/api/v1/admin/users/{me.id}/unblock", headers=h2).status_code == 200


def test_block_device_rejects_deviceauth_and_unblock_restores(env):
    c, csrf, dev = env.user_with_device("alice")
    assert c.put("/api/v1/account/default-device", json={"device_id": dev.device_id}, headers=csrf).status_code == 200
    jid = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "hello"}).json["jobs"][0]["id"]
    n_fcm = len(env.fcm.calls)
    r = env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/block", headers=env.acsrf)
    assert r.status_code == 200
    assert env.ns.repos.devices.get(dev.device_id).status == "blocked"
    assert dev.post("/api/v1/device/heartbeat", {"battery": 5}).status_code == 401
    assert dev.post("/api/v1/device/jobs/pull").status_code == 401
    assert env.ns.repos.jobs.get(jid).state == "failed" and env.ns.repos.jobs.get(jid).failure_reason == "device_blocked"
    # no doorbell / probe for a blocked device
    c.post(f"/api/v1/devices/{dev.device_id}/probe", headers=csrf)
    assert len(env.fcm.calls) == n_fcm
    assert c.get("/api/v1/devices").json["devices"][0]["status"] == "blocked"
    # unblock restores access, not the failed job
    assert env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/unblock", headers=env.acsrf).status_code == 200
    assert env.ns.repos.devices.get(dev.device_id).status == "active"
    assert dev.post("/api/v1/device/heartbeat", {"battery": 5}).status_code == 200
    assert env.ns.repos.jobs.get(jid).state == "failed"
    assert env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/unblock", headers=env.acsrf).status_code == 409


def test_remove_device_cascades(env):
    c, csrf, dev = env.user_with_device("alice")
    dev.post("/api/v1/device/messages", {"messages": [{"device_msg_id": "m1", "direction": "in",
             "address": "+61400000001", "body": "hello", "sim_subscription_id": 1, "ts_ms": 1}]})
    c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x", "device_id": dev.device_id})
    url = f"/api/v1/admin/devices/{dev.device_id}"
    assert env.admin.delete(url, headers=env.acsrf).status_code == 422
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "nope"}).status_code == 422
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "Pixel"}).status_code == 200
    repos = env.ns.repos
    assert repos.devices.get(dev.device_id) is None
    alice = env.account("alice")
    assert repos.jobs.list_for_account(alice.id) == [] and repos.messages.list_for_account(alice.id) == []
    assert repos.devices.list_sims(dev.device_id) == []
    assert dev.post("/api/v1/device/heartbeat", {"battery": 5}).status_code == 401
    assert env.account("alice") is not None
    assert env.admin.delete(url, headers=env.acsrf, json={"confirm": "Pixel"}).status_code == 404


def test_user_detail_lists_devices_without_sim_numbers(env):
    c, csrf, dev = env.user_with_device("alice")
    dev.post("/api/v1/device/heartbeat", {"battery": 77, "app_version": "1.2.3"})
    alice = env.account("alice")
    d = env.admin.get(f"/api/v1/admin/users/{alice.id}").json
    assert d["user"]["username"] == "alice" and d["user"]["device_count"] == 1
    dv = d["devices"][0]
    assert dv["name"] == "Pixel" and dv["battery"] == 77 and dv["app_version"] == "1.2.3" and dv["sim_count"] == 1
    assert dv["status"] in ("online", "stale") and dv["last_heartbeat_ts"]
    assert env.admin.get("/api/v1/admin/users/nope").status_code == 404


def test_admin_never_sees_message_content_or_sim_numbers_or_secrets(env):
    c, csrf, dev = env.user_with_device("alice")
    dev.post("/api/v1/device/messages", {"messages": [{"device_msg_id": "m1", "direction": "in",
             "address": "+61400000001", "body": "TOP-SECRET-BODY", "sim_subscription_id": 1, "ts_ms": 1}]})
    c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "OUTBOUND-SECRET"})
    tok = c.post("/api/v1/tokens", headers=csrf, json={"scopes": ["send"], "label": "tl"}).json["token"]
    hook = c.post("/api/v1/webhooks", headers=csrf, json={"url": "https://hooks.example.com/PRIVATE-PATH",
                                                         "events": ["message.sent"]}).json
    code = c.post("/api/v1/devices/pair", headers=csrf).json["code"]
    alice = env.account("alice")
    blobs = [env.admin.get(p).get_data(as_text=True) for p in (
        "/api/v1/admin/users", f"/api/v1/admin/users/{alice.id}", "/api/v1/admin/overview",
        "/api/v1/admin/audit", "/api/v1/admin/auth", "/api/v1/admin/fcm", "/api/v1/admin/email",
        "/admin/users", f"/admin/users/{alice.id}", "/admin/settings")]
    blobs.append(env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/block", headers=env.acsrf).get_data(as_text=True))
    big = "\n".join(blobs)
    for secret in ("TOP-SECRET-BODY", "OUTBOUND-SECRET", "+61400000009", "+61412345678", "+61400000001", tok,
                   "PRIVATE-PATH", hook["secret"], code, dev.auth):
        assert secret not in big, secret


def test_audit_log_written_for_each_admin_mutation_without_secrets(env):
    c, csrf, dev = env.user_with_device("alice")
    alice, boss = env.account("alice"), env.account("boss")
    a, h = env.admin, env.acsrf
    object.__setattr__(env.ns.services.settings, "fcm_service_account", None)    # the key is stored via the API here (Task 29: a file source answers 409 file_sourced)
    env.ns.fcm.invalidate()
    a.post(f"/api/v1/admin/devices/{dev.device_id}/block", headers=h)
    a.post(f"/api/v1/admin/devices/{dev.device_id}/unblock", headers=h)
    a.post(f"/api/v1/admin/users/{alice.id}/block", headers=h)
    a.post(f"/api/v1/admin/users/{alice.id}/unblock", headers=h)
    a.put("/api/v1/admin/auth", headers=h, json={"signup_enabled": False})
    sa = {"type": "service_account", "project_id": "proj-2", "private_key": "PRIVATE-KEY-MATERIAL", "client_email": "a@b.iam"}
    a.put("/api/v1/admin/fcm", headers=h, json={"service_account": sa})
    a.put("/api/v1/admin/email", headers=h, json={"host": "smtp.example.com", "port": 587, "from": "x@example.com",
                                                    "password": "SMTP-PASSWORD-123", "security": "starttls"})
    a.delete("/api/v1/admin/fcm", headers=h, json={"confirm": "reset"})
    env.ns.repos.accounts.create("bob", status="active", now=1)
    a.delete(f"/api/v1/admin/users/{alice.id}", headers=h, json={"confirm": "alice"})
    rows = a.get("/api/v1/admin/audit").json["entries"]
    actions = [r["action"] for r in rows]
    for want in ("device.block", "device.unblock", "user.block", "user.unblock", "user.delete",
                 "settings.auth.update", "settings.fcm.update", "settings.fcm.reset", "settings.email.update"):
        assert want in actions, (want, actions)
    assert all(r["actor_id"] == boss.id for r in rows)
    text = json.dumps(rows)
    for secret in ("PRIVATE-KEY-MATERIAL", "SMTP-PASSWORD-123", "smtp.example.com", "proj-2"):
        assert secret not in text
    assert rows[0]["ts"] >= rows[-1]["ts"]                                      # newest first
    f = a.get("/api/v1/admin/audit?action=user.block").json["entries"]
    assert [r["action"] for r in f] == ["user.block"] and f[0]["target_id"] == alice.id
    assert len(a.get("/api/v1/admin/audit?limit=2").json["entries"]) == 2


def test_audit_page_and_overview(env):
    env.user_with_device("alice")
    ov = env.admin.get("/api/v1/admin/overview").json
    assert ov["users"]["local"] >= 2 and ov["devices"]["online"] + ov["devices"]["stale"] == 1
    assert set(ov["users"]) >= {"local", "cloud", "pending", "blocked"}
    assert set(ov["devices"]) >= {"online", "stale", "unreachable", "blocked"}
    assert ov["services"]["fcm"] is True and ov["services"]["smtp"] is False and ov["services"]["firebase_auth"] is False
    assert "queued_jobs" in ov
