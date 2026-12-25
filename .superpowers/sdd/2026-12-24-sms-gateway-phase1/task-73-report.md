# Task 73: remaining Android findings

Branch `feature/phase1`, not pushed. Only `android/` and `docs/android.md` were touched (plus this report). No adb, nothing installed.
Verification: `./gradlew testDebugUnitTest assembleDebug assembleRelease checkReleaseHasNoDebugCode lintDebug --offline` -> BUILD SUCCESSFUL.
994 unit tests, 0 failures. `checkReleaseHasNoDebugCode`: apk clean, aab clean. Lint: 0 errors, 0 warnings (was 16 warnings).

## Findings

| Finding | Status | Test | Ruling / note |
|---|---|---|---|
| M6 MMS late download | fixed | `MmsScannerTest` (late by id, seeding, fallback, bounded pages) | Second watermark `in_mms_live_id`, seeded from the date scan (never walks old rows); `MmsSource.headsAfterId` (null = unsupported -> old date window). At most 40 pages per query per scan. |
| L1 app icon | fixed | lint | Adaptive icon (vector foreground from logo.svg, cream background, monochrome layer), `mipmap-anydpi`. |
| L5 huge text part | fixed | `MmsScannerTest.aBoundedTextReadStopsAtTheCap` | Part query no longer has `text`; each text part is read alone, and on any failure as a 64 KiB capped stream. |
| UseKtx x12 | fixed | lint | `toUri`, `Bitmap.scale`; the 4 `edit().commit()` sites keep the commit result: targeted `@SuppressLint("UseKtx")` with comment. |
| PluralsCandidate x2 | fixed | lint | `interval_other` and `history_done` are plurals. |
| HardwareIds | fixed (suppressed) | lint | Targeted `@SuppressLint("HardwareIds")` with comment (hashed and salted). |
| HeartbeatViewModel.read() on main | fixed | `AsyncStateTest` | New `AsyncState` (IO load, ordered refreshes); `setInterval` commits off main. First frame shows `HeartbeatUi.EMPTY`. |
| PairViewModel tests | partly fixed | `PairErrorsTest` | The error wording is extracted to `PairErrors` and tested. A full ViewModel test needs ~10 concrete collaborators plus Context and static WorkScheduler: not cheap, deferred. |
| `doorbell_auth_decided` on store failure | fixed | `DoorbellAuthTest.aRingThatCouldNotBeStored...` | Now `doorbell_auth_store_unavailable`; `auth_decided` stays for the real "already answered" case. Settings/ledger untouched. |
| Approval FLAG_SECURE | fixed | none (window flag; S25 check) | Ruling: set unconditionally (debug screencap of that screen is black too). |
| L6 TLS pinning | deferred | | Ruling: no pin — self-hosted servers use arbitrary certificates; a pin would break valid setups — cost if wrong: WebPKI-only confidentiality for inbound data (as today). Documented in docs/android.md. |
| L7 blank sender | not done | | Ruling: leave — both fixes relax or redesign an existing check — cost if wrong: a legacy pairing with empty `fcm_sender` drops doorbells until re-paired (edge case). |
| L8 no default SIM | deferred | | Needs the "Ask every time" device behaviour; no timings added without a device. |
| L9 StrongBox sign cost | deferred | | Measure on the S25 first. |
| L10 play-services await | deferred | | New dependency not in the offline cache. |
| N1, N2, N4, N5, N6 | deferred | | Acceptable per review; N4 needs a security review. |
| Old fixture `phone-auth-vectors-fixture.json` | left | | Nothing references it; `rm` is denied, delete it by hand. |

## S25 verification checklist (what changed)

1. **M6.** Turn on aeroplane mode, receive an MMS from another phone, wait over 40 minutes, then turn data on and let the messages app download it. Within a few minutes the MMS must reach the server. If not, the Samsung provider reuses the notification row id: then only history finds late MMS (the old behaviour). Debug log `mms stored count=` shows it.
2. **L5.** Receive an MMS with a very long text part (over 100 KB) if a sender can produce one: the scan must keep working and the body is cut at 5,000 characters.
3. **Icon.** The launcher shows the bubble-and-signal icon, round and themed (Android 13+) variants look right.
4. **FLAG_SECURE.** Open a sign-in request: a screenshot is refused or black, and the recents thumbnail is blank.
5. **Main screen.** The heartbeat card briefly empty at start, then filled; changing the interval and "Send heartbeat now" still work with no jank.
6. **Interval and history texts.** "Every 1 hour" style rows and the "Last upload ... skipped" line still read correctly (plurals).
7. **Counter.** Optional: a sign-in push before first unlock shows `doorbell_auth_store_unavailable` in the counters, not `doorbell_auth_decided`.
