# Auditing local server calls

Run these commands from the repository root. The first prints current counts per game system, and
the second adds local observations and exports each exact path, transport, native method,
startup sample availability and registration status. Omit `--state-db` to audit a clean checkout.

```powershell
.\.venv\Scripts\python.exe -m scripts.audit_routes
.\.venv\Scripts\python.exe -m scripts.audit_routes --state-db local/state/server.sqlite3 --json > route-audit.json
```

The audit imports the same game and HTTPS route collections used by the local server.
A registration means the request can enter dispatch. Sign-in, enabled game modes,
profile type, request fields and handler implementation still determine whether it succeeds.
The optional SQLite connection opens an existing database read-only. The report reads only
the route counters. `api` counts handler returns, `rejected_api` counts packet rejections
for registered calls, and `unsupported_api` counts attempts rejected before dispatch.
These counters accumulate across backend revisions and contain no timestamps or bodies.
The four platform HTTPS routes appear separately.

## What the Android 3.57.0 client contains

The [November 17 scan](client-api-inventory.json) recorded 710 direct game route names.
An independent cross-check of all 763 ARM64 `Oak.ApiConnection` method bodies, including
overloads, reproduced the original direct method-to-route associations and found
[23 additional routes](client-api-additions.json). Each additional method references
its route string and calls `Oak.Connection.SendRequest`. This gives **733 distinct
native game routes**. The inputs were the matching preserved metadata and ARM64 library.
The supplementary inventory records both SHA-256 digests. The [26 sampled startup
responses](api-contracts.json) provide stronger response evidence for that subset.

The eight unresolved methods in the original scan were also checked. Kama-ZONE rankings
references its route directly. Reconnect calls the ordinary sign-in method. Individual
achievement, Compass and Beginner claims forward to their list methods. Tetis artifact
and spell selection share a combined request. The remaining mission-list helper receives
the path from its callers, including daily, event, challenge, Compass, Beginner and
return-event claims. These wrappers do not introduce additional path names.

The decoded `GameScript` directory contained 7,151 Lua files. Searches for direct calls
on `ApiConnection` and its standard `api_connection` alias found six send method names.
Four resolve to recorded native routes (the three stage/quest updates and
`/escape/save-troll`). The two World Exploration calls, `SendEndWorldExplore` and
`SendRefillWorldExplorePlayCountWithTicket`, had no corresponding symbol in this
build's native metadata. Lua string searches did not identify additional literal routes.

Metadata also contains paths for server pushes, realtime playrooms, the filesystem, CDN
and platform providers. Those strings alone cannot establish inbound game API calls.
External services, runtime-generated names and code paths replaced by a hotfix may fall
outside the inventory. No APK playthrough or backend behavior follows from a static count.

## Classic Co-op and the Escape calls

The 14 `/escape` routes belong to the old Co-op protocol. The local Fire Defense
card already uses `request-create`, `start-stage` and `end-stage/v2`. Two more
calls support the native pre-room flow. `enter` sends the Escape fields of
`UserArena`, defaulting to the normal party leader. `select-characters` saves
one owned inventory hero when the optional `RoomId` is null. A retry preserves
later selections. The current Fire Defense card continues to launch with the
normal party leader.

The remaining nine include room join, matchmaking, cancellation, ready, privacy,
kick and chat. The native multiplayer client also expects room updates and
peer events for those actions. `save-troll` reports a moderation event from
both Co-op and Death Match. `claim-extreme-open-reward` belongs to the Extreme
unlock reward. The local Easy practice does not establish that entitlement.
