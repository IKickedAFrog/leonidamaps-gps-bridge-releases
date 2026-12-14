# GPS compatibility for website features

The desktop app pairs a tab on the hosted Leonida Maps site with its loopback listener after the player clicks **Connect**. The existing v3 session and stream proof checks apply to every client. **Disconnect** ends sharing and revokes the session. A site update that needs new read-only telemetry can extend this stream.

An authenticated feed emits one newline-delimited JSON object per update. The frame version is `1`. A frame can include a `capabilities` object with its own version.

```json
{"v":1,"status":"tracking","xyz":[12,24,0],"waypoint":null,"missionWaypoint":null,"capabilities":{"v":1,"position":true,"manualWaypoint":true,"missionWaypoint":true,"fuelWarnings":false}}
```

This shortened example shows a connected player with both destination sensors available and both waypoints clear. The bridge recognizes these capability names.

| Capability | Value supplied by the feed |
| --- | --- |
| `position` | `xyz` in game metres |
| `manualWaypoint` | `waypoint` in map coordinates |
| `missionWaypoint` | `missionWaypoint` in map coordinates |
| `vehicleSpeed` | `vehicleSpeedMps` in metres per second |
| `fuelWarnings` | `fuelSensor` and `fuelWarning` after separate per-tab opt-in |

- `true` means the source can supply a feature. Its current value can still be null, for example when the player is on foot or has cleared a destination.
- `false` means the feature is unavailable in this setup. The site can explain this on the relevant setting and keep the player’s saved preference.
- An omitted key, missing object or unknown capability version means availability is unknown. Older bridges can still supply useful readings. A consumer should tolerate additional fields and continue using the sensors it understands.
- Signal status is separate. Use `tracking`, `paused`, `waiting`, `stale` and `no_source` to decide whether a reading is current. Re-evaluate capabilities when the source changes and discard them on disconnect.

Keep future sensor fields optional, validate their type and bounds, and add fixtures for a previous bridge and for a source with the sensor clear. The desktop accepts local snapshot files up to 1024 bytes. Compute routing, ETA, saved trips and map drawings on the website with the existing fields where possible. Game control or sharing to a second device would need a separate permission and protocol design.

## What pairing establishes

The one-use pairing link authorizes a browser tab on the player’s computer. A capability or version reported by a local process is suitable for choosing UI features. The VPS cannot use those fields, a self-reported binary hash, or a copy of a signed download receipt as evidence of which code is executing. The official bridge also accepts external position sources. Treat coordinates as player input, including when the player has installed an official release.

Custom implementations can pair and use live directions with the same v3 protocol. The hosted map authenticates the paired tab and the local stream. The routing service applies the same input validation, request rates and worker budgets to every client. Optional source capabilities describe available sensors.

After a successful pairing the local session response can include three optional fields. `build` is a short display label, including a community build’s own numbering. `mapCompatibility` is the equivalent Leonida Maps release for version comparisons, for example `0.1.0-rc.4`. `resumeGraceSeconds` gives the supported idle reconnect window. An explicit feature value takes precedence over a version estimate. The browser displays advice locally after verifying the stream and clears it on disconnect. Omitting all three fields is supported.

## Release compatibility tests

Our native Windows and Linux release jobs run 512 randomly seeded synthetic GPS sequences per package. They report matches, mismatches and unavailable trials in the workflow summary. These checks run offline during release QA.

Active streams can run indefinitely. An established tab can resume up to 24 hours after disconnection while the desktop is still sharing. An explicit disconnect revokes the pairing immediately.
