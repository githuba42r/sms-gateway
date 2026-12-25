import json

from smsgw.db.repos import Device

from .conftest import auth

HB = "/api/v1/device/heartbeat"


def hb(client, dsign, **body):
    raw = json.dumps(body).encode()
    return client.post(HB, data=raw, headers=dsign(HB, raw))


def mkdev(repos, account, did, **kw):
    kw.setdefault("created_ts", 1000)
    return repos.devices.create(Device(id=did, account_id=account.id, name=did, **kw))


# ---- status ----
def test_status_transitions(devsvc, repos, device, clock):
    repos.devices.update_heartbeat(device.id, int(clock.t))
    cur = lambda: repos.devices.get(device.id)  # noqa: E731
    assert devsvc.status(cur(), clock.t) == "online"
    assert devsvc.status(cur(), clock.t + 7200) == "online"          # exactly 2x default
    assert devsvc.status(cur(), clock.t + 7201) == "stale"
    repos.devices.update_heartbeat(device.id, int(clock.t), interval_s=600)
    assert devsvc.status(cur(), clock.t + 1200) == "online"
    assert devsvc.status(cur(), clock.t + 1201) == "stale"
    repos.devices.update_status(device.id, "unreachable")
    assert devsvc.status(cur(), clock.t) == "unreachable"
    repos.devices.update_status(device.id, "unregistered")
    assert devsvc.status(cur(), clock.t) == "unregistered"
    repos.devices.update_status(device.id, "revoked")
    assert devsvc.status(cur(), clock.t) == "revoked"


def test_never_heartbeated_is_stale(devsvc, repos, account, clock):
    d = mkdev(repos, account, "fresh")
    assert devsvc.status(d, clock.t) == "stale"


# ---- heartbeat ----
def test_heartbeat_updates_fields_and_returns_interval(client, dsign, repos, device, clock):
    clock.t += 50
    r = hb(client, dsign, battery=77, network="wifi", app_version="1.2", unrestricted_battery=True,
           interval_s=900)
    assert r.status_code == 200
    assert r.json == {"server_time": int(clock.t), "interval_s": 900, "account": {"display": "al…"}}
    d = repos.devices.get(device.id)
    assert (d.battery, d.network, d.app_version, d.unrestricted_battery) == (77, "wifi", "1.2", True)
    assert d.last_heartbeat_ts == int(clock.t) and d.heartbeat_interval_s == 900


def test_heartbeat_default_interval(client, dsign, settings):
    assert hb(client, dsign, battery=1).json["interval_s"] == settings.heartbeat_default_s


def test_heartbeat_updates_sims(client, dsign, repos, device, services):
    r = hb(client, dsign, sims=[{"subscription_id": 5, "number": "+61400000001", "label": "H2"},
                                {"subscription_id": 9, "number": "+61400000002", "label": "New"}])
    assert r.status_code == 200
    sims = {s.subscription_id: s for s in repos.devices.list_sims(device.id)}
    assert set(sims) == {5, 9}                     # sub 3 removed
    assert sims[5].is_default and not sims[9].is_default   # default preserved for sub 5
    assert sims[5].label == "H2"
    assert services.crypto.decrypt(sims[9].number_enc, device.id.encode()) == b"+61400000002"
    assert repos.devices.get(device.id).default_sim == 5      # unset phone default: the flagged SIM that survived (task 49)


def test_heartbeat_without_sims_keeps_sims(client, dsign, repos, device):
    hb(client, dsign, battery=10)
    assert len(repos.devices.list_sims(device.id)) == 2


def test_heartbeat_validation(client, dsign):
    for bad in ({"battery": 101}, {"battery": -1}, {"battery": True}, {"interval_s": 59},
                {"interval_s": 86401}, {"network": 5}, {"unrestricted_battery": "yes"},
                {"sims": "x"}, {"sims": [{"subscription_id": "a"}]}):
        assert hb(client, dsign, **bad).status_code == 400, bad


def test_heartbeat_clears_unreachable_and_offline_flag(client, dsign, repos, device):
    repos.devices.update_status(device.id, "unreachable")
    repos.devices.set_offline_notified(device.id, True)
    assert hb(client, dsign, battery=50).status_code == 200
    d = repos.devices.get(device.id)
    assert d.status == "active" and d.offline_notified is False


def test_heartbeat_requires_device_auth(client):
    assert client.post(HB, json={}).status_code == 401


