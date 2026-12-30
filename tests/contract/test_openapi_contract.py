"""Selected exact contracts and drift ratchets between canonical OpenAPI and FastAPI.

The YAML file is the reviewed public contract. FastAPI's generated OpenAPI is a
runtime projection with OpenAPI 3.1 nullable/title noise and incomplete custom
exception metadata. Normalization below ignores only that framework noise.
Existing semantic drift is locked by category digests: changing either side
requires inspecting the printed normalized diff and intentionally updating the
corresponding ratchet, rather than regenerating YAML blindly.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}
ROOT_HEALTH_PATHS = {"/health", "/healthz", "/health/db"}
FRAMEWORK_SCHEMA_NOISE = {"description", "example", "examples", "title"}
AUTH_TRANSPORT_HEADERS = {"X-Admin-Token", "X-Simulator-Owner"}

# Exact semantic-debt ratchets. They intentionally fail even when drift shrinks,
# so every resolution is reviewed and the current/intended contract is recorded.
# 2026-10-07 / programme 033 A (item 5): 22 -> 23, count and digest move. The four `/admin/equivalents/{code}...` routes
# read the path code through `canonical_code` (any case), so the canon types the path parameter `EquivalentCodePath`
# (`^[A-Za-z0-9_]{1,16}$`) instead of the stored `EquivalentCode`. ONE entry enters: `POST .../integrity-hold/clear`,
# which carried the strict pattern on the generated side and no longer does (a malformed code is a 400 by the
# normaliser, not a 422 by a pattern; the other three never carried one, so the generated side states no pattern
# and the entry has the same shape as theirs). THREE entries change content: PATCH, DELETE and usage, canonical
# `pattern` `^[A-Z0-9_]{1,16}$` -> `^[A-Za-z0-9_]{1,16}$`. Measured with a scratch dump of the ledger on this tree
# (`.local-run/p033a/dump.py`, not committed): the new ledger minus the clear entry, with the canonical pattern of
# those three put back, hashes to the previous `09c00b95...cbe3` at count 22, so no other entry changed.
PARAMETER_SCHEMA_DRIFT_SHA256 = (
    "d3da4fe8d4632568355a861149a59bb27205e1eeab24bc79bd4c18b8ece9888e"
)
PARAMETER_SCHEMA_DRIFT_COUNT = 23
# 2026-08-23 / p011_t1101 (`F-011-2`): the eight Interact Mode operations were published, so
# they enter these dictionaries for the first time. The ratchet only ever walked operations the
# canon already declared, which is exactly why a money-moving surface could drift unmeasured.
#
# All three counts move by +8 - one entry per newly published operation - and every new entry
# reproduces a class already measured on older operations, verified pair by pair:
#   TRANSPORT_HEADER 59 -> 67  canon declares neither X-Admin-Token nor X-Simulator-Owner for
#                              these eight. It cannot: both are optional identity transports here,
#                              and the canonical policy guard below requires every declared
#                              X-Admin-Token to be `required: true`. Declaring it was tried and
#                              reverted.
#   SECURITY         59 -> 67  same cause - `_normalized_security` deliberately folds the transport
#                              headers in, so the same eight gaps surface a second time.
#   ERROR_RESPONSE   83 -> 91  the shared envelopes differ canon-vs-generated (`details` carries
#                              `additionalProperties: true` in the canon, `nullable: true` in the
#                              generated form). Pre-existing on ErrorEnvelope and
#                              SimulatorActionError alike; the eight inherit it by referencing them.
#
# What did NOT move is the point: SUCCESS 71, REQUEST 13, PARAMETER 22 are untouched, because the
# canon was written to state what the code really returns wherever it honestly could
# (`default: true` on `ok`, `minimum` on `cleared_cycles`/`hops`, the `max_depth` bounds).
#
# This is coverage growth, not a licence to raise a ratchet. Monotonicity holds for a FIXED set of
# compared operations; widening the denominator may raise a count only with a named, per-entry
# demonstration that no old entry got worse and each new one reproduces a measured class.
# Reconciling the shared envelopes globally would lower ERROR_RESPONSE, and is a separate slice:
# it touches every operation and needs its own measurement.
# 2026-09-14 / programme 015 step 5c: 67 -> 68, ONE entry enters and it is the new authorised operation
# `POST /admin/equivalents/{code}/integrity-hold/clear`: canon `X-Admin-Token` `required: true`,
# generated `required: false` - the class every admin operation already carries here. Measured by
# collecting the ledger, removing that one key and hashing the rest: the remainder's digest equals the
# previous `493a3f3d...502a2` and its count 67, so no old entry changed.
# 2026-09-24 / programme 018 T1806: 68 -> 66, TWO entries leave and none enters: both integrity
# repair operations (`POST /integrity/repair/net-mutual-debts`, `/cap-debts-to-trust-limits`) are
# removed from the application and the canon by the owner's decision of that day. Measured on both
# trees: the previous ledger minus those two keys hashes to the new digest, so no other entry changed.
# 2026-10-04 / programme 028 E6 (`F-028-44`, owner В-7): 66 -> 67. `GET /integrity/summary` enters (the participant-or-admin
# dependency's optional `X-Admin-Token`, absent from the canon - the class its siblings carried); the four admin-only
# integrity operations change content (canon `X-Admin-Token` `required: true`, generated `required: false`, as every
# admin operation here). Measured with a per-entry dump of every ledger on `4ed9f918` and on this tree (`.local-run/e6/dump_ledgers.py`, not
# committed): no other entry differs.
# 2026-10-07 / programme 032 S1: 67 -> 62, FIVE entries leave and none enters - the operator routes removed by the
# owner's decision of 2026-10-07 (032 F-5, F-6): `POST /admin/participants/{pid}/ban`, `/unban`, `GET`/`PATCH
# /admin/feature-flags`, `GET /admin/whoami`. Measured with a per-entry dump of every ledger on `44aac655` and on
# this tree (a scratch script, not committed): the new ledger plus the removed keys hashes to the previous digest,
# so no other entry changed.
# 2026-10-07 / programme 032 S5: 62 -> 58, FOUR entries leave and none enters - the admin routes removed by the owner's
# decision of 2026-10-07 (032 F-1, F-2, F-4, A-4): `GET /admin/incidents`, `POST /admin/transactions/{tx_id}/abort`, `GET /admin/trustlines/bottlenecks`,
# `GET /admin/clearing/cycles`. Measured with a per-entry dump of
# every ledger on `58876244` and on this tree (`.local-run/s5/dump_ledgers.py`, not committed): the base ledger minus
# the removed keys equals the new one entry by entry, so no other entry changed.
# 2026-10-16 / programme 042 S1 (`T4202`): 58 -> 56, TWO entries leave and none enters - the debug actions
# `POST /simulator/runs/{run_id}/actions/tx-once` and `/clearing-once`, removed by the owner's decision of 2026-10-16 (spec 042).
# Measured with a per-entry dump of every ledger on `1beb8670` and on this tree (`.local-run/p042-s1/dump_ledgers.py`,
# not committed): the base ledger minus the two keys equals the new one entry by entry.
# 2026-12-30 / 056: Production require_admin now declares its required header in generated OpenAPI.
TRANSPORT_HEADER_DRIFT_SHA256 = (
    "7f37638c63f056e6e25c13ba21ad810d076177b5553c59536d7c7ac402406533"
)
TRANSPORT_HEADER_DRIFT_COUNT = 33
# 2026-08-23 / p011_t1102, slice 5: count unchanged at 13, digest moves. Describing
# TrustLine.policy touches the create and update REQUEST bodies too - the same node is
# declared on all three schemas, and leaving one of the three vague would have been a
# worse contract than moving this digest.
# 2026-08-23 / p011_t1102 (`F-011-10`): count holds at 13, digest moves. The trustline policy
# request bodies declared `max_hop_usage` and `daily_limit` as `nullable: true` beside a `oneOf`,
# which admits no null at all - and validate_trustline_policy explicitly accepts null there
# (app/utils/validation.py:210-211). They now carry an explicit null branch.
#
# The count holding needed one change to the comparator, recorded because it is a change of
# instrument rather than of contract. `_drop_inert_nullable` now discards a `nullable` with no
# sibling `type`, the same way `title` is discarded: it asserts nothing on either side. Without
# it the two `Optional[Any]` seed bodies would have drifted permanently, canon `seed: {}` against
# generated `seed: {nullable: true}` - a difference the canon cannot answer, because the guard
# added in this slice forbids the canon from writing the form at all while FastAPI keeps emitting
# it. Measured: with the normalization the pair matches and the count returns to 13.
# 2026-08-24 / 012 second circle: count holds at 13, digest moves. `TrustLineCreateRequest.limit`
# and `TrustLineUpdateRequest.limit` are now typed `str` in pydantic, so the generated `limit`
# node moves from Decimal's `anyOf [number, string]` to the `type: string` the canon has declared
# all along (POST now matches the canon exactly; PATCH differs only by the `nullable: true` every
# Optional field carries). The two trustline entries stay in the drift set for their pre-existing
# `policy` differences only - no entry got worse. The retype is load-bearing: the service signs
# the client's limit string verbatim (a `Decimal` schema made the server verify against
# `str(Decimal)`'s respelling, so `"0.00000001"` was unsignable - E-012 second-circle review).
# 2026-08-25 / 012 S1 (Equivalent.precision narrowed to 0..8): count HOLDS at 13, digest moves.
# `POST /admin/equivalents` and `PATCH /admin/equivalents/{code}` are already in this dictionary
# and stay in it, for the difference they already had and nothing else: the canon writes
# `maximum` as an integer and FastAPI emits pydantic's `le` as a float, so the pair reads
# `8` against `8.0` today exactly as it read `18` against `18.0` before. Both sides moved
# together (`api/openapi.yaml` and `app/schemas/admin.py`), no entry was added, none removed,
# and no entry got worse - only the number recorded inside two existing entries changed.
# Measured: the two admin-equivalent entries are the only ones whose content differs from the
# previous digest.
# 2026-10-06 / programme 030 S5 (`T3005`, F-030-13): 13 -> 14. ONE entry enters, `DELETE /trustlines/{id}`, and ONE
# changes content, `PATCH /trustlines/{id}` (already here for its `policy` differences). Both sides gain the signed
# fields `operation`, `expected` (`TrustLineExpectedState`) and `issued_at`; the canon lists them in `required` and
# the generated schema does not: the same pydantic model is the argument of the service's unsigned internal path,
# whose callers do not carry them, so they are optional on the model and the service refuses a public body without
# them (400 `E005` `signed_payload_incomplete`). Measured with a per-entry dump of both ledgers on `d5764a39` and on
# this tree (`.local-run/s5/dump_ledgers.py`, not committed): no other entry differs; the base dump equals the
# previous `3dcb8cda...bcd5`, count 13.
# 2026-10-07 / programme 032 S5: 14 -> 13, ONE entry leave and none enters - the admin routes removed by the owner's
# decision of 2026-10-07 (032 F-1, F-2, F-4, A-4): `POST /admin/transactions/{tx_id}/abort`. Measured with a per-entry dump of
# every ledger on `58876244` and on this tree (`.local-run/s5/dump_ledgers.py`, not committed): the base ledger minus
# the removed keys equals the new one entry by entry, so no other entry changed.
# 2026-10-30 / programme 054 D-8, D-9 (054-E-11): count HOLDS at 13, digest moves. No entry enters or leaves;
# three existing entries change content and none got worse. `POST /admin/equivalents` and
# `PATCH /admin/equivalents/{code}` gain `symbol.maxLength: 16` on BOTH sides (the column is `String(16)`; a longer
# symbol was a 500 from the database, now a declared 422) and keep only the differences they already had.
# `PATCH /admin/config`: the generated side gains `required: [updates]`, which the canon has always declared, so the
# entry moves towards the canon and keeps only its `additionalProperties` difference. Measured with a per-entry dump of
# this ledger on `66f29397` and on this tree (not committed): those three leaf changes are the whole difference.
# 2026-10-30 / programme 054 E-16 (`/admin/config` part): count HOLDS at 13, digest moves. `PATCH /admin/config`
# gains `updates.minProperties: 1` on BOTH sides (canon and `Field(min_length=1)`); an empty `updates` was a 200 with
# an audit row about nothing, now a declared 422. The entry keeps only its `additionalProperties` difference; no other
# request schema is touched (the only other canon edit, 054-E-14, is an SSE event schema no request body references).
# 2026-12-30 / 056: Login adds auth_version and registration changes type and optional display_name.
REQUEST_SCHEMA_DRIFT_SHA256 = (
    "5d457f14af8420e41c04bdf178a2e8f7de1d67df8f429c9ebdfacce9b2cf3196"
)
REQUEST_SCHEMA_DRIFT_COUNT = 13
# 2026-08-20 / p007_unblock_f0071: MetricPoint.v became nullable on both sides
# (canonical YAML and generated schema) so "not measured" is distinguishable from
# a measured zero. The GET /simulator/runs/{run_id}/metrics entry already carried
# unrelated drift, so only its content changed; the entry count stays 71 and the
# normalized diff for `v` is identical on both sides.
# 2026-08-20 / p007_t713_t714: the canonical MetricSeriesKey enum gained
# `active_participants` and `active_trustlines`, the two series that were already
# measured, persisted and declared by the pydantic model. Only the canonical side
# of the GET /simulator/runs/{run_id}/metrics entry moved, and it moved towards
# the generated side: both now list the same seven keys. That entry still drifts
# for unrelated pre-existing reasons, so the entry count stays 71.
# 2026-08-20 / p007_t715: `MetricPoint.v` became a decimal string on both sides.
# Two of the seven series (`total_debt`, `clearing_volume`) are amounts in the
# selected equivalent, so they are money and stay exact decimal (AGENTS.md §8);
# the field is one type for all seven series because they come from one column.
# The normalized delta inside the GET /simulator/runs/{run_id}/metrics entry is
# exactly, on the canonical and the generated side alike:
#     "v": {"nullable": true, "type": "number"}
#  -> "v": {"nullable": true, "type": "string"}
# Both sides moved together, so this entry still drifts only for the unrelated
# pre-existing reasons, and the entry count stays 71.
# 2026-08-23 / p011_t1102 (`F-011-1`): 71 -> 69. Ban and unban stop answering "some object" and
# declare the two keys `_set_participant_status` really emits (`app/api/v1/admin.py:860`).
#
# The mechanism is worth stating, because the first attempt got it wrong: describing the CANON
# alone does not remove an entry. Both operations were already in this dictionary, and stayed in
# it with a different canonical half, because their handlers carry no `response_model` and the
# generated side was still empty. An entry leaves only when BOTH sides state the same shape.
#
# So the application declares it too - through `responses={200: {"model": ...}}`, never
# `response_model=`. That distinction is the whole reason this is safe: `responses` documents,
# while `response_model` would make FastAPI filter the handler output down to the declared
# fields, which is a wire change and forbidden here. Verified in isolation on this FastAPI
# version: with `responses=` a key absent from the model still reaches the client, with
# `response_model=` it is silently dropped.
# 2026-08-23 / p011_t1102, slice 2: 69 -> 64. The five operations whose bodies the application
# already described and the canon did not - clearing/cycles, incidents, participants,
# participants/stats, runs/active. Transcribed into the canon by hand, in the style of that
# document; generating it from `app.openapi()` is forbidden by this program's own Non-goals and
# was tried and thrown away earlier in the same session.
# 2026-08-23 / p011_t1102, slice 4: count stays 64, digest moves. InvariantResult.details and
# PaymentError.details now state their variants instead of `additionalProperties: true`, which
# changes five entries - GET /integrity/status, POST /integrity/verify and the three payments
# operations - without adding or removing any. They stay in this dictionary because the canon got
# more precise than the generated schema, not less: the pydantic side is `Dict[str, Any]`, and
# tightening it there would change response validation on the money routes, which this program
# does not do.
# 2026-08-23 / p011_t1102, slice 5: still 64, digest moves again. TrustLine.policy declares the
# five keys validate_trustline_policy allows, and the two stable integrity nodes state their key
# sets. Same reason as slice 4 for the count holding: the canon is now more precise than the
# generated schema, whose pydantic side is Dict[str, Any].
# 2026-08-23 / p011_t1102, slice 7: still 64, digest moves. The two admin graph reads describe
# their bodies, including honest item schemas for the three collections the response model types
# as `list[Any]` and therefore does not shape at all.
# 2026-08-23 / p011_t1102, slice 8: 64 -> 63, and the one that leaves is GET /admin/audit-log.
# The five admin money reads all declare a real `response_model`, so describing them in the canon
# alone was never going to be enough - what was left over after the canon caught up was measured
# operation by operation:
#   GET /admin/audit-log                       LEAVES. Its last two differences were canon gaps in
#                                              AdminAuditLogItem: `id`/`actor_id` are UUID columns
#                                              typed as UUID in the model, and the canon declared
#                                              them as bare strings.
#   GET /admin/trustlines                      remain, all four for the same reason: they serve
#   GET /admin/trustlines/bottlenecks          TrustLine, whose `policy` the canon describes key by
#   GET /admin/liquidity/summary               key while the model says Dict[str, Any] (slice 5),
#   GET /admin/participants/{pid}/metrics      and whose `equivalent` the canon constrains by
#                                              pattern. The last one also declares its six
#                                              conditional metric blocks as nullable, which the
#                                              generated schema does not say at all.
# Four trustline reads and the two graph reads change without leaving: `TrustLine` gained
# `updated_at`, which every read emits and the canon never declared, and its `required` grew from
# six names to the ten the model declares without a default.
# 2026-08-23 / p011_t1102, slice 9 plus `F-011-7` and `F-011-10`: 63 -> 62. Three changes land
# together because they share this file and this document, and their effects were measured apart:
#   * `F-011-7`  GET /simulator/events/poll LEAVES. The canon promised an array of SimulatorEvent
#                and the handler is `# MVP: no replay buffer.` + `return []`. Both sides now say
#                `type: array, maxItems: 0` - the application through `responses=`, never
#                `response_model=`. This is the only operation that leaves.
#   * `F-011-10` 26 nodes wrote `nullable: true` with no sibling `type`, where it modifies nothing
#                and null is rejected. Content-only: no operation enters or leaves, but every
#                entry touching a fixed schema changes. Proved on a real body - InvariantResult
#                with `details: null` was INVALID against the canon before and is VALID after.
#   * `F-011-9`  the graph reads stop reusing AdminIncidentItem, whose `format: date-time` the
#                graph path does not honour, and get AdminGraphIncidentItem instead.
# 2026-08-23 / p011_t1102, slice 10: count holds at 62, digest moves. GET /integrity/audit-log was
# the last operation on the undescribed list, and describing it does not clear it from here: its
# three opaque leaves sit inside IntegrityAuditLogAfterState, whose pydantic side is
# Dict[str, Any], so the canon is now more precise than the generated schema rather than equal to
# it. Same reason slices 4 and 5 held their count.
# 2026-08-23 / p011_t1108: count holds at 62, digest moves, and this one was found by review
# rather than by the gate. Sixteen entries change content because eleven canon nodes now admit the
# null the service really sends there - twelve operations were returning 2xx bodies that
# api/openapi.yaml REJECTED, with this whole suite green, because nothing in the repository
# validated a response against the canon. `tests/contract/test_p011_responses_conform_to_the_canon.py`
# now does, over every body the suite produces.
#
# Two shapes did it. `nullable: true` beside an `enum` that has no `null` in it still rejects null,
# and the F-011-10 guard passed those because they do have a sibling `type`. And a property that
# can be null declared as a bare `$ref` or a bare typed schema has nothing to be wrong about -
# `Participant.profile` was invisible to both guards and to every fixture in the suite.
#
# The digest also absorbs the symmetric half of a normalization that already existed: the canon's
# only 3.0.3 spelling of "X or null" is a `oneOf` with an explicit null branch, and the generated
# side's 3.1 `anyOf: [X, null]` was already being collapsed. Comparing the two spellings recorded
# a difference that does not exist.
# 2026-08-23 / p011_t1108: 62 -> 63, and the growth is named, as the monotonicity invariant in the
# spec requires. GET /admin/config ENTERS. Nothing else moves.
#
# `AdminConfigItem.value` used to say `description: Any JSON value` and nothing else, and the
# undescribed-response guard passed it only because that guard's rule was "is the dict empty"
# rather than "is there a constraint here at all". Sharpening the guard (T1108) exposed it, and it
# turned out never to have been free form: `value` is `getattr(settings, key)` over the closed
# twelve-item literal in `_runtime_config_items`, measured on the real settings object as six
# booleans, five integers and one string. The canon now says that union.
#
# The generated side cannot follow, because the model field is `Any`. So this is the slice-4 and
# slice-5 situation again - the canon became more precise than the generated schema - except that
# here it adds an entry instead of changing one, because the two sides previously agreed on saying
# nothing. Tightening the pydantic field would change response validation on an admin read, which
# this programme does not do.
# Also 2026-08-23 / p011_t1108, same slice: count holds at 63, digest moves again. The two graph
# reads change content because AdminGraphIncidentItem and AdminGraphTransactionItem disagreed with
# each other about the same column - one declared `created_at` required and non-nullable, the
# other optional and nullable, both fed by helpers written the same way. The column is NOT NULL
# with a server default and both helpers always write the key, so the stricter one was right. The
# incident `state` also stopped being a bare string: the query filters to six of the nine
# transaction states.
# 2026-08-24 / p011_t1109b: count holds at 63, digest moves, exactly one entry changes content and
# nothing enters or leaves. GET /simulator/runs/{run_id}/artifacts/{name} declared
# `application/octet-stream` - a media type it never sends. The download hands the path to
# FileResponse without a media_type, so the wire type is whatever mimetypes guesses: JSON for the
# four documents the run writes, `text/plain` for events.ndjson, and zip for the bundle. The canon
# now declares those, with the four JSON documents described rather than waved at - the empty
# undescribed-response ledger refused `{type: object}` and forced the real shapes out.
#
# The operation was already in this dictionary (canonical octet-stream against generated
# `application/json: {}`) and stays in it.
# 2026-08-25 / 012 S1 (Equivalent.precision narrowed to 0..8): count HOLDS at 63, digest moves.
# The `Equivalent` response schema carries `precision`, so every already-drifting operation that
# returns one records the bound in its snapshot. Canon and generated moved together; the entries
# keep exactly the differences they had before (int `8` vs pydantic's float `8.0`, the same shape
# as the previous `18` vs `18.0`). Nothing entered or left the dictionary.
# 2026-09-10 / 013 T1302 (F-013-1): count HOLDS at 63, digest moves. `GET /admin/graph/snapshot`
# and `GET /admin/graph/ego` gained two response fields - `included` and `truncated` - which say
# which optional collections the body carries and which of them were cut at the include limit.
# Without them an empty `transactions` meant both "not requested" and "requested, none exist", and
# the admin activity panel reported zero for a period it had never asked about. Both operations
# were ALREADY in this dictionary and stay in it, for the differences they already had; canon and
# generated moved together, nothing entered or left, and no entry got worse.
# Same day, second move of this digest: `AdminGraphTransactionItem` gained `from`, `to` and
# `edges` - the projection the spec prescribes and the first edition of the fix shipped short,
# without which a payment could not be attributed to anyone but its initiator and every other
# participant's count stayed zero. Count still 63.
#
# THIRD MOVE, AND A CORRECTION TO WHAT THE TWO ABOVE CLAIM. External review of 013 pointed out
# that "no entry got worse" is not something this ratchet can establish: it RECORDS the canon /
# generated differences and hashes them, so updating the digest ACCEPTS whatever difference is
# there rather than proving alignment. For the two moves above the claim happened to be true and
# was checked by reading the diff - but it was written as if the gate had shown it, and it had
# not. This move exists because that review also found a real divergence hiding in exactly that
# gap: the canon restricted `included`/`truncated` to three names while the response model
# accepted `list[str]` and admin-ui accepted `z.string()`. Both are now the closed set the canon
# declares, which is what moves the digest here. Count still 63.
#
# 2026-09-11 / 014 T1402 (`F-014-1`): count HOLDS at 63, digest moves. zero-sum stopped being
# published as a passed check. `GET /integrity/status`, `POST /integrity/verify` and
# `GET /integrity/checksum/{equivalent}` now describe the `zero_sum` entry as
# `{status: not_verified, reason: check_withdrawn}` with `passed` FORBIDDEN, and
# `EquivalentIntegrityStatus` gained a required `unverified` list so the aggregate `status`
# cannot read as "all three were checked". All three operations were ALREADY in this dictionary
# and stay in it.
#
# THE REVIEW THIS RATCHET ASKS FOR, done the way the correction above says it must be. Updating
# the digest ACCEPTS whatever difference is there; it does not show alignment. So the claim is
# not "no entry got worse" - it is the narrower thing that was actually measured: the SET of
# drifting operations is unchanged. Computed on both trees by running the same
# `_operation_pairs` / `_normalized_responses` pair over HEAD in a detached worktree and over
# the working tree: 63 operations before, 63 after, `after - before` empty and `before - after`
# empty. No operation entered this dictionary and none left it; what changed is the content of
# three entries that were already in it.
#
# Same day, second move: external review of this slice found that the first edition described
# only the NEW zero_sum shape, while `GET /integrity/checksum/{equivalent}` hands back a STORED
# `invariants_status` verbatim - so a checkpoint written before the withdrawal, carrying
# `{"passed": true}` and possibly `alerts: ["zero_sum"]`, became a reachable response the
# canonical contract said could not happen. The legacy variant is now described beside the
# withdrawal, `zero_sum` is back in the checkpoint `alerts` enum for stored rows only, and the
# legacy branch FORBIDS `status` - without that the withdrawal could be reintroduced as "a legacy
# verdict with extra keys", which the fused-entry assertion in the T1402 module caught. Same
# measurement as above and the same narrow claim: 63 drifting operations before this second edit
# and 63 after, computed on both trees, nothing entering or leaving.
# 2026-09-14 / programme 015 step 5c: 63 -> 64, ONE entry enters: the new authorised operation
# `POST /admin/equivalents/{code}/integrity-hold/clear`, whose `200` reuses `components.schemas.Equivalent`
# as the step 5c brief decides. Its canonical/generated difference is character for character the one
# `PATCH /admin/equivalents/{code}` already carries (same response schema on both sides). Measured by
# removing that one key and hashing the rest: digest equals the previous `be0ed394...187c`, count 63.
# 2026-09-24 / programme 018 T1806: 64 -> 62, TWO entries leave and none enters: both integrity
# repair operations (`POST /integrity/repair/net-mutual-debts`, `/cap-debts-to-trust-limits`) are
# removed from the application and the canon by the owner's decision of that day. Measured on both
# trees: the previous ledger minus those two keys hashes to the new digest, so no other entry changed.
# 2026-09-28 / programme 023 slice (d), decision R3: count HOLDS at 62, digest moves. ONE entry changes content and
# none enters or leaves: `POST /clearing/auto`, whose 200 body is now the committed-progress `ClearingAutoResponse`
# on both sides. It was already in the ledger (the canon's `EquivalentCode` pattern on `equivalent`), and its new
# differences are all of classes this ledger already carries or the canon cannot drop: integer `minimum: 0` against
# FastAPI's `0.0` (the `8` vs `8.0` class above), `null` inside the nullable `reason` enum (required by
# `test_p011_nullable_needs_a_sibling_type.py`; pydantic lists only the strings), and the documented `reason` key plus
# the open tail of `error.details` (pydantic's `dict[str, Any]` states neither). Measured with a per-entry dump of
# every ledger on `ad992a0` and on this tree: success, error, security and request ledgers identical except that one
# key; counts 62 / 51 / 66 / 13 on both.
# 2026-09-29 / programme 024 `T2413.2`: count HOLDS at 62, digest moves. ONE entry changes content, none enters or
# leaves: `GET /integrity/audit-log`, whose `IntegrityAuditLogAfterState.verification_passed` becomes
# `nullable: true` (a money operation's row says that no check ran; migration 032). The pydantic side is an open
# `after_state` dict, so the difference stays the one this entry already carried. Measured with a per-entry dump of
# every ledger on `c64289c` and on this tree: success, error and security ledgers identical except that one key;
# counts 62 / 51 / 66 on both.
# 2026-09-29 / programme 026 `T2601`: count HOLDS at 62, digest moves. SEVEN entries change content, none enters or
# leaves: the `trust_limits` entry becomes `TrustLimitsResult` (`over_limit_allowed`, `growth`) on
# `GET /integrity/status`, `POST /integrity/verify`, the checkpoint of `GET /integrity/checksum/{equivalent}` and
# the verify row of `GET /integrity/audit-log`; the TRUST_LIMIT_VIOLATION item gains the optional `debt_before`,
# which `PaymentError.details` carries into `GET /payments`, `GET /payments/{tx_id}` and `POST /payments`. All
# seven were already in the ledger. Measured with a per-entry dump of every ledger on `d05a763` and on this tree:
# error and security ledgers identical, counts 62 / 51 / 66 on both.
# 2026-10-02 / programme 026 `T2603.1`: count HOLDS at 62, digest moves. TWELVE entries change content, none enters
# or leaves: `TrustLine` gains `close_requested_at` (`POST`, `PATCH`, both `GET` of `/trustlines`; the Admin trustline,
# bottleneck, liquidity, metrics and graph reads), `DELETE /trustlines/{id}` answers `{status, message, trustline}`,
# and `GET /integrity/audit-log` gains `TRUST_LINE_CLOSE_REQUEST`, `completed_by` and `debt_growth`. Measured with a per-entry dump of
# every ledger on `d9cce2d` and on this tree: security ledger identical; counts 62 / 51 / 66 on both.
# Same day, S3 adversarial pass (F2): count HOLDS at 62, digest moves. ONE entry changes content: the canon's
# `GET /integrity/audit-log` `action` enum gains `integrity.trust_line_close_request`, which the handler emits for
# the request rows. Measured with the per-entry dump on `beb7795` and on this tree: error ledger identical, 62 / 51.
# 2026-10-02 / programme 026 `T2603.2`: count HOLDS at 62, digest moves. FOUR entries change content, none enters or
# leaves: `SimulatorGraphLink` gains the nullable `close_requested_at` on both sides, inside the four graph reads that
# were already in the ledger (`GET /simulator/graph/ego`, `/simulator/graph/snapshot`, the run snapshot and the
# scenario preview). The Interact close answer and `trustlines-list` gain fields on both sides and stay out of the
# ledger. Measured with a per-entry dump of every ledger on `9faa6b3` and on this tree: error and security ledgers
# identical; counts 62 / 51 / 66 on both.
# 2026-10-04 / programme 028 `T2832` (F-028-29): count HOLDS at 62, digest moves. ELEVEN entries change content, none
# enters or leaves: the canon's `TrustLine.status` enum loses `frozen` (`POST`, `PATCH`, `DELETE`, both `GET` of
# `/trustlines`; the Admin trustline, bottleneck, liquidity, metrics and both graph reads); the generated side still
# says `string`. Measured with a per-entry dump against the canon of `86742876` (its digest is the previous one).
# 2026-10-04 / programme 028 E5 (`F-028-36`, `F-028-37`, owner В-3): count HOLDS at 62, digest moves. SEVEN entries
# change content, none enters or leaves: `ParticipantStats` becomes `per_equivalent[]` (`GET /participants/me`),
# `ParticipantPublicStats.total_incoming_trust` an array per equivalent (inside every read that carries a
# `Participant`: `GET /participants`, `/participants/search`, `/participants/{pid}`, `PATCH /participants/me`,
# `POST /participants`), and the liquidity summary's three money totals become nullable. In each of the seven the
# changed sub-schemas are EQUAL on both sides; the entries stay in the ledger for their older differences. Measured
# with a per-entry dump of both ledgers on `3fb5acd3` and on this tree: error ledger identical, 62 / 51.
# 2026-10-04 / programme 028 E6: 62 -> 63. `GET /integrity/summary` enters (`F-028-44`; the canon closes its objects
# with `additionalProperties: false`, pydantic does not); the three payments reads change content: `PaymentError.details`
# becomes `PaymentRefusalDetails` with the required `reason` (`F-028-42`), the generated side stays `Dict[str, Any]`.
# Measured with a per-entry dump of every ledger on `4ed9f918` and on this tree (`.local-run/e6/dump_ledgers.py`, not
# committed): no other entry differs.
# 2026-10-04 / programme 028 E7 (`F-028-45`, `F-028-16`): count HOLDS at 63, digest moves. THREE entries change
# content, none enters or leaves: `AdminGraphTransactionItem.initiator_pid` becomes nullable (a clearing records no
# initiator; `GET /admin/graph/snapshot`, `/admin/graph/ego`), `IntegrityAuditLogAffectedParticipants` names
# `checkpoint_scope` and `initial_status` (`GET /integrity/audit-log`). Measured with a per-entry dump of every ledger
# against the canon of `0a50ba62` (`.local-run/e7/dump.py`, not committed): error and security ledgers identical.
# 2026-10-04 / programme 028 `T2899.4` fix-delta (§15 review of E6+E7, #1): count HOLDS at 63, digest moves. The three
# payments operations change content: `PaymentRefusalDetails` becomes a CLOSED set of keys (the code's allow-list);
# the generated side stays `Dict[str, Any]`. Measured with a per-entry dump of every ledger on `da7c7adc` and on this
# tree: no other entry of any ledger differs.
# 2026-10-05 / programme 029 S2 (`F-029-7`): count HOLDS at 63, digest moves. ONE entry changes content:
# `GET /simulator/runs/{run_id}/artifacts/{name}` - the canon declares `application/x-ndjson` and `application/zip`
# where it declared `text/plain`, `application/zip` and `application/x-zip-compressed` (the handler now passes the
# index's media type). Measured with a per-entry dump of every ledger on `8552c989` and on this tree
# (`.local-run/dump_ledgers.py`, not committed): no other entry of any ledger differs.
# 2026-10-07 / programme 032 S1: 63 -> 62, ONE entry leaves and none enters: `GET /admin/whoami`, among the operator
# routes removed by the owner's decision of 2026-10-07 (032 F-5, F-6): `POST /admin/participants/{pid}/ban`,
# `/unban`, `GET`/`PATCH /admin/feature-flags`, `GET /admin/whoami` (the other four were not in this ledger).
# Measured with a per-entry dump of every ledger on `44aac655` and on this tree (a scratch script, not committed):
# the new ledger plus the removed keys hashes to the previous digest, so no other entry changed.
# 2026-10-07 / programme 032 S5: 62 -> 61, ONE entry leaves and none enters: `GET /admin/trustlines/bottlenecks`, removed by
# the owner's decision of 2026-10-07 (032 F-2; `/admin/incidents`, `/admin/transactions/{tx_id}/abort` and
# `/admin/clearing/cycles` were not in this ledger). FOUR entries change content, each by losing differences, none by
# gaining one: `GET /admin/liquidity/summary` (narrowed to six fields: 10 differences -> 2, the `required` list of a
# defaulted model and `active_trustlines.default`), `GET /admin/participants/{pid}/metrics` (narrowed to the balance
# rows: 12 -> 1, `required` of `equivalent`), `GET /admin/graph/snapshot` and `/ego` (the `incidents` collection and
# its enum value removed on both halves: 21 -> 18, the ego `allOf` difference unchanged). Measured with a per-entry
# dump of every ledger on `58876244` and on this tree (`.local-run/s5/dump_ledgers.py`, not committed), differences
# listed path by path for each changed entry: no other entry of any ledger differs.
# 2026-10-09 / programme 036 slice A (`T3610`): count HOLDS at 61, digest moves. `GET /simulator/scenarios/{scenario_id}` now
# answers `ScenarioDetail` (the summary plus `episodes[]` and `playback`) and `description` joins `ScenarioSummary`. ONE
# entry changes content and none enters or leaves: `GET /simulator/scenarios/{scenario_id}` gains, besides the summary's
# own differences it already had, the SAME classes the ledger already records elsewhere and no new one: `minimum` 0 against
# FastAPI's 0.0 (`episodes[].index`, `.time_ms`, `.anchor.time_ms`), `required` of a defaulted model (`episodes` on the
# detail, `pause_after` on an episode, `pids`/`edges` of a focus) and the default `false` of `pause_after`. The list and the
# upload entries keep exactly the differences they had: `description` is declared on both halves and compares equal, and the
# null-able blocks (`description`, `playback`, `focus`, `anchor`) use the `oneOf` + null branch the normaliser collapses.
# Measured with a per-entry dump of the success ledger (`.local-run/p036a_dump_drift.py`, not committed), path by path.
# Same day, second move, 036 slice A fix-delta (review of `1afe0b09`): count HOLDS at 61, digest moves. This is RECORDED DRIFT
# GROWTH inside the one entry `GET /simulator/scenarios/{scenario_id}`, not an improvement - the first move above also
# only added differences to that entry, and the entry count staying at 61 says nothing about how much is recorded in it. The
# response models were tightened to the upload schema (non-empty texts, the playback ranges, strict types, the anchor
# conditional) and the canon followed, so two classes already in this ledger gain members and one new member appears: the
# canon-only `pattern` of `episodes[].anchor.amount` (the money grammar, with a lookahead pydantic 2.5.3 cannot emit; the
# application enforces it with `re.fullmatch`), `minimum`/`maximum` written as integers against FastAPI's floats
# (`playback.intensity_percent`, `playback.tick_seconds`), and the `required` of a defaulted model unchanged. List and upload
# entries keep their differences. Measured with the per-entry dump (`.local-run/p036a_dump_drift.py`, not committed).
# Third move, 036 slice A second fix-delta (review of `c2d84180`): count HOLDS at 61, digest moves, and NO difference is added to
# the entry or removed from it. The entry hashes both complete response halves, and the focus edges changed on both: they were
# the protected SSE edge reference (empty ends allowed) and are now the scenario's own `ScenarioFocusEdge` (both ends non-empty),
# in the canon and in the model. The paths where the halves differ are the same as before the move (measured with the per-entry
# dump, `.local-run/p036a_dump_drift.py`, not committed); like the two moves above, it is a change of recorded content, not an
# improvement.
# Fourth move, 2026-10-09, 036 slice B2: count HOLDS at 61, digest moves. `RunStatus` gained the optional `episode_progress`
# (the true outcome of the story's tracked events, `EpisodeProgress*`), and the six run-status entries that already differ
# (get, intensity, pause, restart, resume, stop) gain one more member of a class already recorded in them: the canon writes
# the integer `minimum` of `index`/`epoch`/`attempts`/`cleared_cycles` where FastAPI emits the float (1 against 1.0). Nothing
# else differs on those paths (measured with `.local-run/p036b2_drift.py`, not committed); a change of recorded content, not an
# improvement.
# Fifth move, 2026-10-16, programme 042 S1 (`T4202`): count HOLDS at 61, digest moves. The run mode has one value, `real`
# (owner, 2026-10-16), so `mode` reads `enum: [real]` on BOTH halves of the six run-status entries (get, intensity, pause,
# restart, resume, stop) and on the canon half of `GET /simulator/runs/{run_id}/artifacts/{name}` (the artifact documents,
# written with `json.dumps`, so canon-only). `RunMode` keeps the OpenAPI 3.0.3 spelling (an enum of one, not pydantic's
# `const`), so no entry enters. Measured with the per-entry dump (`.local-run/p042-s1/dump_ledgers.py`, not committed): the
# base ledger with `fixtures` removed from those enums equals the new one entry by entry.
# Sixth move, 2026-10-30, programme 054 `054-A-7a`: count HOLDS at 61, digest moves - RECORDED DRIFT GROWTH, not an
# improvement. `RunStatus` gained the optional `pause_reason` (the run paused itself: `scenario_exhausted`), and the six
# run-status entries (get, intensity, pause, restart, resume, stop) gain ONE member each: the canon writes `null` as a
# member of the enum (`[scenario_exhausted, null]` - in OpenAPI 3.0.3 `nullable` does not widen an `enum`, `F-011-10`,
# the convention of this canon), FastAPI emits the value alone beside the collapsed null branch. Nothing else differs on
# those paths (measured with a per-entry path dump, `.local-run` scratch, not committed): `type`, `nullable` and the
# value compare equal.
# Seventh move, same day, `054-A-7d`: count HOLDS at 61, digest moves, NO difference added or removed. The items of
# `GET /simulator/admin/runs` gain `last_error` and `pause_reason` in the canon. The route builds its answer by hand and
# declares no response model, so the generated half has no schema and the entry already differed as a whole
# (`properties`, `required`, `type` canonical-only); the canonical half it hashes changed, the paths that differ did not
# (measured with the same per-entry path dump).
# Eighth move, 2026-10-30, `054-E-15` (after `054-A-15`): count HOLDS at 61, digest moves, NO difference path added or
# removed. The canon narrows `SimulatorGraphLink.trust_limit/used/available` from `oneOf [string, number]` to
# `type: string`. The four entries that carry the link (`GET /simulator/graph/ego`, `GET /simulator/graph/snapshot`,
# `GET /simulator/runs/{run_id}/graph/snapshot`, `GET /simulator/scenarios/{scenario_id}/graph/preview`) already differed
# on exactly these three paths - the generated half is pydantic's `anyOf [number, string, null]` of the `NumberOrString`
# annotation, which the `money must be a decimal string` validator (054-A-15) refuses at runtime - and still differ
# there; only the canonical value changed. Measured with a per-entry path dump of the success ledger before and after
# (scratch, not committed). Narrowing the annotation to `str` would empty the difference; it is outside wave E's surface.
SUCCESS_SCHEMA_DRIFT_SHA256 = (
    "0272ed54378924953ace4ecb9e1f31bdad0e5a40d92f1854041563e1af770919"
)
SUCCESS_SCHEMA_DRIFT_COUNT = 61
# 2026-08-11 / T501: public DB health no longer declares exception details;
# the new admin diagnostic operation matches generated responses, so count stays 84.
# 2026-08-20 / p007_unblock_f0071: simulator metrics/bottlenecks declare 503 in the
# canonical contract (real mode refuses to substitute synthetic data). FastAPI does
# not know about it because the routes carry no `responses=`, so both operations —
# which already drifted for other reasons — gained a canonical-only 503; count stays 84.
# 2026-08-22 / p011_t1105 (`F-011-6`, inherited as `T716(а)` from 007): three operations
# declared 503 only in the canon, so a client generated from the application had no branch
# for a status the service returns. All three now declare it, and the measured delta is:
#   GET /simulator/runs/{run_id}/metrics      canonical-only 503 gone; entry REMAINS,
#                                             still drifting on 400/401/404 vs generated 422
#   GET /simulator/runs/{run_id}/bottlenecks  canonical-only 503 gone; entry REMAINS,
#                                             still drifting on 401/404 vs generated 422
#   GET /health/db                            503 was its ONLY difference -> entry REMOVED,
#                                             which is why the count moves 84 -> 83
# The count moving at all is the exception rather than the rule here: an operation leaves
# this dictionary only when its LAST difference is resolved.
# 2026-08-23 / p011_t1101: 83 -> 91, see the note above TRANSPORT_HEADER_DRIFT_SHA256.
# 2026-08-23 / p011_t1103a (`F-011-3`): 91 -> 83 in the same session, and the two moves are worth
# reading together. Publishing the eight raised this count by widening the denominator; declaring
# 429 and reconciling the shared envelopes then lowered it by 8, so the ledger ends where it began
# while covering eight more operations than it could see before.
#
# Two changes did the work:
#   - `429` is now declared on both sides for exactly the 95 operations the limiter can answer for
#     (derived from the route table, `_RATE_LIMIT_EXEMPT_PATHS` honoured), so those rows match
#     instead of drifting as generated-only.
#   - `ErrorEnvelope.error.details` and `SimulatorActionError.details` said
#     `additionalProperties: true` in the canon and omitted `nullable`. The models declare
#     `Optional[Dict[str, Any]] = None` (`app/schemas/common.py:15`), so the canon was simply
#     wrong about nullability and redundant about additionalProperties, which OpenAPI defaults to
#     true anyway. Corrected to what the code returns.
# 2026-08-23 / p011_t1106: 83 -> 53, the largest single move this ledger has made, and the first
# time it has moved because both documents were corrected at once rather than reconciled.
#
# The new guard, `tests/contract/test_p011_reachable_statuses_are_declared.py`, derives every
# status a route can answer from the route table and the dependency closure. It found 136
# reachable statuses api/openapi.yaml did not declare and 127 the application's own schema did not
# declare - 401 and 403 come out of GeoException subclasses raised inside dependencies, which
# `get_openapi` cannot see. Both sides were closed in one change, because closing either alone
# moves this digest across most of 78 operations and the ratchet would then be blessed twice over
# an unreadable diff.
#
# Thirty operations leave. None enters. The 53 that remain have two named causes and no others:
#
#   46  a canon-only 4xx that the generated document cannot learn - 404, 400, 409, 500, 504 raised
#       three or four frames deep in app/core/**. That is signal S6, which the T1106 survey
#       rejected as underivable: a rule loose enough to derive it would demand those statuses
#       across the whole surface and write into authority number one statuses the service never
#       returns. Closing these needs a per-operation reading, not a rule.
#   13  a generated-only 422 that is NOT reachable. FastAPI stamps 422 on any operation with any
#       flat parameter at all, and on these every parameter is string-like - nothing to coerce and
#       nothing that can be missing. The first version of this note said "the only parameter is an
#       optional X-Admin-Token"; that is true of nine and wrong about four, found by T1108.
#       GET /payments/{tx_id} has no admin header at all, only a required `str` path parameter;
#       /integrity/checksum/{equivalent} and /admin/equivalents/{code}/usage add a `str` path
#       parameter to the header; /admin/graph/snapshot adds two optional `str | None` query
#       parameters. The operative property is string-likeness - which is exactly the S1 exemption
#       the guard already implements - not the optionality of one header. Verified by execution on
#       /admin/config, /admin/whoami and /admin/migrations (403 for a wrong token, 200 for a valid
#       one, no input yielding 422) and by dumping `get_flat_params` for all thirteen. They are
#       left in place deliberately - the canon must not copy them, and suppressing them from the
#       generated document is a separate decision about what the application publishes.
#
# Three response components were added rather than bodies invented at 136 sites: Forbidden,
# UnprocessableEntity, and SimulatorIdentityUnprocessable. The last exists because ten simulator
# operations reach 422 with no falsifiable parameter at all - only a malformed X-Simulator-Owner -
# and describing those as "request validation failed" would have been a new false statement.
# 2026-08-23 / p011_t1109: count holds at 53, digest moves, and the decomposition above stops
# being false. Two changes, both closing findings from the final external review.
#
# The 401 body. `OAuth2PasswordBearer(auto_error=True)` answers inside the dependency solver,
# before the handlers that build ErrorEnvelope exist to run - so twenty operations really send a
# flat `{"detail": "Not authenticated"}` for any request whose Authorization SCHEME is not Bearer,
# and the envelope only once a Bearer token is present and rejected. The canon declared the
# envelope alone on nineteen of the twenty. Both documents now state the union through one shared
# component, so the ten of those already in this dictionary change content and none enters or
# leaves - and POST /payments, which had the honest union all along, converged onto the canon
# instead of moving.
#
# The phantom 401. POST /integrity/repair/net-mutual-debts and /cap-debts-to-trust-limits declared
# a 401 they cannot answer: both are guarded by require_admin alone, which has no Unauthorized
# branch, and executed with no header and with a wrong token both answer 403. That is this
# programme's defect facing the other way, and the reachability guard is one-directional by design
# so nothing caught it. Removed. Both operations stay in this dictionary on their generated-only
# 422 alone.
#
# Decomposition now, measured rather than asserted: of the 53, forty-four carry a canon-only
# error status raised deep in app/core/** - mostly 4xx, and also one 500 and one 504, so
# "canon-only 4xx" was the wrong shorthand and external review said so - thirteen carry the
# non-reachable generated-only 422 FastAPI stamps on any operation with a flat parameter, four
# carry both, and NOTHING carries a third cause. The
# previous version of this note claimed two causes and no others while POST /payments 401 was a
# third; external review caught the claim, and closing the 401 body made it true.
#
# 2026-09-11 / F-015-6 containment: count HOLDS at 53, digest moves. Both integrity repair
# operations now declare `409`, because both are closed by default until `T1511` and answer
# `409`/`E008` - and a reachable status the canon does not name is the defect programme 011
# exists to remove. The cause is the FIRST of the two named above and not a new third one: the
# refusal is raised in the handler, the routes carry no `responses=`, so FastAPI cannot know
# about it. Both operations were ALREADY in this dictionary for their canon-only 403 and 429.
# Measured the same way as the success digest and claimed as narrowly: 53 operations drifting on
# error responses before this edit and 53 after, computed on both trees, nothing entering or
# leaving.
# 2026-09-24 / programme 018 T1806: 53 -> 51, TWO entries leave and none enters: both integrity
# repair operations (`POST /integrity/repair/net-mutual-debts`, `/cap-debts-to-trust-limits`) are
# removed from the application and the canon by the owner's decision of that day. Measured on both
# trees: the previous ledger minus those two keys hashes to the new digest, so no other entry changed.
# The 2026-08-23 and 2026-09-11 notes above that mention those two operations are history.
# 2026-09-29 / programme 024 `T2412.3`: count HOLDS at 51, digest moves. `DELETE /admin/equivalents/{code}`
# now declares the `409` it always raised, in the canon and through `responses=` on the route, and the
# two sides' `409` are IDENTICAL after normalisation. The operation was already in this dictionary for its
# older differences (canon-only 403/429, generated 422), so it stays, carrying the same 409 on both halves.
# Measured: the new ledger with that one 409 pair removed from that one entry hashes to the previous
# `e21116aa...322e`, count 51, and no other entry differs.
# 2026-09-29 / programme 024 `T2414.2`: count HOLDS at 51, digest moves. `ErrorEnvelope.error` gains the
# optional `request_id`, in the canon and in `ErrorDetail`, so every entry that already carried an envelope
# carries it on both halves; `GET /admin/health/db` declared its 403/422 as an inline copy of the envelope
# and now refers to `ErrorEnvelope`, so it does not enter. Measured on both trees: the same 51 keys, and the
# ledger with every `request_id` key removed equals the previous ledger (`90c5cbff...3614`).
# 2026-10-02 / programme 026 `T2603.1`: count HOLDS at 51, digest moves. ONE entry changes content: the canon's
# `PATCH /trustlines/{id}` declares 409 (a positive limit while a close is requested); FastAPI declares no 409 there.
# Measured with the same per-entry dump on `d9cce2d` and on this tree.
# 2026-10-04 / programme 028 E6: count HOLDS at 51, digest moves; none enters or leaves. The canon's four admin-only
# integrity operations (`F-028-44`) drop the `401` an admin route never answers (a missing or wrong token is 403), so
# `GET /integrity/audit-log` still matches its generated twin and the new `GET /integrity/summary` matches on arrival;
# `status`, `checksum` and `verify` change content (their canon-only 429 and generated-only 422 stay);
# `resume`/`restart` declare the 409 of the entry limits (`T2864`) on both halves and stay for their older differences.
# Measured with a per-entry dump of every ledger on `4ed9f918` and on this tree (`.local-run/e6/dump_ledgers.py`, not
# committed).
# 2026-10-06 / programme 030 S3 (`T3003`): count HOLDS at 51, digest moves. ONE entry changes content: the canon's
# `POST /trustlines` declares 409 (an active line already exists; a suspended participant; a stopped or held
# equivalent, `equivalent_inactive` / `equivalent_integrity_hold`, since S3b `F-030-19`); FastAPI declares no 409
# there, as at `PATCH /trustlines/{id}` (`T2603.1`). The operation was already in this dictionary for its older
# differences. Measured: the new ledger with that one canonical 409 removed hashes to the previous `d9e62ef3...15e0`,
# count 51, and no other entry differs.
# 2026-10-06 / programme 030 S5 (`T3005`, F-030-13): count HOLDS at 51, digest moves. ONE entry changes content: the
# canon's `DELETE /trustlines/{id}` declares 409 (the signed `expected` differs from the locked row,
# `TRUSTLINE_STATE_CHANGED`; the line is history, `TRUSTLINE_CLOSED`); FastAPI declares no 409 there, as at `PATCH`
# and `POST /trustlines`. The operation was already in this dictionary for its older differences. Measured with the
# same per-entry dump on `d5764a39` and on this tree: the base dump equals the previous `102a0de8...0065`, count 51,
# and no other entry differs.
# 2026-10-07 / programme 032 S1: 51 -> 47, FOUR entries leave and none enters - the operator routes removed by the
# owner's decision of 2026-10-07 (032 F-5, F-6): `POST /admin/participants/{pid}/ban`, `/unban`, `GET`/`PATCH
# /admin/feature-flags`, `GET /admin/whoami` (`PATCH /admin/feature-flags` was not in this ledger). FIVE entries
# change content, each by a status declared
# IDENTICALLY on both halves: `409` on `POST /admin/participants/{pid}/freeze` and `/unfreeze` (A-5, the status
# matrix), `400` on `PATCH`/`DELETE /admin/equivalents/{code}` and `GET .../usage` (A-11, one normalisation of the
# path code; DELETE and usage raised it undeclared before). `POST /admin/equivalents` gains its `409` (A-2,
# `code_exists`) on both halves too and does not enter. Measured with a per-entry dump on `44aac655` and on this tree:
# the new ledger with those equal pairs removed, plus the removed keys, hashes to the previous digest.
# 2026-10-07 / programme 032 S2 (B-9): count HOLDS at 47 (after S1's 51 -> 47), digest moves. `GET /admin/graph/snapshot` and
# `GET /admin/graph/ego` now declare the refusals they always gave (400 for a malformed equivalent code or a blank
# `pid`; 404 for an unknown `pid` on the ego route), in the canon AND on the decorators, so the two documents agree on
# them. The ego operation therefore stays OUT of this dictionary (measured: with the canon changed and the decorators
# not, it entered it and the count read one higher); the snapshot operation was already in it for its older difference (the
# canon omits the 422 FastAPI adds to a route with query parameters) and only its content changes. Measured by the
# count (47 before and after) and by the keys (the same 47 operations; `GET /admin/graph/ego` is not among them): the
# set is the one the previous digest `cd9f78db...2b26` described. Recomputed on the tree rebased onto main `cf498aa5`,
# not carried over from the pre-rebase value.
# 2026-10-07 / programme 032 S5 (B-9 for the narrowed metrics): 47 -> 46, ONE entry leaves and none enters:
# `POST /admin/transactions/{tx_id}/abort`, removed by the owner's decision of 2026-10-07 (032 A-4; the other three
# removed routes were not in this ledger). `GET /admin/participants/{pid}/metrics` now declares the 400 and 404 it
# always gave, in the canon AND on the decorator, so it stays out of this dictionary. Measured with a per-entry dump of
# every ledger on `58876244` and on this tree (`.local-run/s5/dump_ledgers.py`, not committed): the base ledger minus
# the removed key equals the new one entry by entry.
# 2026-10-09 / programme 036 slice A fix-delta: count HOLDS at 46, digest moves. `GET /simulator/scenarios/{scenario_id}`
# (already in this ledger for its older difference, the canon-only `404`) now declares the `409` a damaged stored story is
# refused with, in the canon AND on the decorator, so the entry gains an EQUAL pair and no difference: the only path where the
# two halves differ in the entry is still `/404`. Measured with the per-entry dump (`.local-run/p036a_dump_drift.py`, not
# committed): the entry's differences before and after are the same one.
# 2026-10-16 / programme 042 S1 (`T4202`): 46 -> 44, TWO entries leave and none enters - the debug actions
# `POST /simulator/runs/{run_id}/actions/tx-once` and `/clearing-once`, removed by the owner's decision of 2026-10-16 (spec 042).
# Measured with a per-entry dump of every ledger on `1beb8670` and on this tree (`.local-run/p042-s1/dump_ledgers.py`,
# not committed): the base ledger minus the two keys equals the new one entry by entry.
# 2026-10-30 / programme 054 `054-E-10` (variant A, decision of the main session): count HOLDS at 44, digest moves; none
# enters or leaves. Every operation declares `500` on BOTH halves - the canon through `components/responses/InternalError`,
# the generated schema through `declare_internal_error_status` (`app/openapi_postprocess.py`), the same `ErrorEnvelope`
# after normalisation; `payment-real` and `clearing-real` declare the same `oneOf[SimulatorActionError, ErrorEnvelope]`
# on both halves (`SimulatorActionInternalError` / `_ACTION_INTERNAL_ERROR_RESPONSE`). 43 entries gain an EQUAL 500
# pair; `POST /payments` had a canon-only 500 and now has its generated twin. Measured with a per-entry dump on
# `721d96b1` and on this tree (a scratch script, not committed): both ledgers with every `500` key removed are equal.
# 2026-10-30 / programme 054 `054-E-1`...`E-8`: count HOLDS at 44, digest moves; none enters or leaves. The statuses the
# service always answered are declared in the canon AND on the decorators, IDENTICALLY after normalisation: `404` on
# `POST /auth/challenge`, `409` on `POST /participants`, `400`/`404` on `GET /trustlines`, `404` on `POST /trustlines`,
# `504` on `GET /payments/capacity`, `400` on `GET /integrity/checksum/{equivalent}` and `POST /integrity/verify`,
# `404` on `POST /simulator/runs`; `400`/`404` on both clearing routes and `504` on `POST /clearing/auto` (E-5).
# Seven of those operations were already in this ledger for older differences and gain an EQUAL pair; `GET
# /trustlines` and the two clearing routes were not and stay out. `actions/trustlines-list` (054-E-12) declares its
# `400` on both halves and stays out. Measured with the same per-entry dump: against the E-10 ledger exactly those
# seven entries differ, each by the added equal pair.
# 2026-12-30 / 056: Login, refresh and registration now document the same error envelopes.
# 2026-12-30 / 057: 41 -> 40. GET /payments/max-flow declares 400 and 403.
ERROR_RESPONSE_DRIFT_SHA256 = (
    "a6ddb779d185580e1cc58a9f6c32ee9a7ad3e4644d4f64f215b0113c67eed4fd"
)
ERROR_RESPONSE_DRIFT_COUNT = 40
# 2026-08-23 / p011_t1101: 59 -> 67, see the note above TRANSPORT_HEADER_DRIFT_SHA256.
# Missed by the first pass of this task: the error-response assert aborts before this one, so a
# run that stops there says nothing about security drift. Measured directly instead.
# 2026-09-14 / programme 015 step 5c: 67 -> 68, ONE entry enters: the new authorised operation
# `POST /admin/equivalents/{code}/integrity-hold/clear`, with canon `security: []` like every admin
# operation beside it. Remainder digest equals the previous `7b2c25ac...bb45`, count 67.
# 2026-09-24 / programme 018 T1806: 68 -> 66, TWO entries leave and none enters: both integrity
# repair operations (`POST /integrity/repair/net-mutual-debts`, `/cap-debts-to-trust-limits`) are
# removed from the application and the canon by the owner's decision of that day. Measured on both
# trees: the previous ledger minus those two keys hashes to the new digest, so no other entry changed.
# 2026-10-04 / programme 028 E6 (`F-028-44`, owner В-7): 66 -> 67. `GET /integrity/summary` enters (bearer on both halves, the
# generated optional admin header); the four admin-only integrity operations change content to `security: []` with a
# required `X-Admin-Token` in the canon, the class of every admin operation here. Measured with a per-entry dump of every ledger on `4ed9f918` and on this tree (`.local-run/e6/dump_ledgers.py`, not
# committed): no other entry differs.
# 2026-10-07 / programme 032 S1: 67 -> 62, FIVE entries leave and none enters - the operator routes removed by the
# owner's decision of 2026-10-07 (032 F-5, F-6): `POST /admin/participants/{pid}/ban`, `/unban`, `GET`/`PATCH
# /admin/feature-flags`, `GET /admin/whoami`. Measured with a per-entry dump of every ledger on `44aac655` and on
# this tree (a scratch script, not committed): the new ledger plus the removed keys hashes to the previous digest,
# so no other entry changed.
# 2026-10-07 / programme 032 S5: 62 -> 58, FOUR entries leave and none enters - the admin routes removed by the owner's
# decision of 2026-10-07 (032 F-1, F-2, F-4, A-4): `GET /admin/incidents`, `POST /admin/transactions/{tx_id}/abort`, `GET /admin/trustlines/bottlenecks`,
# `GET /admin/clearing/cycles`. Measured with a per-entry dump of
# every ledger on `58876244` and on this tree (`.local-run/s5/dump_ledgers.py`, not committed): the base ledger minus
# the removed keys equals the new one entry by entry, so no other entry changed.
# 2026-10-16 / programme 042 S1 (`T4202`): 58 -> 56, TWO entries leave and none enters - the debug actions
# `POST /simulator/runs/{run_id}/actions/tx-once` and `/clearing-once`, removed by the owner's decision of 2026-10-16 (spec 042).
# Measured with a per-entry dump of every ledger on `1beb8670` and on this tree (`.local-run/p042-s1/dump_ledgers.py`,
# not committed): the base ledger minus the two keys equals the new one entry by entry.
# 2026-12-30 / 056: Same required header convergence. Mixed simulator and summary access stays unchanged.
SECURITY_DRIFT_SHA256 = (
    "947693762434dad62d1f13912bbdc124948265f0110aa10b4450afdec1d11225"
)
SECURITY_DRIFT_COUNT = 33


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_openapi_yaml() -> dict[str, Any]:
    path = _repo_root() / "api" / "openapi.yaml"
    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    assert isinstance(data, dict)
    return data


def _load_fastapi_openapi() -> dict[str, Any]:
    from app.main import app

    schema = app.openapi()
    assert isinstance(schema, dict)
    return schema


def _resolve_ref(value: Any, document: dict[str, Any]) -> Any:
    if not isinstance(value, dict) or set(value) != {"$ref"}:
        return value
    reference = value["$ref"]
    if not isinstance(reference, str) or not reference.startswith("#/"):
        return value
    current: Any = document
    for raw_part in reference[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        current = current[part]
    return _resolve_ref(current, document)


def _drop_inert_nullable(schema: dict[str, Any]) -> dict[str, Any]:
    """Remove a `nullable` that asserts nothing, the way `title` is removed.

    011/`F-011-10`: in OpenAPI 3.0.3 `nullable` modifies a sibling `type` and nothing else. On a
    schema with no `type` it permits nothing, so comparing it is comparing noise - and the two
    sides produce that noise for different reasons. `api/openapi.yaml` may not contain the form at
    all any more (`tests/contract/test_p011_nullable_needs_a_sibling_type.py` forbids it), while
    FastAPI still emits it for every `Optional[Any]` field, which no canon edit can answer.

    Dropping it is not a weakening: an untyped schema already admits null. Measured when
    introduced - with the canon fixed but this normalization absent, the two `Optional[Any]` seed
    bodies drifted forever with `seed: {}` against `seed: {nullable: true}`; with it they match
    and the count returns to where it was.
    """

    if schema.get("nullable") is True and "type" not in schema:
        return {key: value for key, value in schema.items() if key != "nullable"}
    return schema


def _normalize_schema(
    value: Any,
    document: dict[str, Any],
    *,
    parameter: bool = False,
) -> Any:
    value = _resolve_ref(value, document)
    if not isinstance(value, dict):
        return value

    all_of = value.get("allOf")
    if len(value) == 1 and isinstance(all_of, list) and len(all_of) == 1:
        return _normalize_schema(all_of[0], document, parameter=parameter)

    # 011/T1108: the canon's only way to say "X or null" in OpenAPI 3.0.3 is a `oneOf` with an
    # explicit null branch - `nullable` beside a composition asserts nothing, which is `F-011-10`,
    # and the guard forbids it. FastAPI emits the 3.1 spelling, which the `anyOf` branch below
    # already collapses to `{..., nullable: True}`. Collapsing the canon's spelling the same way is
    # the symmetric half: without it four properties drift on spelling alone while meaning exactly
    # the same thing, and the ledger records a difference that does not exist.
    one_of = value.get("oneOf")
    if len(value) == 1 and isinstance(one_of, list) and len(one_of) == 2:
        null_branches = [
            item for item in one_of if _resolve_ref(item, document).get("enum") == [None]
        ]
        others = [
            item for item in one_of if _resolve_ref(item, document).get("enum") != [None]
        ]
        if len(null_branches) == 1 and len(others) == 1:
            normalized_other = _normalize_schema(others[0], document, parameter=parameter)
            if parameter:
                return normalized_other
            if isinstance(normalized_other, dict) and "type" in normalized_other:
                return {**normalized_other, "nullable": True}

    any_of = value.get("anyOf")
    if isinstance(any_of, list) and len(any_of) == 2:
        non_null = [
            item for item in any_of if _resolve_ref(item, document) != {"type": "null"}
        ]
        if len(non_null) == 1:
            normalized = _normalize_schema(non_null[0], document, parameter=parameter)
            if parameter:
                return normalized
            if isinstance(normalized, dict):
                if "type" in normalized:
                    return {**normalized, "nullable": True}
                if any(key in normalized for key in ("oneOf", "anyOf", "allOf")):
                    # 011/T1108: `nullable` beside a composition asserts nothing, so dropping it
                    # here would silently erase the nullability the `anyOf` carried - a canon that
                    # declares a composed field non-nullable would then compare EQUAL to a model
                    # that declares it Optional, which is the F-011-10 defect made invisible to
                    # the gate. State the null explicitly instead of losing it. No site reaches
                    # this branch today; it is here so that the first one to do so is measured
                    # rather than absorbed.
                    return {"oneOf": [normalized, {"enum": [None]}]}
                # A typeless, uncomposed schema already admits null, so there is nothing to keep.
                return normalized

    normalized: dict[str, Any] = {}
    for key, item in value.items():
        if key in FRAMEWORK_SCHEMA_NOISE:
            continue
        if key == "required" and isinstance(item, list):
            normalized[key] = sorted(item)
        elif isinstance(item, dict):
            normalized[key] = _normalize_schema(item, document, parameter=parameter)
        elif isinstance(item, list):
            normalized[key] = [
                _normalize_schema(element, document, parameter=parameter)
                if isinstance(element, dict)
                else element
                for element in item
            ]
        else:
            normalized[key] = item
    return _drop_inert_nullable(normalized)


def _operation_pairs(
    canonical: dict[str, Any], generated: dict[str, Any]
) -> list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]]:
    pairs = []
    for path, canonical_item in sorted(canonical["paths"].items()):
        generated_item = generated["paths"][f"/api/v1{path}"]
        for method in sorted(set(canonical_item) & HTTP_METHODS):
            key = f"{method.upper()} {path}"
            pairs.append(
                (
                    key,
                    canonical_item[method],
                    generated_item[method],
                    canonical_item,
                    generated_item,
                )
            )
    return pairs


def _raw_parameters(operation: dict[str, Any], path_item: dict[str, Any]) -> list[Any]:
    return [*(path_item.get("parameters") or []), *(operation.get("parameters") or [])]


def _normalized_parameters(
    operation: dict[str, Any],
    path_item: dict[str, Any],
    document: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    parameters: dict[tuple[str, str], dict[str, Any]] = {}
    for raw_parameter in _raw_parameters(operation, path_item):
        parameter = _resolve_ref(raw_parameter, document)
        name = str(parameter.get("name") or "")
        location = str(parameter.get("in") or "")
        identity = (location, name)
        assert (
            identity not in parameters
        ), f"Duplicate OpenAPI parameter identity: in={location!r}, name={name!r}"

        required = bool(parameter.get("required"))
        schema = _normalize_schema(
            parameter.get("schema") or {}, document, parameter=True
        )
        parameters[identity] = {"required": required, "schema": schema}
    return dict(sorted(parameters.items()))


def _display_parameters(
    parameters: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
        f"{location}:{name}": value
        for (location, name), value in sorted(parameters.items())
    }


def _request_body(
    operation: dict[str, Any], document: dict[str, Any]
) -> dict[str, Any] | None:
    raw_body = operation.get("requestBody")
    if raw_body is None:
        return None
    body = _resolve_ref(raw_body, document)
    content = body.get("content") or {}
    return {
        "required": bool(body.get("required")),
        "content": {
            media_type: _normalize_schema(media.get("schema") or {}, document)
            for media_type, media in sorted(content.items())
        },
    }


def _normalized_responses(
    operation: dict[str, Any], document: dict[str, Any]
) -> dict[str, Any]:
    responses: dict[str, Any] = {}
    for raw_status, raw_response in (operation.get("responses") or {}).items():
        status = str(raw_status)
        response = _resolve_ref(raw_response, document)
        content = response.get("content") or {}
        responses[status] = {
            "content": {
                media_type: _normalize_schema(media.get("schema") or {}, document)
                for media_type, media in sorted(content.items())
            }
        }
    return dict(sorted(responses.items()))


def _normalized_security(
    operation: dict[str, Any], path_item: dict[str, Any], document: dict[str, Any]
) -> dict[str, Any]:
    requirements = operation.get("security", document.get("security") or [])
    schemes = (document.get("components") or {}).get("securitySchemes") or {}
    normalized_requirements: list[list[dict[str, Any]]] = []
    for requirement in requirements:
        normalized_and_requirement: list[dict[str, Any]] = []
        for scheme_name, scopes in requirement.items():
            scheme = _resolve_ref(schemes.get(scheme_name) or {}, document)
            scheme_type = scheme.get("type")
            if (
                scheme_type == "http" and scheme.get("scheme") == "bearer"
            ) or scheme_type == "oauth2":
                transport = "bearer"
            elif scheme_type == "apiKey":
                transport = f"apiKey:{scheme.get('in')}:{scheme.get('name')}"
            else:
                transport = f"scheme:{scheme_name}"
            normalized_and_requirement.append(
                {
                    "transport": transport,
                    "scopes": sorted(str(scope) for scope in (scopes or [])),
                }
            )
        normalized_requirements.append(
            sorted(
                normalized_and_requirement,
                key=lambda item: json.dumps(item, sort_keys=True),
            )
        )

    header_transports: dict[tuple[str, str], dict[str, Any]] = {}
    for raw_parameter in _raw_parameters(operation, path_item):
        parameter = _resolve_ref(raw_parameter, document)
        name = str(parameter.get("name") or "")
        location = str(parameter.get("in") or "")
        if location == "header" and name in AUTH_TRANSPORT_HEADERS:
            identity = (location, name)
            assert identity not in header_transports
            header_transports[identity] = {
                "name": name,
                "in": location,
                "required": bool(parameter.get("required")),
                "schema": _normalize_schema(
                    parameter.get("schema") or {}, document, parameter=True
                ),
            }
    return {
        "requirements": normalized_requirements,
        "header_transports": [
            header_transports[identity] for identity in sorted(header_transports)
        ],
    }


def _drift_digest(drift: dict[str, Any]) -> str:
    payload = json.dumps(
        drift, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _assert_drift_ratchet(
    name: str,
    drift: dict[str, Any],
    expected_digest: str,
    expected_count: int,
) -> None:
    actual_digest = _drift_digest(drift)
    assert len(drift) == expected_count, (
        f"{name} entry count changed: expected={expected_count}; actual={len(drift)}. "
        f"digest={actual_digest}; normalized_diff={json.dumps(drift, indent=2, sort_keys=True)}"
    )
    assert actual_digest == expected_digest, (
        f"{name} changed. Review current/intended behavior before updating the ratchet. "
        f"digest={actual_digest}; normalized_diff={json.dumps(drift, indent=2, sort_keys=True)}"
    )


def test_openapi_yaml_is_well_formed() -> None:
    spec = _load_openapi_yaml()
    assert spec.get("openapi")
    assert isinstance(spec.get("info"), dict)
    assert isinstance(spec.get("paths"), dict)
    assert spec["paths"], "OpenAPI spec has no paths"


def test_admin_equivalent_mutation_inputs_preserve_canonical_bounds() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()

    canonical_schemas = canonical["components"]["schemas"]
    equivalent_code = canonical_schemas["EquivalentCode"]
    equivalent_precision = canonical_schemas["Equivalent"]["properties"]["precision"]
    canonical_create = canonical_schemas["AdminEquivalentCreateRequest"]["properties"]
    canonical_update = canonical_schemas["AdminEquivalentUpdateRequest"]["properties"]

    assert equivalent_code["pattern"] == r"^[A-Z0-9_]{1,16}$"
    assert equivalent_precision["minimum"] == 0
    # 8, narrowed from 18 on 2026-08-25 (012 / S1): the storage scale of `Numeric(20, 8)` and
    # the protocol's own 0-8 (`docs/ru/02-protocol-spec.md:155`). The number is asserted as a
    # literal on purpose - reading it out of the canon would make this test agree with any
    # bound the canon happens to carry.
    assert equivalent_precision["maximum"] == 8
    assert canonical_create["code"] == {"$ref": "#/components/schemas/EquivalentCode"}
    for properties in (canonical_create, canonical_update):
        assert properties["precision"]["minimum"] == equivalent_precision["minimum"]
        assert properties["precision"]["maximum"] == equivalent_precision["maximum"]

    generated_schemas = generated["components"]["schemas"]
    create_properties = generated_schemas["AdminEquivalentCreateRequest"]["properties"]
    update_properties = generated_schemas["AdminEquivalentUpdateRequest"]["properties"]

    assert create_properties["code"]["pattern"] == equivalent_code["pattern"]
    for properties in (create_properties, update_properties):
        precision = _normalize_schema(properties["precision"], generated)
        assert precision["minimum"] == equivalent_precision["minimum"]
        assert precision["maximum"] == equivalent_precision["maximum"]


def test_the_four_equivalent_path_routes_accept_a_code_in_any_case_and_the_stored_code_stays_strict() -> None:
    """033 A, item 5: PATCH, DELETE, usage and the integrity-hold clear normalise the path code
    (`equivalents_core.canonical_code`), so the canon's path parameter admits lower case on all four, while the
    STORED `EquivalentCode` keeps `^[A-Z0-9_]{1,16}$`. Each pattern is asserted as a literal on purpose."""

    canonical = _load_openapi_yaml()
    schemas = canonical["components"]["schemas"]
    assert schemas["EquivalentCode"]["pattern"] == r"^[A-Z0-9_]{1,16}$"

    routes = [
        ("/admin/equivalents/{code}", "patch"),
        ("/admin/equivalents/{code}", "delete"),
        ("/admin/equivalents/{code}/usage", "get"),
        ("/admin/equivalents/{code}/integrity-hold/clear", "post"),
    ]
    for path, method in routes:
        operation = canonical["paths"][path][method]
        (parameter,) = [p for p in operation["parameters"] if p.get("in") == "path" and p["name"] == "code"]
        resolved = _resolve_ref(parameter["schema"], canonical)
        assert resolved["pattern"] == r"^[A-Za-z0-9_]{1,16}$", (path, method)
        assert parameter["schema"] != {"$ref": "#/components/schemas/EquivalentCode"}, (path, method)
        assert "400" in operation["responses"], (path, method)


def test_equivalent_reads_preserve_legacy_visibility_without_weakening_mutations() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()
    canonical_schemas = canonical["components"]["schemas"]
    generated_schemas = generated["components"]["schemas"]

    list_item_ref = {"$ref": "#/components/schemas/StoredEquivalent"}
    assert canonical_schemas["EquivalentsList"]["properties"]["items"]["items"] == (
        list_item_ref
    )
    assert generated_schemas["EquivalentsList"]["properties"]["items"]["items"] == (
        list_item_ref
    )

    strict = canonical_schemas["Equivalent"]
    stored = canonical_schemas["StoredEquivalent"]
    assert set(stored["properties"]) == set(strict["properties"])
    assert set(stored["required"]) == set(strict["required"])
    assert stored["properties"]["code"] == {"type": "string"}
    assert stored["properties"]["precision"] == {"type": "integer"}

    generated_stored = generated_schemas["StoredEquivalent"]
    assert set(generated_stored["properties"]) == set(strict["properties"])
    assert set(generated_stored["required"]) == set(strict["required"])
    assert generated_stored["properties"]["code"]["type"] == "string"
    assert "pattern" not in generated_stored["properties"]["code"]
    assert generated_stored["properties"]["precision"]["type"] == "integer"
    assert "minimum" not in generated_stored["properties"]["precision"]
    assert "maximum" not in generated_stored["properties"]["precision"]

    canonical_patch = canonical["paths"]["/admin/equivalents/{code}"]["patch"]
    canonical_errors = _normalized_responses(canonical_patch, canonical)
    error_envelope = _normalize_schema(
        {"$ref": "#/components/schemas/ErrorEnvelope"}, canonical
    )
    assert canonical_errors["409"]["content"]["application/json"] == error_envelope
    generated_409 = generated["paths"]["/api/v1/admin/equivalents/{code}"][
        "patch"
    ]["responses"]["409"]
    assert generated_409["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorEnvelope"
    }


def _assert_exact_object_schema(
    schema: dict[str, Any],
    *,
    properties: set[str],
    required: set[str],
) -> None:
    assert schema["type"] == "object"
    assert set(schema["properties"]) == properties
    assert set(schema["required"]) == required
    assert schema.get("additionalProperties") is False


def test_selected_admin_and_integrity_success_schemas_are_exact() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()
    schemas = canonical["components"]["schemas"]
    generated_schemas = generated["components"]["schemas"]

    operation_refs = {
        ("post", "/admin/participants/{pid}/freeze"): "AdminParticipantStatusResponse",
        ("post", "/admin/participants/{pid}/unfreeze"): "AdminParticipantStatusResponse",
        ("post", "/admin/equivalents"): "Equivalent",
        ("patch", "/admin/equivalents/{code}"): "Equivalent",
        ("delete", "/admin/equivalents/{code}"): "AdminDeleteResponse",
        ("get", "/admin/equivalents/{code}/usage"): "AdminEquivalentUsageResponse",
        ("get", "/integrity/status"): "IntegrityStatusResponse",
        ("post", "/integrity/verify"): "IntegrityVerifyResponse",
    }
    # 018/T1806: both integrity repair operations are removed, not closed. Neither document may
    # carry them again; a returning route would reappear in the generated half first.
    # 032 F-5, F-6: ban/unban, feature-flags and whoami are removed by the owner's decision of 2026-10-07 (no client;
    # the flags are `PATCH /admin/config` keys), held out of both documents the same way.
    for removed in (
        "/integrity/repair/net-mutual-debts",
        "/integrity/repair/cap-debts-to-trust-limits",
        "/admin/participants/{pid}/ban",
        "/admin/participants/{pid}/unban",
        "/admin/feature-flags",
        "/admin/whoami",
        # 032 S5 (F-1, F-2, F-4, A-4): the incidents list, admin abort, the bottlenecks list and the admin copy of the
        # cycle search are removed by the owner's decision of 2026-10-07; the public `/clearing/cycles` stays.
        "/admin/incidents",
        "/admin/transactions/{tx_id}/abort",
        "/admin/trustlines/bottlenecks",
        "/admin/clearing/cycles",
    ):
        assert removed not in canonical["paths"]
        assert f"/api/v1{removed}" not in generated["paths"]
    assert "/clearing/cycles" in canonical["paths"]
    for component in (
        "AdminAbortTxResponse",
        "AdminIncidentsListResponse",
        "AdminIncidentItem",
        "AdminGraphIncidentItem",
        "AdminTrustLinesBottlenecksResponse",
        "AdminClearingCyclesResponse",
        "AdminParticipantActivity",
    ):
        assert component not in schemas
        assert component not in generated_schemas
    # 032 S5: the two narrowed reads carry exactly the surviving fields on both halves.
    for component, properties in {
        "AdminLiquiditySummaryResponse": {
            "equivalent", "updated_at", "active_trustlines", "total_limit", "total_used", "total_available",
        },
        "AdminParticipantMetricsResponse": {"pid", "equivalent", "balance_rows"},
    }.items():
        assert set(schemas[component]["properties"]) == properties
        assert set(schemas[component]["required"]) == properties
        assert set(generated_schemas[component]["properties"]) == properties
    for (method, path), component in operation_refs.items():
        expected_ref = f"#/components/schemas/{component}"
        canonical_schema = canonical["paths"][path][method]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        generated_schema = generated["paths"][f"/api/v1{path}"][method]["responses"][
            "200"
        ]["content"]["application/json"]["schema"]
        assert canonical_schema == {"$ref": expected_ref}
        assert generated_schema == {"$ref": expected_ref}

    exact_shapes = {
        "AdminParticipantStatusResponse": (
            {"pid", "status"},
            {"pid", "status"},
        ),
        "AdminDeleteResponse": ({"deleted"}, {"deleted"}),
        "AdminEquivalentUsageResponse": (
            {"code", "trustlines", "debts", "integrity_checkpoints"},
            {"code", "trustlines", "debts", "integrity_checkpoints"},
        ),
        "IntegrityStatusResponse": (
            {"status", "last_check", "equivalents", "alerts"},
            {"status", "last_check", "equivalents", "alerts"},
        ),
        "IntegrityVerifyResponse": (
            {"status", "checked_at", "equivalents", "alerts"},
            {"status", "checked_at", "equivalents", "alerts"},
        ),
    }
    for component, (properties, required) in exact_shapes.items():
        _assert_exact_object_schema(
            schemas[component],
            properties=properties,
            required=required,
        )
        assert set(generated_schemas[component]["properties"]) == properties

    generated_exact_components = {
        "AdminParticipantStatusResponse",
        "AdminDeleteResponse",
        "AdminEquivalentUsageResponse",
    }
    for component in generated_exact_components:
        properties, required = exact_shapes[component]
        _assert_exact_object_schema(
            generated_schemas[component],
            properties=properties,
            required=required,
        )

    # These response models have defaults, so Pydantic's generated construction
    # schema is intentionally looser than the serialized response projection.
    # Pin that distinction explicitly instead of letting requiredness/extras go
    # unchecked; the canonical response remains exact and both routes pass alerts.
    for component, required in {
        "IntegrityStatusResponse": {"status", "last_check", "equivalents"},
        "IntegrityVerifyResponse": {"status", "checked_at", "equivalents"},
    }.items():
        generated_schema = generated_schemas[component]
        assert set(generated_schema["required"]) == required
        assert "additionalProperties" not in generated_schema

    assert schemas["AdminParticipantStatusResponse"]["properties"]["status"][
        "enum"
    ] == ["active", "suspended"]
    assert schemas["Equivalent"]["properties"]["code"] == {
        "$ref": "#/components/schemas/EquivalentCode"
    }
    assert set(schemas["Equivalent"]["properties"]) == {
        "code",
        "symbol",
        "description",
        "precision",
        "metadata",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(schemas["Equivalent"]["required"]) == {
        "code",
        "precision",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert "additionalProperties" not in schemas["Equivalent"]
    assert set(generated_schemas["Equivalent"]["properties"]) == set(
        schemas["Equivalent"]["properties"]
    )
    assert set(generated_schemas["Equivalent"]["required"]) == set(
        schemas["Equivalent"]["required"]
    )
    assert schemas["Equivalent"]["properties"]["precision"]["minimum"] == 0
    # 8, narrowed from 18 on 2026-08-25 (012 / S1) - see the note in
    # `test_admin_equivalent_mutation_inputs_preserve_canonical_bounds`.
    assert schemas["Equivalent"]["properties"]["precision"]["maximum"] == 8
    assert generated_schemas["Equivalent"]["properties"]["code"]["pattern"] == (
        schemas["EquivalentCode"]["pattern"]
    )
    assert (
        generated_schemas["Equivalent"]["properties"]["precision"]["minimum"]
        == schemas["Equivalent"]["properties"]["precision"]["minimum"]
    )
    assert (
        generated_schemas["Equivalent"]["properties"]["precision"]["maximum"]
        == schemas["Equivalent"]["properties"]["precision"]["maximum"]
    )
    for timestamp_field in ("created_at", "updated_at"):
        assert schemas["Equivalent"]["properties"][timestamp_field]["format"] == (
            "date-time"
        )
        assert (
            generated_schemas["Equivalent"]["properties"][timestamp_field]["format"]
            == "date-time"
        )

    health_values = ["healthy", "warning", "critical"]
    assert schemas["IntegrityStatusResponse"]["properties"]["status"]["enum"] == (
        health_values
    )
    assert schemas["IntegrityVerifyResponse"]["properties"]["status"]["enum"] == (
        health_values
    )


def test_run_status_schema_preserves_stop_and_counter_fields() -> None:
    canonical = _load_openapi_yaml()
    schema = canonical["components"]["schemas"]["RunStatus"]
    generated = _load_fastapi_openapi()["components"]["schemas"]["RunStatus"]

    _assert_exact_object_schema(
        schema,
        properties={
            "api_version",
            "run_id",
            "scenario_id",
            "mode",
            "state",
            "started_at",
            "stopped_at",
            "stop_requested_at",
            "stop_source",
            "stop_reason",
            "stop_client",
            "pause_reason",
            "sim_time_ms",
            "intensity_percent",
            "ops_sec",
            "queue_depth",
            "errors_total",
            "committed_total",
            "rejected_total",
            "attempts_total",
            "timeouts_total",
            "errors_last_1m",
            "consec_all_rejected_ticks",
            "episode_progress",
            "last_error",
            "last_event_type",
            "current_phase",
        },
        required={"api_version", "run_id", "scenario_id", "mode", "state"},
    )
    assert set(generated["properties"]) == set(schema["properties"])
    assert set(generated["required"]) == {"run_id", "scenario_id", "mode", "state"}

    for name in {
        "sim_time_ms",
        "intensity_percent",
        "ops_sec",
        "queue_depth",
        "errors_total",
        "committed_total",
        "rejected_total",
        "attempts_total",
        "timeouts_total",
        "errors_last_1m",
        "consec_all_rejected_ticks",
    }:
        assert schema["properties"][name]["nullable"] is True
        assert schema["properties"][name]["minimum"] == 0

    for name in {"started_at", "stopped_at", "stop_requested_at"}:
        assert schema["properties"][name]["nullable"] is True
        assert schema["properties"][name]["format"] == "date-time"
    for name in {"stop_source", "stop_reason", "stop_client"}:
        assert schema["properties"][name] == {"type": "string", "nullable": True}


def test_simulator_event_union_tracks_producer_families_and_wire_aliases() -> None:
    from app.schemas.simulator import (
        SimulatorEvent,
        SimulatorRunStatusEvent,
        SimulatorTxFailedEvent,
        SimulatorTxUpdatedEvent,
    )

    canonical = _load_openapi_yaml()
    schemas = canonical["components"]["schemas"]
    expected_refs = [
        f"#/components/schemas/{event_type.__name__}"
        for event_type in get_args(SimulatorEvent)
    ]

    assert [item["$ref"] for item in schemas["SimulatorEvent"]["oneOf"]] == (
        expected_refs
    )
    assert expected_refs == [
        "#/components/schemas/SimulatorTxUpdatedEvent",
        "#/components/schemas/SimulatorTxFailedEvent",
        "#/components/schemas/SimulatorClearingDoneEvent",
        "#/components/schemas/SimulatorTopologyChangedEvent",
        "#/components/schemas/SimulatorRunStatusEvent",
    ]

    for model in (SimulatorTxUpdatedEvent, SimulatorTxFailedEvent):
        model_properties = model.model_json_schema(by_alias=True)["properties"]
        assert "from" in model_properties
        assert "from_" not in model_properties
    for component in ("SimulatorTxUpdatedEvent", "SimulatorTxFailedEvent"):
        assert "from" in schemas[component]["properties"]
        assert "from_" not in schemas[component]["properties"]
    assert schemas["SimulatorEventEdgeRef"]["required"] == ["from", "to"]
    assert "from_" not in schemas["SimulatorEventEdgeRef"]["properties"]

    assert "SimulatorAuditDriftEvent" not in schemas  # 028 F-028-35 (owner В-11): the event is removed
    assert set(schemas["SimulatorTopologyChangedEvent"]["properties"]) == {
        "event_id",
        "ts",
        "type",
        "equivalent",
        "payload",
        "reason",
    }
    assert set(schemas["TopologyChangedPayload"]["properties"]) == {
        "added_nodes",
        "removed_nodes",
        "frozen_nodes",
        "added_edges",
        "removed_edges",
        "frozen_edges",
        "node_patch",
        "edge_patch",
    }
    assert schemas["SimulatorTxUpdatedEvent"]["properties"]["amount_flyout"] == {
        "type": "boolean",
        "nullable": True,
    }
    assert set(schemas["SimulatorRunStatusEvent"]["properties"]) == {
        "event_id",
        "ts",
        "type",
        "run_id",
        "scenario_id",
        "state",
        "sim_time_ms",
        "intensity_percent",
        "ops_sec",
        "queue_depth",
        "attempts_total",
        "committed_total",
        "rejected_total",
        "errors_total",
        "timeouts_total",
        "consec_all_rejected_ticks",
        "last_event_type",
        "current_phase",
        "last_error",
        "pause_reason",
    }
    assert set(SimulatorRunStatusEvent.model_json_schema()["properties"]) == set(
        schemas["SimulatorRunStatusEvent"]["properties"]
    )


def test_simulator_events_documents_replay_cursor_and_gone_response() -> None:
    spec = _load_openapi_yaml()
    generated = _load_fastapi_openapi()
    for canonical_path, generated_path in (
        ("/simulator/events", "/api/v1/simulator/events"),
        (
            "/simulator/runs/{run_id}/events",
            "/api/v1/simulator/runs/{run_id}/events",
        ),
    ):
        path_item = spec["paths"][canonical_path]
        operation = path_item["get"]
        generated_item = generated["paths"][generated_path]
        generated_operation = generated_item["get"]

        parameters = _normalized_parameters(operation, path_item, spec)
        assert parameters[("header", "Last-Event-ID")] == {
            "required": False,
            "schema": {"type": "string"},
        }
        assert _normalized_parameters(
            generated_operation, generated_item, generated
        )[("header", "Last-Event-ID")] == parameters[("header", "Last-Event-ID")]

        responses = _normalized_responses(operation, spec)
        assert responses["410"]["content"]["application/json"] == _normalize_schema(
            {"$ref": "#/components/schemas/ErrorEnvelope"}, spec
        )
        assert generated_operation["responses"]["410"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/ErrorEnvelope"}

        without_cursor = copy.deepcopy(operation)
        without_cursor["parameters"] = [
            parameter
            for parameter in without_cursor["parameters"]
            if parameter.get("name") != "Last-Event-ID"
        ]
        assert parameters != _normalized_parameters(without_cursor, path_item, spec)

        without_gone = copy.deepcopy(operation)
        del without_gone["responses"]["410"]
        assert responses != _normalized_responses(without_gone, spec)


def test_payment_create_declares_exact_response_statuses_and_error_envelopes() -> None:
    spec = _load_openapi_yaml()
    operation = spec["paths"]["/payments"]["post"]
    responses = _normalized_responses(operation, spec)

    assert set(responses) == {
        "200",
        "400",
        "401",
        "403",
        "404",
        "409",
        "422",
        "429",
        "500",
        "504",
    }
    error_envelope = _normalize_schema(
        {"$ref": "#/components/schemas/ErrorEnvelope"},
        spec,
    )
    for status in {"400", "403", "404", "409", "422", "429", "500", "504"}:
        assert responses[status]["content"]["application/json"] == error_envelope

    unauthorized = responses["401"]["content"]["application/json"]
    assert unauthorized == {
        "oneOf": [
            error_envelope,
            {
                "properties": {"detail": {"type": "string"}},
                "required": ["detail"],
                "type": "object",
            },
        ]
    }


def test_security_normalization_preserves_anonymous_or_and_scopes() -> None:
    document = {
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer"},
                "TenantKey": {"type": "apiKey", "in": "header", "name": "X-Tenant"},
            }
        }
    }
    required = {"security": [{"BearerAuth": ["read"]}]}
    optional = {
        "security": [
            {},
            {"BearerAuth": ["read"], "TenantKey": ["tenant"]},
        ]
    }

    required_normalized = _normalized_security(required, {}, document)
    optional_normalized = _normalized_security(optional, {}, document)

    assert required_normalized != optional_normalized
    assert optional_normalized["requirements"][0] == []
    assert optional_normalized["requirements"][1] == [
        {"transport": "bearer", "scopes": ["read"]},
        {"transport": "apiKey:header:X-Tenant", "scopes": ["tenant"]},
    ]


@pytest.mark.parametrize(
    ("field", "mutated_value"),
    [("required", True), ("schema", {"type": "integer"})],
)
def test_generated_transport_header_mutations_are_not_filtered(
    field: str, mutated_value: Any
) -> None:
    generated = _load_fastapi_openapi()
    path_item = generated["paths"][
        "/api/v1/simulator/runs/{run_id}/actions/payment-real"
    ]
    operation = path_item["post"]
    baseline_parameters = _normalized_parameters(operation, path_item, generated)

    assert ("header", "X-Admin-Token") in baseline_parameters
    assert ("header", "X-Simulator-Owner") in baseline_parameters

    mutated_operation = copy.deepcopy(operation)
    owner_header = next(
        parameter
        for parameter in mutated_operation["parameters"]
        if parameter.get("name") == "X-Simulator-Owner"
    )
    owner_header[field] = mutated_value

    assert baseline_parameters != _normalized_parameters(
        mutated_operation, path_item, generated
    )
    assert _normalized_security(operation, path_item, generated) != _normalized_security(
        mutated_operation, path_item, generated
    )


def test_canonical_admin_headers_follow_production_policy() -> None:
    canonical = _load_openapi_yaml()
    headers = []
    for path_item in canonical["paths"].values():
        for method, operation in path_item.items():
            if method not in HTTP_METHODS:
                continue
            for raw_parameter in _raw_parameters(operation, path_item):
                parameter = _resolve_ref(raw_parameter, canonical)
                if parameter.get("name") == "X-Admin-Token":
                    headers.append(parameter)

    assert headers, "Canonical OpenAPI declares no admin-token transports"
    for header in headers:
        assert header.get("in") == "header"
        assert header.get("required") is True
        assert _normalize_schema(header.get("schema") or {}, canonical) == {
            "type": "string"
        }


def test_content_normalization_detects_extra_media_types() -> None:
    operation = {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        },
        "responses": {
            "200": {
                "content": {"application/json": {"schema": {"type": "object"}}}
            }
        },
    }
    mutated = copy.deepcopy(operation)
    mutated["requestBody"]["content"]["text/plain"] = {
        "schema": {"type": "string"}
    }
    mutated["responses"]["200"]["content"]["text/plain"] = {
        "schema": {"type": "string"}
    }

    assert _request_body(operation, {}) != _request_body(mutated, {})
    assert _normalized_responses(operation, {}) != _normalized_responses(mutated, {})


@pytest.mark.asyncio
async def test_served_openapi_validation_statuses_are_not_filterable_noise(
    client,
) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    generated = response.json()
    non_action = generated["paths"]["/api/v1/auth/challenge"]["post"]
    action = generated["paths"][
        "/api/v1/simulator/runs/{run_id}/actions/payment-real"
    ]["post"]

    assert non_action["responses"]["422"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/ErrorEnvelope"}
    assert action["responses"]["422"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/ErrorEnvelope"}
    assert action["responses"]["400"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SimulatorActionError"
    }

    without_validation = copy.deepcopy(non_action)
    without_validation["responses"].pop("422")
    assert _normalized_responses(non_action, generated) != _normalized_responses(
        without_validation, generated
    )
    without_transport_validation = copy.deepcopy(action)
    without_transport_validation["responses"].pop("422")
    assert _normalized_responses(action, generated) != _normalized_responses(
        without_transport_validation, generated
    )


def test_root_health_and_versioned_api_are_explicitly_classified() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()
    generated_paths = set(generated["paths"])

    assert ROOT_HEALTH_PATHS <= generated_paths
    assert {f"/api/v1{path}" for path in ROOT_HEALTH_PATHS} <= generated_paths
    assert ROOT_HEALTH_PATHS <= set(canonical["paths"])
    assert {
        path for path in generated_paths if path.startswith("/health")
    } == ROOT_HEALTH_PATHS
    assert {path for path in generated_paths if not path.startswith("/api/v1/")} == {
        *ROOT_HEALTH_PATHS,
        "/metrics",
    }
    for path in sorted(ROOT_HEALTH_PATHS):
        root_operation = generated["paths"][path]["get"]
        versioned_operation = generated["paths"][f"/api/v1{path}"]["get"]
        root_item = generated["paths"][path]
        versioned_item = generated["paths"][f"/api/v1{path}"]
        assert _normalized_parameters(
            root_operation, root_item, generated
        ) == _normalized_parameters(versioned_operation, versioned_item, generated)
        assert _request_body(root_operation, generated) == _request_body(
            versioned_operation, generated
        )
        # 2026-08-23 / p011_t1103a: the twins now differ by exactly one status, and the
        # difference is real rather than drift. The versioned route is mounted under
        # `Depends(deps.rate_limit)` and can answer 429; the root route is declared with
        # @app.get, inherits no router dependencies, and cannot (`F-011-4`). T1103b decided on
        # 2026-08-23 to keep that asymmetry, so the declaration states it instead of hiding it.
        # Everything else about the twins must still match exactly.
        root_responses = _normalized_responses(root_operation, generated)
        versioned_responses = _normalized_responses(versioned_operation, generated)
        assert "429" not in root_responses, (
            f"{path} is outside the limiter but declares 429"
        )
        assert "429" in versioned_responses, (
            f"/api/v1{path} is rate limited but does not declare 429"
        )
        assert root_responses == {
            status: schema
            for status, schema in versioned_responses.items()
            if status != "429"
        }
        assert _normalized_security(
            root_operation, root_item, generated
        ) == _normalized_security(versioned_operation, versioned_item, generated)


def test_openapi_paths_methods_business_parameter_identities_and_required_bodies_match_and_schemas_are_ratcheted() -> (
    None
):
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()

    canonical_paths = set(canonical["paths"])
    generated_versioned_paths = {
        path.removeprefix("/api/v1")
        for path in generated["paths"]
        if path.startswith("/api/v1/")
    }
    assert generated_versioned_paths == canonical_paths

    parameter_schema_drift: dict[str, Any] = {}
    transport_header_drift: dict[str, Any] = {}
    request_schema_drift: dict[str, Any] = {}
    for (
        key,
        canonical_operation,
        generated_operation,
        canonical_item,
        generated_item,
    ) in _operation_pairs(canonical, generated):
        assert {name for name in canonical_item if name in HTTP_METHODS} == {
            name for name in generated_item if name in HTTP_METHODS
        }, f"Method drift for {key}"

        canonical_parameters = _normalized_parameters(
            canonical_operation, canonical_item, canonical
        )
        generated_parameters = _normalized_parameters(
            generated_operation,
            generated_item,
            generated,
        )
        canonical_transports = {
            identity: value
            for identity, value in canonical_parameters.items()
            if identity[0] == "header" and identity[1] in AUTH_TRANSPORT_HEADERS
        }
        generated_transports = {
            identity: value
            for identity, value in generated_parameters.items()
            if identity[0] == "header" and identity[1] in AUTH_TRANSPORT_HEADERS
        }
        if canonical_transports != generated_transports:
            transport_header_drift[key] = {
                "canonical": _display_parameters(canonical_transports),
                "generated": _display_parameters(generated_transports),
            }

        canonical_business_parameters = {
            identity: value
            for identity, value in canonical_parameters.items()
            if identity not in canonical_transports
        }
        generated_business_parameters = {
            identity: value
            for identity, value in generated_parameters.items()
            if identity not in generated_transports
        }
        assert set(generated_business_parameters) == set(
            canonical_business_parameters
        ), (
            f"Parameter identity drift for {key}: "
            f"canonical={sorted(canonical_business_parameters)}; "
            f"generated={sorted(generated_business_parameters)}"
        )
        for identity, canonical_parameter in canonical_business_parameters.items():
            generated_parameter = generated_business_parameters[identity]
            if generated_parameter != canonical_parameter:
                parameter_schema_drift[f"{key} {identity}"] = {
                    "canonical": canonical_parameter,
                    "generated": generated_parameter,
                }

        canonical_body = _request_body(canonical_operation, canonical)
        generated_body = _request_body(generated_operation, generated)
        assert (canonical_body is None) == (
            generated_body is None
        ), f"Request body presence drift for {key}"
        if canonical_body is not None and generated_body is not None:
            assert canonical_body["required"] == generated_body["required"], (
                f"Required request body drift for {key}: "
                f"canonical={canonical_body['required']}; generated={generated_body['required']}"
            )
            if canonical_body["content"] != generated_body["content"]:
                request_schema_drift[key] = {
                    "canonical": canonical_body["content"],
                    "generated": generated_body["content"],
                }

    _assert_drift_ratchet(
        "Parameter schema drift",
        parameter_schema_drift,
        PARAMETER_SCHEMA_DRIFT_SHA256,
        PARAMETER_SCHEMA_DRIFT_COUNT,
    )
    _assert_drift_ratchet(
        "Transport header drift",
        transport_header_drift,
        TRANSPORT_HEADER_DRIFT_SHA256,
        TRANSPORT_HEADER_DRIFT_COUNT,
    )
    _assert_drift_ratchet(
        "Request schema drift",
        request_schema_drift,
        REQUEST_SCHEMA_DRIFT_SHA256,
        REQUEST_SCHEMA_DRIFT_COUNT,
    )


def test_the_normalizer_drops_only_the_nullable_that_says_nothing() -> None:
    """Guard the comparator change made for `F-011-10`.

    `_drop_inert_nullable` removes a keyword from both sides before they are compared, so it can
    hide a real difference if it reaches too far. It must remove `nullable` only where OpenAPI
    3.0.3 gives it no meaning - beside no `type` at all - and must leave every effective one
    standing, at every depth.
    """

    document: dict[str, Any] = {}

    assert _normalize_schema({"nullable": True}, document) == {}
    assert _normalize_schema({"type": "string", "nullable": True}, document) == {
        "type": "string",
        "nullable": True,
    }, "a nullable with a sibling type is the whole point of the keyword and must survive"
    assert _normalize_schema({"type": "object", "nullable": False}, document) == {
        "type": "object",
        "nullable": False,
    }

    nested = _normalize_schema(
        {
            "type": "object",
            "properties": {
                "inert": {"nullable": True},
                "effective": {"type": "integer", "nullable": True},
            },
        },
        document,
    )
    assert nested["properties"] == {
        "inert": {},
        "effective": {"type": "integer", "nullable": True},
    }, "the rule must apply by depth, not only at the top of a schema"

    # And it must not make two genuinely different schemas compare equal.
    assert _normalize_schema({"type": "string"}, document) != _normalize_schema(
        {"type": "string", "nullable": True}, document
    )

    # The risky path is the one the first version of this test did not exercise: the `anyOf`
    # collapse, where the normalizer SYNTHESISES the nullability rather than reading it. If the
    # collapsed branch has no type of its own, dropping the keyword there would erase the fact
    # that the field can be null, and a canon declaring it non-nullable would compare equal to a
    # model declaring it Optional - `F-011-10` made invisible to the gate. Found by T1108.
    composed_nullable = _normalize_schema(
        {"anyOf": [{"oneOf": [{"type": "string"}, {"type": "integer"}]}, {"type": "null"}]},
        document,
    )
    composed_plain = _normalize_schema(
        {"oneOf": [{"type": "string"}, {"type": "integer"}]}, document
    )
    assert composed_nullable != composed_plain, (
        "a composed field that can be null must not normalize to the same thing as one that "
        "cannot"
    )
    assert {"enum": [None]} in composed_nullable["oneOf"]

    # But a typeless, uncomposed schema already admits null, so nothing is added there - this is
    # what keeps the two `Optional[Any]` request bodies matching instead of drifting forever.
    assert _normalize_schema({"anyOf": [{}, {"type": "null"}]}, document) == {}

    # The canon's 3.0.3 spelling of the same thing must collapse to the same normal form as the
    # generated side's 3.1 spelling - otherwise the canon is penalised for using the only wording
    # OpenAPI 3.0.3 allows, and the ledger records a difference that is not one.
    canon_spelling = _normalize_schema(
        {"oneOf": [{"type": "string"}, {"nullable": True, "enum": [None]}]}, document
    )
    generated_spelling = _normalize_schema(
        {"anyOf": [{"type": "string"}, {"type": "null"}]}, document
    )
    assert canon_spelling == generated_spelling == {"type": "string", "nullable": True}

    # And the collapse must not swallow a real two-branch union. `oneOf: [A, B]` with no null
    # branch, and a three-branch union that happens to include null, both stay as they are.
    union = {"oneOf": [{"type": "string"}, {"type": "integer"}]}
    assert _normalize_schema(dict(union), document) == union
    three = {
        "oneOf": [{"type": "string"}, {"type": "integer"}, {"nullable": True, "enum": [None]}]
    }
    assert _normalize_schema(dict(three), document) == {
        "oneOf": [{"type": "string"}, {"type": "integer"}, {"enum": [None]}]
    }, (
        "a union of more than one non-null branch must keep its branches; collapsing it would "
        "erase a real alternative. Only the inert `nullable` on the null branch itself is dropped"
    )


def test_openapi_success_error_responses_and_security_are_ratcheted() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()
    success_schema_drift: dict[str, Any] = {}
    error_response_drift: dict[str, Any] = {}
    security_drift: dict[str, Any] = {}

    for (
        key,
        canonical_operation,
        generated_operation,
        canonical_item,
        generated_item,
    ) in _operation_pairs(canonical, generated):
        canonical_responses = _normalized_responses(canonical_operation, canonical)
        generated_responses = _normalized_responses(generated_operation, generated)
        canonical_success = {
            status: schema
            for status, schema in canonical_responses.items()
            if status.startswith("2")
        }
        generated_success = {
            status: schema
            for status, schema in generated_responses.items()
            if status.startswith("2")
        }
        assert (
            set(canonical_success) == set(generated_success)
        ), f"Success status drift for {key}: canonical={canonical_success}; generated={generated_success}"
        if canonical_success != generated_success:
            success_schema_drift[key] = {
                "canonical": canonical_success,
                "generated": generated_success,
            }

        canonical_errors = {
            status: schema
            for status, schema in canonical_responses.items()
            if not status.startswith("2")
        }
        generated_errors = {
            status: schema
            for status, schema in generated_responses.items()
            if not status.startswith("2")
        }
        if canonical_errors != generated_errors:
            error_response_drift[key] = {
                "canonical": canonical_errors,
                "generated": generated_errors,
            }

        canonical_security = _normalized_security(
            canonical_operation, canonical_item, canonical
        )
        generated_security = _normalized_security(
            generated_operation, generated_item, generated
        )
        if canonical_security != generated_security:
            security_drift[key] = {
                "canonical": canonical_security,
                "generated": generated_security,
            }

    _assert_drift_ratchet(
        "Success response schema drift",
        success_schema_drift,
        SUCCESS_SCHEMA_DRIFT_SHA256,
        SUCCESS_SCHEMA_DRIFT_COUNT,
    )
    _assert_drift_ratchet(
        "Error response drift",
        error_response_drift,
        ERROR_RESPONSE_DRIFT_SHA256,
        ERROR_RESPONSE_DRIFT_COUNT,
    )
    _assert_drift_ratchet(
        "Security drift",
        security_drift,
        SECURITY_DRIFT_SHA256,
        SECURITY_DRIFT_COUNT,
    )


def _property_names(value: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(value, dict):
        properties = value.get("properties")
        if isinstance(properties, dict):
            names.update(str(name) for name in properties)
        for child in value.values():
            names.update(_property_names(child))
    elif isinstance(value, list):
        for child in value:
            names.update(_property_names(child))
    return names


def test_openapi_wire_schemas_use_from_alias_not_python_field_name() -> None:
    canonical = _load_openapi_yaml()
    generated = _load_fastapi_openapi()

    assert "from_" not in _property_names(canonical)
    assert "from_" not in _property_names(generated)
    assert (
        "from" in generated["components"]["schemas"]["SimulatorActionEdgeRef"]["properties"]
    )


@pytest.mark.asyncio
async def test_simulator_action_validation_uses_flat_error_envelope(client) -> None:
    from app.config import settings

    response = await client.post(
        "/api/v1/simulator/runs/missing/actions/payment-real",
        json={},
        headers={"X-Admin-Token": settings.ADMIN_TOKEN},
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == "INVALID_REQUEST"
    assert payload["message"] == "Invalid request"
    assert isinstance(payload.get("details", {}).get("errors"), list)
    assert "error" not in payload


@pytest.mark.asyncio
async def test_simulator_invalid_owner_transport_uses_nested_error_envelope(
    client,
) -> None:
    from app.config import settings

    response = await client.post(
        "/api/v1/simulator/runs/missing/actions/payment-real",
        json={"from_pid": "a", "to_pid": "b", "equivalent": "USD", "amount": "1"},
        headers={
            "X-Admin-Token": settings.ADMIN_TOKEN,
            "X-Simulator-Owner": "invalid owner!",
        },
    )

    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["code"] == "E009"
    assert payload["error"]["message"] == "Invalid X-Simulator-Owner header"
    assert "code" not in payload


@pytest.mark.asyncio
async def test_non_action_validation_keeps_geo_error_envelope(client) -> None:
    response = await client.post("/api/v1/auth/challenge", json={})

    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["code"] == "E009"
    assert isinstance(payload["error"].get("details", {}).get("errors"), list)


def test_core_publishes_hub_and_admin_without_the_development_extension() -> None:
    from app.hub_app import app as core
    from app.main import app as development

    full = development.openapi()
    hub = core.openapi()
    prefix = "/api/v1/simulator/"
    assert "/api/v1/simulator/session/ensure" in full["paths"]
    assert "SimulatorActionError" in full["components"]["schemas"]
    assert set(hub["paths"]) == {path for path in full["paths"] if not path.startswith(prefix)}
    assert not any(name.startswith("Simulator") for name in hub["components"]["schemas"])
    assert "403" in hub["paths"]["/api/v1/admin/participants"]["get"]["responses"]
    assert "401" in hub["paths"]["/api/v1/payments"]["post"]["responses"]