# ---- device auth rejection ----
def test_device_auth_rejects_revoked_and_unregistered(client, dsign, repos, device):
    for st in ("revoked", "unregistered"):
        repos.devices.update_status(device.id, st)
        assert hb(client, dsign, battery=1).status_code == 401, st
    repos.devices.update_status(device.id, "unreachable")
    assert hb(client, dsign, battery=1).status_code == 200


# ---- probe ----
def test_probe_rings_ping_and_records(client, token, bell, repos, device, clock):
    r = client.post(f"/api/v1/devices/{device.id}/probe", headers=auth(token))
    assert r.status_code == 202
    (did, typ, pid), = bell.rings
    assert (did, typ) == (device.id, "ping") and pid.startswith("ping-")
    assert repos.devices.get(device.id).probe_sent_ts == int(clock.t)


def test_probe_503_when_not_configured(client, token, bell, device):
    bell.is_configured = False
    assert client.post(f"/api/v1/devices/{device.id}/probe", headers=auth(token)).status_code == 503


def test_probe_owner_only_and_scope(client, services, repos, device, bell):
    other = repos.accounts.create("bob", status="active", now=1)
    tok = services.tokens.issue_token(other.id, {"send"}, None, "t")
    assert client.post(f"/api/v1/devices/{device.id}/probe", headers=auth(tok)).status_code == 404
    mine = services.tokens.issue_token(device.account_id, {"read"}, None, "t")
    assert client.post(f"/api/v1/devices/{device.id}/probe", headers=auth(mine)).status_code == 403
    assert bell.rings == []


def test_probe_unanswered_becomes_unreachable(devsvc, repos, device, events, clock, bell):
    devsvc.probe(repos.devices.get(device.id))
    clock.t += 59
    devsvc.sweep_probes(clock.t)
    assert repos.devices.get(device.id).status == "active" and events.events == []
    clock.t += 2
    devsvc.sweep_probes(clock.t)
    assert repos.devices.get(device.id).status == "unreachable"
    assert events.events == [("device.offline", {"device_id": device.id,
                                                  "account_id": device.account_id})]
    devsvc.sweep_probes(clock.t + 100)            # no repeat
    assert len(events.events) == 1


def test_probe_answered_by_heartbeat_not_unreachable(client, dsign, devsvc, repos, device, events, clock):
    devsvc.probe(repos.devices.get(device.id))
    clock.t += 10
    hb(client, dsign, battery=5)
    clock.t += 100
    devsvc.sweep_probes(clock.t)
    assert repos.devices.get(device.id).status == "active" and events.events == []


# ---- offline sweep ----
def test_offline_event_fires_once(devsvc, repos, device, events, clock):
    devsvc.sweep_offline(clock.t)
    assert events.events == []                    # online
    clock.t += 7201
    devsvc.sweep_offline(clock.t)
    devsvc.sweep_offline(clock.t + 500)
    assert events.events == [("device.offline", {"device_id": device.id,
                                                  "account_id": device.account_id})]
    repos.devices.update_heartbeat(device.id, int(clock.t))   # back online re-arms
    clock.t += 7201
    devsvc.sweep_offline(clock.t)
    assert len(events.events) == 2


def test_offline_not_refired_after_probe_unreachable(devsvc, repos, device, events, clock):
    devsvc.probe(repos.devices.get(device.id))
    clock.t += 7300
    devsvc.sweep_probes(clock.t)
    devsvc.sweep_offline(clock.t)
    assert len(events.events) == 1


# ---- listing ----
def test_list_devices_decrypts_sims(client, services, repos, device, account, clock):
    sim_num = services.crypto.encrypt(b"+61411111111", device.id.encode())
    from smsgw.db.repos import Sim
    repos.devices.replace_sims(device.id, [Sim(device.id, 5, sim_num, "Home", True)])
    repos.devices.set_default_sim(device.id, 5)
    repos.accounts.set_default_device(account.id, device.id)
    repos.devices.update_heartbeat(device.id, int(clock.t), battery=40)
    tok = services.tokens.issue_token(account.id, {"read"}, None, "t")
    r = client.get("/api/v1/devices", headers=auth(tok))
    assert r.status_code == 200
    d, = r.json["devices"]
    assert d["id"] == device.id and d["status"] == "online" and d["battery"] == 40
    assert d["default_sim"] == 5 and d["is_default"] is True
    assert d["sims"] == [{"subscription_id": 5, "number": "+61411111111", "label": "Home",
                          "is_default": True, "mms_max_bytes": None}]          # MMS: carrier limit, unknown here


def test_list_needs_read_scope_and_restricted_token_isolation(client, services, repos, device, account):
    mkdev(repos, account, "dev2")
    send_only = services.tokens.issue_token(account.id, {"send"}, None, "t")
    assert client.get("/api/v1/devices", headers=auth(send_only)).status_code == 403
    restricted = services.tokens.issue_token(account.id, {"read", "send"}, "dev2", "t")
    assert [d["id"] for d in client.get("/api/v1/devices", headers=auth(restricted)).json["devices"]] == ["dev2"]
    assert client.patch(f"/api/v1/devices/{device.id}", json={"name": "x"},
                        headers=auth(restricted)).status_code == 404
    assert client.post(f"/api/v1/devices/{device.id}/probe", headers=auth(restricted)).status_code == 404
    assert client.delete(f"/api/v1/devices/{device.id}", headers=auth(restricted)).status_code == 404
    assert client.put("/api/v1/account/default-device", json={"device_id": "dev2"},
                      headers=auth(restricted)).status_code == 403


def test_list_only_own_devices(client, services, repos, device):
    other = repos.accounts.create("bob", status="active", now=1)
    mkdev(repos, other, "bobdev")
    tok = services.tokens.issue_token(device.account_id, {"read"}, None, "t")
    assert [d["id"] for d in client.get("/api/v1/devices", headers=auth(tok)).json["devices"]] == [device.id]


# ---- patch ----
def test_patch_name_and_default_sim(client, token, repos, device):
    r = client.patch(f"/api/v1/devices/{device.id}", json={"name": "Renamed", "default_sim": 3},
                     headers=auth(token))
    assert r.status_code == 200
    d = repos.devices.get(device.id)
    assert d.name == "Renamed" and d.default_sim == 3
    assert {s.subscription_id: s.is_default for s in repos.devices.list_sims(device.id)} == {3: True, 5: False}
    assert client.patch(f"/api/v1/devices/{device.id}", json={"default_sim": None},
                        headers=auth(token)).status_code == 200
    assert repos.devices.get(device.id).default_sim is None


def test_patch_rejects_unknown_sim_and_bad_name(client, token, device):
    for body in ({"default_sim": 99}, {"name": ""}, {"name": 5}, {"default_sim": "3"}):
        assert client.patch(f"/api/v1/devices/{device.id}", json=body,
                            headers=auth(token)).status_code == 400, body


def test_patch_default_flag(client, token, repos, device, account):
    assert client.patch(f"/api/v1/devices/{device.id}", json={"default": True},
                        headers=auth(token)).status_code == 200
    assert repos.accounts.get(account.id).default_device_id == device.id


# ---- default device ----
def test_default_device_must_belong_to_account(client, token, repos, device, account):
    other = repos.accounts.create("bob", status="active", now=1)
    mkdev(repos, other, "bobdev")
    assert client.put("/api/v1/account/default-device", json={"device_id": "bobdev"},
                      headers=auth(token)).status_code == 404
    assert repos.accounts.get(account.id).default_device_id is None
    assert client.put("/api/v1/account/default-device", json={"device_id": device.id},
                      headers=auth(token)).status_code == 200
    assert repos.accounts.get(account.id).default_device_id == device.id
    assert client.put("/api/v1/account/default-device", json={"device_id": None},
                      headers=auth(token)).status_code == 200
    assert repos.accounts.get(account.id).default_device_id is None


# ---- unpair ----
def test_unpair_removes_the_row_and_the_phone_gets_device_unknown(client, token, dsign, repos, device, account):
    repos.accounts.set_default_device(account.id, device.id)
    r = client.delete(f"/api/v1/devices/{device.id}", headers=auth(token))
    assert r.status_code == 200 and r.json["ok"] is True
    assert repos.devices.get(device.id) is None                      # Task 43: hard delete, not a revoked husk
    assert repos.accounts.get(account.id).default_device_id is None
    r = hb(client, dsign, battery=1)
    assert r.status_code == 401 and r.json == {"error": "device_unknown"}


# ---- fix round 1 ----
def test_pending_disabled_cannot_heartbeat(client, dsign, repos, device):
    for st in ("pending", "disabled"):
        repos.devices.update_status(device.id, st)
        assert hb(client, dsign, battery=1).status_code == 401, st
        assert repos.devices.get(device.id).status == st


def test_unreachable_heartbeat_becomes_active(client, dsign, repos, device):
    repos.devices.update_status(device.id, "unreachable")
    assert hb(client, dsign, battery=1).status_code == 200
    assert repos.devices.get(device.id).status == "active"


def _job(repos, device, jid, state):
    from smsgw.db.repos import Job
    return repos.jobs.create(Job(id=jid, account_id=device.account_id, device_id=device.id,
                                 to_enc=b"t", to_blind="b", text_enc=b"x", state=state,
                                 created_ts=1, updated_ts=1))


def test_unpair_deletes_pending_jobs_with_the_device(client, token, repos, device):
    _job(repos, device, "jq", "queued")
    assert client.delete(f"/api/v1/devices/{device.id}", headers=auth(token)).status_code == 200
    assert repos.jobs.get("jq") is None


def test_restricted_token_cannot_patch_default_flag(client, services, repos, device, account):
    tok = services.tokens.issue_token(account.id, {"send"}, device.id, "t")
    assert client.patch(f"/api/v1/devices/{device.id}", json={"default": True},
                        headers=auth(tok)).status_code == 403
    assert repos.accounts.get(account.id).default_device_id is None


def test_heartbeat_removing_default_sim_clears_it(client, dsign, repos, device):
    repos.devices.set_default_sim(device.id, 5)
    hb(client, dsign, sims=[{"subscription_id": 3, "number": "1", "label": "W"}])
    assert repos.devices.get(device.id).default_sim == 3      # re-selected: the first SIM (task 49)
    assert [s.is_default for s in repos.devices.list_sims(device.id)] == [True]


def test_heartbeat_sets_null_default_to_first_reported_sim(client, dsign, repos, device):
    repos.devices.set_default_sim(device.id, None)
    hb(client, dsign, sims=[{"subscription_id": 5}, {"subscription_id": 3}])
    assert repos.devices.get(device.id).default_sim == 5          # task 49: first reported
    assert [s.subscription_id for s in repos.devices.list_sims(device.id) if s.is_default] == [5]


def test_sweep_probe_does_not_overwrite_racing_heartbeat(devsvc, repos, device, clock, monkeypatch):
    devsvc.probe(repos.devices.get(device.id))
    stale_view = repos.devices.get(device.id)
    clock.t += 100
    repos.devices.update_heartbeat(device.id, int(clock.t))     # lands after the listing
    monkeypatch.setattr(repos.devices, "list_by_status", lambda st: [stale_view])
    assert devsvc.sweep_probes(clock.t) == 0
    assert repos.devices.get(device.id).status == "active"


def test_sweep_boundaries(devsvc, repos, device, events, clock):
    devsvc.probe(repos.devices.get(device.id))
    devsvc.sweep_probes(clock.t + 60)
    assert repos.devices.get(device.id).status == "active"          # exactly 60 s: not yet
    devsvc.sweep_probes(clock.t + 61)
    assert repos.devices.get(device.id).status == "unreachable"
    events.events.clear()
    repos.devices.update_status(device.id, "active")
    repos.devices.set_offline_notified(device.id, False)
    repos.devices.update_heartbeat(device.id, int(clock.t))
    devsvc.sweep_offline(clock.t + 7200)                            # exactly 2x interval
    assert events.events == []
    devsvc.sweep_offline(clock.t + 7201)
    assert len(events.events) == 1


def test_migration_down_up_on_sqlite(tmp_path):
    from alembic import command
    from sqlalchemy import inspect
    from smsgw.db.engine import alembic_config, make_engine, run_migrations
    url = f"sqlite:///{tmp_path / 'm.db'}"
    run_migrations(url)
    command.downgrade(alembic_config(url), "0001")
    e = make_engine(url)
    assert "probe_sent_ts" not in {c["name"] for c in inspect(e).get_columns("devices")}
    e.dispose()
    run_migrations(url)
    e = make_engine(url)
    assert {"probe_sent_ts", "offline_notified"} <= {c["name"] for c in inspect(e).get_columns("devices")}
    e.dispose()


# ---- Task 45: masked account in the heartbeat reply ----
def test_heartbeat_reply_has_masked_account(client, dsign, account):
    r = hb(client, dsign)
    assert r.status_code == 200
    assert r.json["account"]["display"].endswith("…")
    assert account.id not in r.get_data(as_text=True)


def test_heartbeat_reply_account_prefers_email(client, dsign, repos, account):
    repos.accounts.set_email(account.id, "zed.person@example.com", verified=True)
    assert hb(client, dsign).json["account"] == {"display": "ze…@example.com"}
