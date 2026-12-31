# Ecovacs Mower for Home Assistant

A Home Assistant custom integration for Ecovacs GOAT robot mowers, built to
work around defects in the upstream `ecovacs` integration that leave GOAT
mowers effectively unusable.

If you own a GOAT mower and its state in Home Assistant is stuck, and
start/pause do nothing, this is likely why:
[home-assistant/core#168621](https://github.com/home-assistant/core/issues/168621).

## What's broken, and what this fixes

Home Assistant's built-in `ecovacs` integration talks to Deebot vacuums and
GOAT mowers through the same library, `deebot-client`. For GOAT mowers,
five independent bugs in that path add up to a mower that can't be
controlled and barely reports its own state:

| Defect | Effect |
|---|---|
| Control commands are sent to the MQTT topic `iot/p2p/clean_V2` | GOAT firmware listens on `iot/p2p/clean` and ignores `clean_V2` entirely. `start_mowing` and `pause` do nothing. |
| State refresh uses the command `getCleanInfo_V2` | GOAT mowers never answer it. Polled state refreshes silently fail. |
| Plain `getCleanInfo` is answered — with `idle`, always | Every state refresh replaces the real state with `idle`, which the library reads as "standing still". A mower that is out cutting reports `mowing` for a minute or two after it starts and `paused` for the hours that follow. |
| The unsolicited messages `onChargeInfo` and `onScheduleTaskInfo` have no handler | They're dropped as unknown messages. In practice this means the mower's state in Home Assistant only updates once a day, when it happens to reconnect and get polled. |
| Every login goes through the password endpoint, which answers `1013` for some accounts even after the device was verified | The config entry loops on "Device verification required": the emailed code is accepted, the reload logs in with the password, is refused, and another code is requested. The integration never finishes setting up. |

Net effect on the upstream integration: state lags by close to a day, and
the controls that are supposed to fix that don't work either.

This integration patches all five at the protocol layer (correct command, a
refresh call that is both answered and believed, handlers for both missing
messages, and a session renewal that does not touch the password endpoint) and
exposes a `lawn_mower` entity that reflects real state within seconds and
responds to start / pause / dock.

## Why a separate integration, instead of a fix upstream

The underlying library, `deebot-client`, has around twenty open pull
requests touching GOAT/mower support, the oldest opened in April. None have
merged, and no release since 18.5.1 (30 July) contains any mower work. In
the same period, vacuum and authentication changes to the same library have
merged within days. Two Home Assistant core pull requests adding mower
features were auto-closed as stale by the triage bot while waiting on those
library PRs to land.

In August the maintainer explained what blocks the `CleanMower` fix: the
library keys its command lookup on the command name alone, so two devices
cannot answer differently to the same name until that lookup is made
per-device. A refactor doing exactly that has been open since 21 August,
without a review.

This is not a criticism of the maintainers — they're volunteers, and review
bandwidth is finite. It's the reason a fork is the pragmatic way to get a
working mower today rather than waiting on a queue with no visible movement.

Relevant links, so you can check the state of things yourself. The status
in brackets is as of 10 September 2026:

- [DeebotUniverse/client.py#1624](https://github.com/DeebotUniverse/client.py/pull/1624) — fixes the `clean_V2` command (open; the maintainer's reply names the per-device command lookup as the prerequisite)
- [DeebotUniverse/client.py#1772](https://github.com/DeebotUniverse/client.py/pull/1772) — that per-device command lookup (open, unreviewed)
- [DeebotUniverse/client.py#1647](https://github.com/DeebotUniverse/client.py/pull/1647) — adds the two missing message handlers (closed by this integration's author on 29 August, after months as community-approved with no maintainer response; the handlers live here instead)
- [DeebotUniverse/client.py#1650](https://github.com/DeebotUniverse/client.py/issues/1650) — `getCleanInfo_V2` not answered by GOAT hardware (open)
- [DeebotUniverse/client.py#1587](https://github.com/DeebotUniverse/client.py/pull/1587) — RTK support (open, the author's July ping unanswered)
- [home-assistant/core#168621](https://github.com/home-assistant/core/issues/168621) — the user-facing symptom report this integration exists to fix (open)
- [home-assistant/core#169723](https://github.com/home-assistant/core/issues/169723) — mowers exposed with vacuum terminology (open)
- [DeebotUniverse/client.py#1743](https://github.com/DeebotUniverse/client.py/pull/1743) — password-free session renewal, the fix for the verification loop (merged 15 October 2026, released in `deebot-client` 18.7.0; this integration keeps its backport while the manifest accepts 18.6.0). One thing its thread turned up: the renewed session is only accepted from the same `device_id` that was verified, so the id has to survive restarts. This integration keeps it in the config entry, so it survives restarts.
- [home-assistant/core#186796](https://github.com/home-assistant/core/pull/186796) — the core side of that fix (merged 16 October 2026, shipped in Home Assistant 2026.10.2; it replaced the earlier home-assistant/core#178558)

This integration does not depend on any of those merging. If they do,
the corresponding patch in this repo becomes dead code once the manifest's
minimum `deebot-client` includes the fix, and gets deleted then.

### Protocol work upstream that this integration does not have yet

Since August one contributor has opened a series of pull requests against
`deebot-client` built on traffic captured from a GOAT O1200 LiDAR Pro, the
class this integration was developed on. Those have not merged either, so
none of it can arrive as a library update, but the captured request and
response shapes are a ready map of what could be built here next without
sniffing the traffic again. Much of it already exists in this integration —
the mowing-progress sensor, the rain-delay switch and number, the volume
number and the map decoding all cover the same ground — and what remains is:

- [DeebotUniverse/client.py#1774](https://github.com/DeebotUniverse/client.py/pull/1774) — the names of the saved mowing areas, from `getAreaSet` with `type: "ar"`, on every model. Here they are read only on the A1600 and A3000 LiDAR Pro, for their per-area parameter entities (see below), and the `mow_area` service takes area ids only.
- [DeebotUniverse/client.py#1778](https://github.com/DeebotUniverse/client.py/pull/1778) — the remaining global settings as settable values: animal protection with its schedule, AI recognition, smart mowing with avoidance, narrow-passage adaptation and the lifted-alarm volume. Here animal protection can be switched on and off, and its window is shown but not editable; the rest exist only as the read-only protection flags.


If one of these matters to you, open an issue and say so — that is how the
order of work here gets decided.

## Requirements

- **Home Assistant 2026.7 or later.** This is a hard floor, not a
  suggestion. `deebot-client` 18.6.0, the lowest version this integration
  accepts, requires `cryptography>=48.0.1` for its device-verification flow.
  Home Assistant 2026.4.4 pins `cryptography==46.0.7`. Those two
  requirements cannot coexist, so the integration cannot load at all on
  HA 2026.4.4 or older — it will fail to install, not fail at runtime. If
  you're on an older release, upgrade Home Assistant first.
- HACS, if installing that way (see below). Not required for manual install.

## Hardware support

Device classes the integration patches. "Confirmed" means someone has run
the mower on it and reported that controls, state and position work — not
merely that the class string was seen:

| Model | Device class | Confirmed by |
| --- | --- | --- |
| **Ecovacs GOAT O1200 LiDAR Pro** | `2i0fns` | the author's own hardware; per-area parameters ([#23](https://github.com/nord-/ha-ecovacs-mower/issues/23)) |
| **Ecovacs GOAT O800 RTK** | `9bts2s` | a user, firmware 1.13.8 ([#8](https://github.com/nord-/ha-ecovacs-mower/issues/8)) — zone mowing confirmed on that firmware |
| **Ecovacs GOAT O800 RTK** | `2px96q` | a user, controls and state confirmed — start/pause in [#24](https://github.com/nord-/ha-ecovacs-mower/issues/24), state on firmware 1.17.11 in [#56](https://github.com/nord-/ha-ecovacs-mower/issues/56); zone mowing confirmed on firmware 1.17.21 ([#98](https://github.com/nord-/ha-ecovacs-mower/issues/98)). Firmware 1.17 speaks a second map dialect, decoded from two users' logs but not yet confirmed on hardware ([#41](https://github.com/nord-/ha-ecovacs-mower/issues/41)) |
| **Ecovacs GOAT G1-800** | `77atlz` | a user, firmware 1.36.208 — the protection-flag sensors in [#30](https://github.com/nord-/ha-ecovacs-mower/issues/30), start/pause/resume/dock from the `lawn_mower` entity in [#74](https://github.com/nord-/ha-ecovacs-mower/issues/74). That firmware branch answers the `V2` command family instead of the one every other confirmed mower uses, and the integration detects and switches to it automatically, so no manual configuration is needed ([#42](https://github.com/nord-/ha-ecovacs-mower/issues/42)); zone mowing is confirmed ([#114](https://github.com/nord-/ha-ecovacs-mower/pull/114)); border mowing is built for this class from the request captured in [#12](https://github.com/nord-/ha-ecovacs-mower/issues/12) and awaits confirmation on hardware |
| **Ecovacs GOAT A1600 LiDAR Pro** | `e4gqia` | a user, firmware 1.11.31 ([#29](https://github.com/nord-/ha-ecovacs-mower/pull/29)) — zone mowing confirmed ([#78](https://github.com/nord-/ha-ecovacs-mower/pull/78)) |
| **Ecovacs GOAT A1600 RTK** | `xmp9ds` | two users, firmware 1.17.11 — controls confirmed (start, dock, and start again from the dock) in [#104](https://github.com/nord-/ha-ecovacs-mower/issues/104); first reported on firmware 1.17.9 in [#43](https://github.com/nord-/ha-ecovacs-mower/issues/43); per-area parameters ([#23](https://github.com/nord-/ha-ecovacs-mower/issues/23), [#158](https://github.com/nord-/ha-ecovacs-mower/issues/158)); Auto mode settings ([#163](https://github.com/nord-/ha-ecovacs-mower/issues/163)) |
| **Ecovacs GOAT A3000 LiDAR** | `o4kvvk` | reported working unpatched, patch not yet confirmed — firmware 1.13.31 ([#106](https://github.com/nord-/ha-ecovacs-mower/issues/106)) |
| **Ecovacs GOAT O600 RTK** | `6n9pcz` | reported, patch not yet confirmed ([#103](https://github.com/nord-/ha-ecovacs-mower/issues/103)) |
| **Ecovacs GOAT O1000 LiDAR Pro** | `0jbd6s` | reported, patch not yet confirmed — firmware 2.13.10 ([#102](https://github.com/nord-/ha-ecovacs-mower/issues/102)). Ecovacs identifies it internally as an O1200 LiDAR Plus, and it gets the O1200's capabilities |
| **Ecovacs GOAT A3000 LiDAR Pro** | `51rcxt` | a user, firmware 1.13.10 — controls, zone mowing and border mowing confirmed ([#135](https://github.com/nord-/ha-ecovacs-mower/issues/135)); per-area parameters match the A1600 LiDAR Pro's ([#131](https://github.com/nord-/ha-ecovacs-mower/issues/131)) |
| **Ecovacs GOAT O1200 RTK** | `qhq6i0` | a user, firmware 1.17.11 — zone mowing confirmed ([#140](https://github.com/nord-/ha-ecovacs-mower/issues/140)). Not the O1200 LiDAR Pro above: the RTK and LiDAR Pro variants are different machines |
| **Ecovacs GOAT O500 Panorama** | `300lc5` | a user — start, pause, resume and dock confirmed ([#152](https://github.com/nord-/ha-ecovacs-mower/issues/152)) |
| **Ecovacs GOAT A3000 LiDAR** | `cr0e4u` | a user — start, pause and state confirmed ([#168](https://github.com/nord-/ha-ecovacs-mower/issues/168)). A second class reported as the A3000 LiDAR, besides `o4kvvk`; not the A3000 LiDAR Pro (`51rcxt`) |

The A1600 ships as two machines, and they report different device classes:
the LiDAR Pro is `e4gqia`, the RTK is `xmp9ds`. Both rows above are real, and
neither is a second class string for the other.

The rest of the GOAT line shares the same three upstream defects described
above, and would very likely work with the same fix. Those models are not in
the list, because nobody has reported one.

If you install this on an unsupported model, the integration will still
load, but it will not patch that device's commands — meaning you'd be back
to the original symptoms (dead controls, stale state). It logs a warning
naming the device class it saw and didn't recognize, for example:

```
Mower class <class> is not supported by this integration and is used
unpatched: controls will likely not work and state will lag. Report the
model at <issue tracker> so it can be added
```

That device class string is exactly what to paste into a
[new issue](https://github.com/nord-/ha-ecovacs-mower/issues), along with
the model name. A new model is added once someone has run the patch on it,
and you can do that on your own mower before anything is merged — one of
the more useful ways to contribute, and it takes a single line:

1. Open `config/custom_components/ecovacs_mower/deebot_patch/hardware.py`
   and add your class inside `SUPPORTED_CLASSES`, using the string from the
   warning:

   ```python
       "<class>": MowerProfile("<class>"),
   ```

2. Restart Home Assistant. The warning should be gone from the log.
3. From the lawn mower entity, test start, pause, resume and return to dock,
   and check that the state follows the mower (mowing → paused → returning
   → docked) and that its position moves on the map while it mows.
4. Report the result in the issue, together with the mower's firmware
   version, which the Ecovacs app shows.

Once it is confirmed, the class is added to the integration and ships in
the next release, so its row enters the table above already confirmed. The
`o4kvvk`, `6n9pcz` and `0jbd6s` rows were added before this way of working,
which is why they still wait for that confirmation. Until a release includes
your class, updating the integration overwrites your local edit, so add the
line again after each update; once it is included, leave it out.

The line has no capability flags on purpose. Features only some models have,
such as zone mowing or border mowing, are enabled per device class, and only
once someone has confirmed them on that class, so you may be asked to test
one of them as well.

## Installation

Remove Home Assistant's built-in `ecovacs` integration for this mower
first. Having both installed at once means two integrations racing to
control the same device.

### Via HACS (custom repository)

This integration is not in the HACS default store. Add it as a custom
repository:

1. HACS → the three-dot menu → **Custom repositories**
2. Repository: `nord-/ha-ecovacs-mower`, category: **Integration**
3. Install "Ecovacs Mower" from HACS
4. Restart Home Assistant
5. Settings → Devices & services → **Add integration** → search for
   "Ecovacs Mower"

### Manual

1. Copy `custom_components/ecovacs_mower` from this repository into your
   Home Assistant `config/custom_components/` directory
2. Restart Home Assistant
3. Settings → Devices & services → **Add integration** → search for
   "Ecovacs Mower"

### First-time setup: expect a verification code

Since July 2026, Ecovacs requires device verification for new client IDs
logging into an account. This integration registers as a new client,
separate from the built-in `ecovacs` integration, so the very first setup
will trigger it even if your account was already verified before.

During setup you may see error code `1013` ("Please update to the latest
version to continue") — this is that verification requirement, not a bug.
The config flow will prompt for a code emailed to your Ecovacs account.
Enter it and setup continues.

**You should only ever need one code.** For some accounts Ecovacs keeps
answering `1013` to the password login even after the device has been verified,
which in the built-in integration produces an endless loop: the code is
accepted, the entry reloads, the password login is refused again and another
code is requested ([home-assistant/core#177870][loop]). This integration stores
the account token the verification returns and renews its session with that
instead of the password, so a reload does not need a new code. If you are
already stuck in that loop on an older version of this integration, updating is
enough: Home Assistant will ask you to reauthenticate once, that one code gets
stored, and the entry stops asking. There is no need to delete and re-add it.

[loop]: https://github.com/home-assistant/core/issues/177870

### If it stops loading after a restart: another integration's `deebot-client`

The symptom is a mower that stays `unavailable` after some restarts and not
others. Reloading the integration does not help, but a full restart
sometimes does. The log names this integration, with an import error like:

```
ImportError: cannot import name 'DeviceVerificationRequiredError' from 'deebot_client.exceptions'
```

Suspect another custom integration that also uses `deebot-client` and pins
an older version. The usual culprit is a replacement for Home Assistant's
built-in `ecovacs` integration: several community copies, made to get
around Ecovacs' device-verification change in July 2026, install under the
`ecovacs` domain and pin `deebot-client==18.4.0`. Only one version of the
library can be installed at a time, and 18.4.0 predates the
device-verification error this integration handles. Which of the two pins
wins can depend on which integration Home Assistant sets up first, which
is why the failure can come and go between restarts (issue #107).

To check, look in `config/custom_components/` for a folder other than this
one whose `manifest.json` lists `deebot-client`. Remove it, then restart
Home Assistant. Changing its pinned version is not enough: some of these
copies bundle their own `deebot_client` in a `vendor/` folder, and that copy
is used whatever the pin says. If you had installed it to replace the
built-in `ecovacs` integration for a vacuum, removing it puts the built-in
one back. If your account is one the built-in integration keeps asking to
verify (see [First-time setup](#first-time-setup-expect-a-verification-code)
above), that loop returns for the vacuum.

## What you get

Forty-six fixed entities on the mower's device page, across eight platforms —
forty-seven on the O1200 LiDAR Pro, which also gets the "Trim edges" button,
forty-eight on the A3000 LiDAR Pro, which gets that button and "Mow border", and
fifty on the G1-800, which gets "Mow border", a core-temperature sensor and the
two beacon-update entities — plus one writable entity per setting of each saved
mowing area on the A1600 LiDAR Pro (`e4gqia`), A3000 LiDAR Pro (`51rcxt`),
O1200 LiDAR Pro (`2i0fns`) and A1600 RTK (`xmp9ds`), and one per UWB beacon on
the models that use them:

| Platform | Count | What |
|---|---|---|
| `lawn_mower` | 1 | Real state (`mowing`, `paused`, `returning`, `docked`, `error`) that updates within seconds, plus working `start_mowing`, `pause`, and `dock` |
| `sensor` | 16, 18 on the G1-800, + one per beacon | Activity (the mower's state with the reason folded in — `returning_rain`, `docked_rain_delay`; see below), battery, error code (disabled by default — see below), mowing progress (see below), job target area, job target duration, three lifetime totals (area, time, session count), four consumable-lifespan percentages (blade, lens brush, trimmer brush, weed rope), IP address, Wi-Fi signal strength, Wi-Fi network name, on the G1-800 the mower's core temperature (see below), and on a beacon-guided mower one battery percentage per UWB beacon and the raw state of the beacons' firmware update (see below) |
| `binary_sensor` | 6, 7 on the G1-800 | Fault — a latched problem that stays on until the mower recovers or you clear it (see below) — plus rain sensor, rain delay, emergency stop, locked, animal protection active: the mower's raw protection flags, from the `onProtectState` message the library drops (see below), and on a beacon-guided mower whether the beacons have a firmware update available (see below) |
| `switch` | 8, 9 on the G1-800 | Advanced mode, TrueDetect obstacle avoidance, child lock, lift warning, boundary crossing warning, safety protection, rain detection, animal protection (see below) and, on the G1-800, edge cutting (see below) |
| `select` | 1 on the A1600 RTK and the O800 RTK `2px96q`, none elsewhere | Edge mode (see below) |
| `number` | 3 + one per setting per saved area (four on the A1600, A3000 and O1200 LiDAR Pro, three on the A1600 RTK); on the A1600 RTK 2 + four Auto settings + three per saved area | Notification volume, cutting direction, rain delay duration, plus cutting height, mowing speed, obstacle height and, where the model has it per area, cutting direction for each saved area; on the A1600 RTK also the four Auto mode settings for the whole mower, whose cutting direction replaces the device-wide one (see below) |
| `button` | 8, 9 on the G1-800 and O1200 LiDAR Pro, 10 on the A3000 LiDAR Pro | Reset each of the four consumable lifespans, "Locate mower" (plays a sound on the device), "Clear fault" (releases the latched fault; see below), "End mowing task" (ends the current job for good; see below), "Log area parameters" (diagnostic, disabled by default; shows the raw per-area values to help support another model, see below), "Mow border" on the G1-800 and A3000 LiDAR Pro (starts a border job; see below) and "Trim edges" on the O1200 LiDAR Pro and A3000 LiDAR Pro (starts the trimming job; see below) |
| `event` | 2 | Last mowing job (finished / finished with warnings / manually stopped — see below) and Job started (what started or resumed the job — see below) |
| `image` | 1 | The mower's map — lawn boundary, mowed coverage or, on the O800 RTK `9bts2s`, what is still to cut (see below), no-go zones, detected obstacles, the dock and the mower's position. A map that holds several lawns reports one outline per lawn and all of them are drawn, along with the passages between them, the stretches of edge the mower is told to mow flush against, and, on the O800 RTK `9bts2s`, each area's name where the mower itself puts it. Add it to a dashboard with a `picture-entity` card. Decoded from the GOAT's own map messages (`onMI`/`onArI`/`onMapTrack`/`onSpecialContour`, `onMapTrace` on firmware 1.17, and `onMapInfo_V2` on 1.36 — that last one only ever arrives in answer to a `getMapInfo_V2` the integration now sends, as `onMI` does on a non-V2 mower in answer to `getMI`); see `map.py` and `deebot_patch/map_messages.py` for the decoding. Geometry survives restarts; the position track is live-only. The mower's position, its heading, the dock and the path it has driven are also attributes of the entity (`position_x`, `position_y`, `heading`, `dock_x`, `dock_y`, `track`) — millimetres in the map's own frame, with the dock as the origin, `heading` in degrees as the mower reports it (counter-clockwise from the frame's +x axis, measured on the G1-800 at firmware 1.36.208 only), and `track` a list of `[x, y]` points thinned to at most about 250 — so a card can draw the mower on something other than the SVG. `position_x`, `position_y` and `heading` are `null` until the mower has reported a position since Home Assistant started |

Not included yet: **RTK diagnostics** (position and satellite data). RTK is
planned for the next release.

### What is still to cut, on the O800 RTK `9bts2s`

On that mower — the O800 RTK on firmware 1.13, device class `9bts2s` — the
bright lanes are the stretches of the current job the mower has not reached
yet; they thin out and disappear as it works, and where there are none the map
is making no claim. That is what `onMapTrack` reports there — the remainder of
the plan, not the ground already covered: a row's remaining length was seen
falling 10.25 m to zero over 70 seconds at mowing speed, after which the row
vanished. Its plan is dropped when the mower announces the end of a job,
because nothing else would say so — the whole plan only arrives when asked, and
the five-minute tick that asks stops at the dock, so what was left at the last
tick would otherwise stay drawn as uncut, restarts included.

That model also stops drawing the path the mower drove, because a GOAT pushes
its position for the first minute of a job and then stops, so the record is a
handful of samples minutes apart and any line through them is mostly invented;
the lanes still to cut are what show where it has yet to go, and the samples
stay available as the entity's `track` attribute for a card that wants them.

Every other model keeps reading those lanes as coverage and keeps its drawn
path, because that reading has only been checked against a job watched end to
end on the one mower — the second O800 RTK `2px96q` included, which on firmware
1.17 reports its mowed area through `onMapTrace` instead and draws that. The
lawn is a darker green and its outline a lighter one than before on every
model, which is what makes either reading legible over it.

### Live progress on the map: the `app_ping` service

The mower sends its map updates (`onMapTrack`, which feeds the lanes still to
cut above, along with the outline and area messages) only while it believes
the Ecovacs app is open. With the app closed nothing arrives, and the map's
plan of what is left to mow stays empty for the whole job. It fills only while
the app is open on a phone, or after the `ecovacs_mower.app_ping` service has
been called.

The service does what the app does when it opens: it sends one `appping`.
The mower answers nothing, but streams its map updates for a while after
each one. How long one ping holds has not been measured; the app repeats it
every two minutes, and doing the same keeps the map live through a whole run.

The integration does not send it on its own. Every ping is a request to
Ecovacs' cloud, and the progress is only worth that while someone is looking
at the map, so it is up to you when to pay for it. To follow every run live,
ping while the mower is mowing:

```yaml
alias: Keep the mower's map live while mowing
triggers:
  - trigger: state
    entity_id: lawn_mower.my_goat
    to: mowing
  - trigger: time_pattern
    minutes: /2
conditions:
  - condition: state
    entity_id: lawn_mower.my_goat
    state: mowing
actions:
  - action: ecovacs_mower.app_ping
    target:
      entity_id: lawn_mower.my_goat
mode: single
```

The service works on every model: the app pings whatever it opens. Only the
O800 RTK `9bts2s` is confirmed so far to need it for the lanes still to cut.

### A live position while the mower is out

While the mower is out, the integration asks for its position every five
minutes, together with the state, the stats and the network info (what the
Wi-Fi signal strength, network name and IP address sensors show, once you have
enabled them). The network info is asked for once more when the mower docks, so
those sensors show the dock's signal again rather than the last one from the
yard. Some runs on the G1-800 never push a position by themselves, and without
that question the map marker stays in the dock for the whole run.

Five minutes is too slow to draw a path. If you want a live marker, ask more
often yourself: the map image answers `homeassistant.update_entity` with one
`getPos`, so nobody pays for it but the installations that want it. For
example, every 15 seconds while the mower is out:

```yaml
automation:
  - alias: Live mower position
    mode: single
    max_exceeded: silent
    triggers:
      - trigger: state
        entity_id: lawn_mower.my_goat
        to: [mowing, returning]
      - trigger: homeassistant
        event: start
    conditions:
      - condition: state
        entity_id: lawn_mower.my_goat
        state: [mowing, returning]
    actions:
      - repeat:
          while:
            - condition: state
              entity_id: lawn_mower.my_goat
              state: [mowing, returning]
          sequence:
            - action: homeassistant.update_entity
              target:
                entity_id: image.my_goat_map
            - delay: 15
```

The answer reaches the map like a pushed position. On mowers that already push
their position, the extra question is simply answered again. If the mower stops
answering, every call logs one warning from this integration, so a long outage
shows up as a warning every 15 seconds in the log.

The Wi-Fi signal strength sensor answers `homeassistant.update_entity` too: each
call asks the mower for its network info again, along with an availability
check. To map the signal across the yard, give it a loop like the one above,
with a longer delay.

### Zone-specific mowing

The `ecovacs_mower.mow_area` service starts a mowing job for one or more
specified zone IDs using the mower's `spotArea` command.

Zone mowing is currently confirmed on the A1600 LiDAR Pro (`e4gqia`), the
A3000 LiDAR Pro (`51rcxt`), the G1-800 (`77atlz`), the O800 RTK (both
`9bts2s` and `2px96q`) and the O1200 RTK (`qhq6i0`), and enabled on the
O1200 LiDAR Pro (`2i0fns`), where the app's own zone start was captured and
matches what the service sends. If you have another mower class, zone
mowing is not yet verified on that hardware; please report the device class
in a new issue if you test it.

The service requires a mower entity as its target and accepts one or more
integer `area_ids` between `0` and `999`:

```yaml
action: ecovacs_mower.mow_area
target:
  entity_id: lawn_mower.my_goat
data:
  area_ids:
    - 1
    - 3
```

Multiple zones can be supplied in a single call. The service is stateless:
it sends the requested zones directly to the targeted mower and does not
attempt to determine whether the specified zones actually exist on the
mower.

On a model that can trim, `trim: true` trims the edges of the same zones once
the mow is finished; see [Trimming](#trimming).

Once a zone job is running, *Pause*, *Start* (which resumes it) and **End
mowing task** work on it like on any other job. The mower insists on being
told which kind of job it is in: a resume that names the wrong kind is
acknowledged and ignored, observed on an O1200 LiDAR
([#94](https://github.com/nord-/ha-ecovacs-mower/issues/94)). The integration
therefore remembers the kind of job the mower last reported and names it on
those three commands, so a zone job started from the app or from this
service can be paused and resumed from Home Assistant alike.

The same service can also be used from Home Assistant's UI, where the mower
entity and one or more zone IDs can be selected.

The zone IDs are mower-specific. A value being within the accepted 0..999
range does not imply that the mower has a zone with that ID.

### Per-area mowing parameters

The A1600 LiDAR Pro (`e4gqia`), A3000 LiDAR Pro (`51rcxt`), O1200 LiDAR Pro
(`2i0fns`) and A1600 RTK (`xmp9ds`) also expose the settings stored for each
saved mowing area. The integration discovers the mower's current area IDs and
names at runtime and creates a writable `number` entity for each setting of
each area, with the values each model's app offers:

| Setting | A1600 and A3000 LiDAR Pro | O1200 LiDAR Pro | A1600 RTK |
|---|---|---|---|
| Cutting height | 3–9 cm | 3–8 cm, in steps of 0.5 cm | 3–9 cm |
| Mowing speed | 0.40–0.70 m/s | 0.35 or 0.50 m/s | 0.40 or 0.70 m/s |
| Obstacle height | 10, 15 or 20 cm | 10, 15 or 20 cm | 10, 15 or 20 cm |
| Cutting direction | 0–180° | 0–180° (see below) | — |

The O1200 LiDAR Pro's app shows no angle but left, straight and right, as seen
from the mower leaving the dock: in Home Assistant these are 0°, 90° and 180°.

The A1600 RTK's areas have no cutting direction of their own: its app sets the
direction for the whole mower, so its areas get three entities, not four.

The entities use the numeric `areaID` for their identity, not the area's name.
The name shown by the mower is user-editable in the Ecovacs app, so changing
it does not create a new Home Assistant entity.

If an area is removed from the mower — deleted or re-mapped away — its
entities become unavailable rather than disappearing or showing a stale
value. They recover automatically if an area with the same ID is reported
again.

The settings are read from the mower with `getAreaParameter` and `getAreaSet`.
The integration combines those responses into one authoritative area snapshot,
so a write can preserve the other settings. Changing one value therefore sends
one `setAreaParameter` request containing every raw value the mower reported
for that area, the changed one included, rather than replacing the others with
defaults.

If the mower has not yet reported a value for every setting the model has in an
area, the integration refuses the write rather than guessing the missing
values. The entity state is also not changed optimistically: Home Assistant
reflects the value reported back by the mower.

Changes made anywhere — the Ecovacs app or Home Assistant — reach the other
within a couple hundred milliseconds, confirmed both directions. The mower
broadcasts its current area parameters to every connected client whenever they
change, not just to whoever made the change, and this integration listens for
that broadcast. There is no polling involved; nothing needs a manual refresh
for this to work. Reloading the integration, or restarting Home Assistant,
still refreshes the saved area name and its parameter values from the mower as
a fallback — and so does manually calling Home Assistant's "Update entity"
action (`homeassistant.update_entity`) on any of the area entities, without
needing a reload.

These parameter mappings are currently confirmed only on the A1600 LiDAR Pro
(`e4gqia`), A3000 LiDAR Pro (`51rcxt`), O1200 LiDAR Pro (`2i0fns`) and A1600
RTK (`xmp9ds`). Other models use the same fields, but that does not establish
that their ranges, units or meanings are the same. The integration therefore
does not expose these controls on other classes until their parameter
representation has been independently verified.

#### Helping to support another model

Mapping a model takes a list of which raw value the mower reports for each
setting in the Ecovacs app. The **Log area parameters** button collects that:

1. Enable the button once. On the mower's device page, under *Diagnostic*,
   open the entities that are not shown, select **Log area parameters** and
   turn on *Enabled* in its settings.
2. Press **Log area parameters**. A notification (the bell in the sidebar)
   opens with a table of every area's raw values, and one more row, *Auto*:
   the settings your model may keep for the whole mower, in the app's Auto
   mode. A `?` there means the mower did not answer for that setting.
3. Within the next 15 minutes, change each setting the app offers per area
   (cutting height, speed, obstacle height, cutting direction — your model may
   have fewer) through the values the app offers, its minimum and maximum
   included, and write down what you set. The notification updates as the mower
   reports each change, and lists every change with its time, for example
   `18:07:06 Area 1 (Front lawn): mowHeightLevel 6 → 7`. A mower that reports
   changes on its own shows them within a second; for any other the integration
   asks every 15 seconds, so wait that long between steps. If your app has
   Auto mode settings for the whole mower, step through those as well; they
   show as `Auto: …` in the list of changes.
4. Copy the notification into a new issue, together with your notes and your
   mower's model. The device class the integration needs is in the
   notification's title, in brackets.

The button only reads; it never changes a setting on the mower. It works on
every mower, the models without area entities included. A model that does not
support area parameters says so in the notification. Pressing the button again
starts over, with a fresh table and an empty list of changes.

#### Mower-wide (Auto mode) settings

Some models keep the same settings for the whole mower too, in the app's
Auto mode, each read and written with its own command. The integration treats
them as one more area, `auto`, with the same kind of entities, named *Auto -
Cutting height* and so on, validated per model in the same way. Each setting
is read when Home Assistant starts and again whenever the mower reconnects,
and a change made in the app shows up as soon as the mower accepts it.

| Setting | A1600 RTK |
|---|---|
| Cutting height | 3–9 cm |
| Mowing speed | 0.40 m/s (Delicate), 0.70 m/s (Quick) |
| Obstacle height | 10, 15, 20 cm |
| Cutting direction | 0–180°: the app's left is 0°, straight 90°, right 180° |

The Auto cutting direction is the same setting as the device-wide *Cutting
direction* number, which shows the raw angle the mower stores. Where a
model's Auto direction is validated, *Auto - Cutting direction* takes its
place, in the app's degrees, and the device-wide number is no longer created:
on the A1600 RTK so far. On an install set up before that, the old *Cutting
direction* entity is removed from Home Assistant at the next start; an
automation or dashboard card that used it needs *Auto - Cutting direction*
instead, which takes the app's degrees rather than the raw angle. Other
models get no Auto entities until their values have been checked on that
model.

### Edge cutting and edge mode

How an ordinary job treats the edge of the lawn is one setting on the mower,
with two parts: whether it is on, and a mode. Which part an app shows depends
on the model, and Home Assistant follows the app:

| Model | In the app | In Home Assistant |
|---|---|---|
| GOAT G1-800 (`77atlz`) | an on/off toggle | the **Edge cutting** switch |
| GOAT A1600 RTK (`xmp9ds`), GOAT O800 RTK (`2px96q`) | three modes, no off | the **Edge mode** select: *Along the boundary*, *Edge mowing*, *Cross-boundary* |
| every other model | — | nothing |

Both entities are disabled by default.

The mower wants both parts in every write, so the entity sends the one you
change together with the other as the mower last reported it. Until the mower
has reported the setting, a change is refused with an error instead of
guessing the other part.

On the G1-800 a change made in the app reaches Home Assistant at once. On the
two RTK models that has not been checked: there the select is read when Home
Assistant starts, when the mower reconnects and after every change made from
Home Assistant, so a mode chosen in the app may show up late. The select
itself has not been run on either model yet; it writes what their apps write.

**Changed in this version:** *Edge cutting* used to exist on every model, and
on most of them the mower refused it (`mode is null`) and the switch flipped
back. It is now gone everywhere except the G1-800, where it keeps its entity
ID and history. Other models get the setting once someone has checked it
against their app
([#166](https://github.com/nord-/ha-ecovacs-mower/issues/166)).

### Border mowing

The *Edge cutting* switch and the *Edge mode* select are a setting: it decides
how an ordinary job treats the perimeter. Border mowing is a separate task the mower runs on
its own, and the **Mow border** button starts one — the same job the Ecovacs
app starts from its border-mowing action. While it runs the mower reports
`mowing`, the progress sensor tracks the strip along the boundary rather than
the lawn, and the map keeps updating.

The button exists only on classes where a border job has been confirmed: the
GOAT G1-800 (`77atlz`), where the request the app sends was captured, and the
A3000 LiDAR Pro (`51rcxt`), where a border job started from the button ran to
completion. The A3000's app offers no border job of its own; its *Trimming*
job, which runs the string trimmer, is a different task with a button of its
own (see "Trimming" below). If you
have another mower and would like the button, open an issue with a debug log
of the app starting a border job; the request shape and the device class are
what it needs.

The command names the mower's current map, which the integration learns from
the map messages the mower sends. Right after a restart that can take a few
seconds; pressing the button before then answers "The mower has not reported
its map yet; try again in a moment" and asks the mower for its map, so the
next press works.

### Trimming

The **Trim edges** button starts the app's *Trimming* job, which runs the
string trimmer along the perimeter. It is a different task from border mowing:
the mower reports it as `borderrotate`, and the job events carry that as
their `job_type`. The button offers no choice of area: it sends the request the
app sent on the two models below, which names area 1.

The `ecovacs_mower.trim_area` service starts the same job on one or more saved
areas, by the same `area_ids` that `mow_area` takes:

```yaml
action: ecovacs_mower.trim_area
target:
  entity_id: lawn_mower.my_goat
data:
  area_ids:
    - 1
    - 2
```

It works on the classes that have the button and answers with an error on any
other. Like `mow_area`, it does not check that the areas exist on the mower.

To mow an area and then trim it, add `trim: true` to `mow_area`:

```yaml
action: ecovacs_mower.mow_area
target:
  entity_id: lawn_mower.my_goat
data:
  area_ids:
    - 2
  trim: true
```

When the mower announces that the mow is complete and heads home, the
integration ends that trip and starts the trim. The trim is dropped, with a
warning in the log, if the mow is ended early, another job starts or the mower
is sent to its dock. It is also lost if Home Assistant restarts during the mow.

Choosing an area has only been tried on a GOAT A2000 LiDAR Pro (`0m52mf`, not
supported here yet) with two saved areas. On the O1200 and A3000 LiDAR Pro only
area 1 has ever been sent, so please report what another id does there.

**A finished trim is not proof of a trim.** If the way to the area is difficult,
the mower may give up on it and still report the job as finished, with its full
area. On that A2000 (firmware 1.15.16) area 2 lies at the end of an uneven path
that turns the mower aside as it drives. Four of five trims that had to take the
path from the dock ended there. This is the mower's own behaviour: a trim
started from the Ecovacs app ended the same way. A mow gets through on the same
path, and trimming area 2 straight after mowing it worked both times it was
tried.

The button exists on the O1200 LiDAR Pro (`2i0fns`) and the A3000 LiDAR Pro
(`51rcxt`), the two classes where the request the app sends was captured
([#138](https://github.com/nord-/ha-ecovacs-mower/issues/138)). It has not yet
been started from Home Assistant on either, so a first run is worth a look: the
job should start, `lawn_mower` should report `mowing`, and *Job started* should
fire with `job_type: borderrotate`. If it does not, a debug log of the press
and the mower's answer is what is needed. Pause, resume and *End mowing task*
should work for a trim without anything extra, since they send the same request
the app does, but they have not been tried from Home Assistant on a trim either.

### Ending a task

Sending the mower back to its dock does not end the job. The mower keeps it
as resumable — the app shows the unfinished progress with *End* and
*Continue* — and a later *Start* resumes it instead of beginning a fresh
cycle. The **End mowing task** button is the app's *End*: it ends the
current job for good, so the next start is a new one. Useful in automations
that interrupt a job during the day and want tomorrow's run to start from
scratch.

Ending a job does not bring the mower home. It stops where it is and stays
there, exactly as the app's *End* does — observed on an O1200 LiDAR
(`2i0fns`), where the mower went `idle` on the lawn and no return-to-dock
followed. The `lawn_mower` entity shows `paused` for a mower standing idle
off the dock, which is correct but easy to misread as "resumable". An
automation that wants the mower parked as well needs both actions, in
either order: **End mowing task** and then *Return to base*, or *Return to
base* first — the job stays resumable on the way home — and **End mowing
task** once it is docked.

The payload is confirmed on the G1-800 (`77atlz`), where the app's own
request was captured ([#51](https://github.com/nord-/ha-ecovacs-mower/issues/51)).
On the O-series and A-series mowers it sends the same shape those mowers
already accept for *Pause*; if it does nothing on yours, a debug log of the
app's *End* on that mower is what settles it.

### When a run stops because of rain

A scheduled run cut short by rain is the case where the mower's own state is
not enough. The `lawn_mower` entity can only report what Home Assistant's
`LawnMowerActivity` allows — `mowing`, `paused`, `returning`, `docked`,
`error` — so it goes `mowing → paused → returning → docked` in about a
minute and then looks exactly like a run that finished normally.

The device does say why, in a `trigger` field on the state messages:

```
onScheduleTaskInfo   trigger:"rain"  motionState:"pause"
onChargeInfo         trigger:"rain"  state:"goCharging"
onChargeInfo         trigger:"workComplete"  state:"idle"     <- 56 s later
```

`sensor.<device>_activity` is built on that field. It reports the same state as
the `lawn_mower` entity with the reason folded in: `paused_rain`,
`returning_rain` and `docked_rain_delay` alongside the plain `mowing`,
`paused`, `returning`, `docked` and `error`. Put that on a dashboard if you
want to see *why* it is parked.

Note the third line above: the mower reports `workComplete` when it reaches the
dock even though rain is what sent it there. The rain reason is therefore held
until the mower actually cuts grass again — otherwise it would be discarded at
the exact moment you want to read it.

The five `binary_sensor` entities are the raw flags from `onProtectState`, one
per flag, with no interpretation on top.

`locked` is the one to look at when nothing happens. A mower whose panel is
locked, as when it is turned onto its side, discards every command and does
not say so. The integration therefore refuses a start, pause, dock or setting
change while `locked` is on, with an error that names the panel; reads still go
out. The lock can only be released with the PIN on the mower's own panel
([#99](https://github.com/nord-/ha-ecovacs-mower/issues/99)). The entity is
shown with the other sensors, not under diagnostics.

`rain_protect` (`isRainProtect`) is the exception: it is presented as a live
rain reading, named **Rain sensor** and given the `moisture` device class, so it
reads Wet/Dry. Two samples rule out the reading one could not, with the mower's
rain protection switched on in both:

| sample | setting | `isRainProtect` |
| --- | --- | --- |
| two seconds before a rain-stopped run | `RainDetect: 1` *(settings message)* | `1` |
| dry day, mower parked under cover | on in the app | `0` |

A flag that moves while the setting stands still is not the setting. The second
sample — a `getProtectState` answer from firmware 1.13.10 — also had
`isAnimProtect: 0` with animal protection switched on, which rules the
"protection is enabled" reading out a second time — on a sibling flag rather
than this one, so it leans on the five flags being the same kind of thing.

That second witness cuts both ways: `animal_protect` is not the
animal-protection setting either. What it is has since been established
(issue #45): whether animal protection is **in effect right now**, switched
on and inside its nightly window. The entity is named **Animal protection
active** for that reason, and the setting itself has a switch of its own —
see [Animal protection](#animal-protection) below.

What the samples do *not* separate is a wet sensor from a mower currently held
for rain: both read `1` two seconds before a rain-stopped run and `0` on a dry
day under cover. `moisture` fits either way, and telling them apart needs the
same rain event `rain_delay` needs, below.

`rain_delay` is deliberately left alone: no device class, no rename. The
working theory is that it covers the configured post-rain hold (three hours on
the verified hardware), which would explain why the device reports it
separately from the sensor — `isRainProtect` drops back to `0` as soon as the
sensor dries off in the dock, while the mower is still waiting. That is
**unconfirmed**. Confirming it takes a rain event:

```
grep onProtectState home-assistant.log | tail -5
```

`isRainDelay` should go to `1` when the run breaks, stay `1` after
`isRainProtect` has fallen back to `0`, and clear after the configured delay
rather than when the grass dries. "The configured delay" now has an entity of
its own to check against — see the next section — but reading the setting is
not the same as watching the flag follow it, so the theory stands unconfirmed.

The mower's own rain-aware *states* still come from `trigger`, which needs no
interpretation, not from these flags.

Note that the display name feeds the entity id at first registration only:
installs that predate the **Rain sensor** rename keep
`binary_sensor.<device>_rain_protection`, while fresh ones get
`binary_sensor.<device>_rain_sensor`. Nothing breaks, but an automation snippet
naming this entity is install-dependent.

All five `binary_sensor` flags are asked for with `getProtectState` when Home
Assistant starts, and updated from the `onProtectState` push after that. The
device only pushes when a flag flips, so before that command was wired up
(issue #31) the flags stayed `unknown` through any dry, uneventful spell — and
from every restart.

The rain *reason* on `sensor.activity` is not restored by a restart, though — it
comes from `trigger`, which nothing can ask for, so a restart during an active
rain delay reads as plain `docked` until the mower's next scheduled run.

### The rain sensor's setting, and the four entities named for rain

`switch.<device>_rain_detection` and `number.<device>_rain_delay_duration` are
the setting itself: whether the mower listens to its rain sensor at all, and
how many minutes it waits before resuming once a run has been cut short. Both
come from `onRainDelay`, a message the library has no handler for, which
carries the pair in one payload:

```
{"enable": 1, "delay": 180}
```

Nothing on the wire says what `delay` counts in. Minutes is read off the
reporter's app, which showed three hours against that 180 (issue #54). The
entity's ceiling of one day is a generous guess, not a firmware limit; the
range mirrors [Janverhu/ecovacs-goat-g1][goat-g1], which drives the same
command against a GOAT G1.

Both are disabled by default, like every other settings entity here.

That makes four entities with rain in the name, and they are four different
things:

| Entity | Kind | Answers |
| --- | --- | --- |
| `switch` **Rain detection** | setting | Is the rain sensor switched on? |
| `number` **Rain delay duration** | setting | How long a hold does it trigger? |
| `binary_sensor` **Rain sensor** | reading | Is the sensor wet right now? |
| `binary_sensor` **Rain delay** | reading | Is the mower holding right now? |

The two settings are read at startup with `getRainDelay` and updated from the
`onRainDelay` push after that — the same arrangement as the protection flags,
and for the same reason: the device pushes only when the setting changes, so
without the command they would read `unknown` until someone opened the app.

Writing either one sends `setRainDelay`, which carries **both** fields. Each
entity therefore resends the half it does not own, unchanged, from the last
value the mower reported. If that half has never arrived, the write is refused
rather than guessed: a default would silently overwrite a hold the owner chose,
or switch their rain sensor off.

[goat-g1]: https://github.com/Janverhu/ecovacs-goat-g1

### Animal protection

`switch.<device>_animal_protection` is the setting: whether the mower holds off
for animals at all. It comes from `onAnimProtect`, another message the library
has no handler for, which carries the setting and the window it applies in:

```
{"enable": 1, "start": "19:00", "end": "07:00"}
```

The window is shown as the switch's `start` and `end` attributes. It is not
editable from Home Assistant: `setAnimProtect` carries all three fields, so a
toggle resends the window the mower last reported, the way the Ecovacs app
does, and a toggle is refused while no window has been reported.

`binary_sensor.<device>_animal_protect`, named **Animal protection active**, is
a different thing: the setting *and* the clock inside the window. Toggled from
the app on a G1-800, it followed every toggle made inside the window and did
not move for one made outside it (issue #45). So a switch that reads on at
noon, with a 19:00–07:00 window, sits next to a binary sensor that reads off
until seven in the evening. Both are correct.

Like the rain setting, the switch is read at startup with `getAnimProtect` and
updated from the push after that, and it is disabled by default.

### When a job ends

`event.<device>_last_mowing_job` fires once each time a job stops for a known reason, with
`finished` or `manually_stopped` as the event type. It is the signal to
automate on for "the mowing is done" — the mower's state is not, because
`paused` covers a charge break and a rain pause as well as an ending.

Two sources feed it. The first is the one Home Assistant's own Ecovacs
integration uses, `reportStats`, which no GOAT has been observed to send:
across every capture taken so far, on two different classes and 28 job
endings, it has not arrived once, and the entity simply never fired. The
second is the mower's own stop announcement, which is what makes the entity
work here.

The announcement carries a reason, and only the two reasons that have actually
been observed are mapped: a completed job and one stopped from the app.
`finished_with_warnings` stays reachable from `reportStats` alone, since
nothing on the wire is known to mean it — firing it on a guess would tell an
automation a job ended cleanly when nobody knows that. A mower that does send
`reportStats` keeps using it: the first answer from it stands the second source
down for good. If such a mower turns up and its announcement happens to
arrive first, that single ending is reported twice before the switch settles;
nothing observed says any GOAT sends both.

### When a job starts

`event.<device>_job_started` fires each time the mower announces that
something started or resumed its job. The event type is the word the mower
sent, unchanged: `schedule`, `app`, `continue` (a resume after a charge
break) or `reborn`. The event data carries `phase`, `start` or `resume`, and
`job_type`, the kind of job: `schedule` for the app's schedule, `spotarea`
for a zone job, `border` for an edge cut, `borderrotate` for the trimming job
the app starts with the string trimmer ([#138](https://github.com/nord-/ha-ecovacs-mower/issues/138))
and `auto` for a plain start.

Use `job_type` to recognise the schedule's job, not the event type. The same
announcement carries different words on different firmware: a G1-800 says
`schedule` when a schedule window opens, while an O1200 says `continue` when
its schedule resumes after a charge break. A job paused and resumed from the
app fires `app` again, with `phase: resume`. A start from Home Assistant may
fire nothing yet, because nobody has seen which word it carries.

The event fires at the announcement: on a G1-800 about three seconds before
the mower leaves its charger and reads `mowing`, on an O1200 about 13 seconds
after it started. A condition on `lawn_mower.<device>` being `mowing` is
checked when the event fires, so on a G1-800 it is always false. If an
automation must only act once the mower is out, wait for it in the actions
instead.

For example, sending the mower back when the schedule starts it in the rain.
The wait matters on a G1-800: a dock command sent while it is still on its
charger may well do nothing, and the mower leaves a few seconds later anyway.

```yaml
automation:
  - alias: No scheduled mowing in the rain
    triggers:
      - trigger: state
        entity_id: event.my_goat_job_started
        not_from: unavailable
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.job_type == 'schedule' }}"
      - condition: state
        entity_id: weather.home
        state: [rainy, pouring, lightning-rainy]
    actions:
      - wait_template: "{{ is_state('lawn_mower.my_goat', 'mowing') }}"
        timeout: "00:02:00"
        continue_on_timeout: false
      - action: lawn_mower.dock
        target:
          entity_id: lawn_mower.my_goat
```

### How far along the mower is

`sensor.<device>_mowing_progress` reports the percentage of the running job that
is cut — the same figure the Ecovacs app shows next to the zone size.

The device answers `getStats` with three numbers, of which `deebot-client` keeps
two. The third, `mowedArea`, is the only one that moves during a run: `area` is
the *target* area of the current job and holds still while `mowedArea` climbs
towards it. The sensor is the ratio of the two, so the unit cancels — which
matters for edge cutting, where the target is the strip along the boundary rather
than the lawn.

Two things worth knowing:

- **Between jobs it holds the last job's figure**, and a bare telemetry zero
  cannot reset it: most firmware reports zeros when nothing is running, and a
  0 there would be indistinguishable from a job that has just started; some
  firmware never zeroes at all and keeps reporting the finished job's numbers,
  which is why the entity refuses to read the payload at all while the mower
  is parked. What resets the reading — to 0, not unknown — is the mower
  announcing that a job ended, acted on when the next one begins: unlike a
  telemetry zero, that announcement removes the ambiguity, since it is the
  device itself saying a new job has started. It is not the mower parking,
  since a run that docks to charge and resumes is one job and keeping its
  figure through the break is the point. On a mower that never sends those
  announcements the figure simply stands until real numbers replace it, so the
  first minutes of a job can still show the previous one's.
- **"Finished" is not this entity's job.** A completed run publishes its final
  figure here, but that figure is not always 100: for a zone the target is the
  polygon's estimate, and a mower that considers itself done after 24 of 32 m²
  reports 76 %. What to automate on instead is `event.<device>_last_mowing_job`,
  which fires `finished` when the mower says a job completed — not
  `lawn_mower.<device>` going from `mowing` to `paused`, which also covers a
  charge break and a manual or rain pause (see below) and so cannot tell a
  finished job from either of those.
- **It follows the push where there is one, and a poll where there is not.**
  Some mowers send `onStats` several times a second while cutting; others have
  been observed not to. Where it arrives, the reading tracks the mower, and a
  whole percent has to change before the entity writes a new state. Where it
  does not, a poll fills in: one request at startup to sync, then every five
  minutes while a run is in progress, stopping when the mower parks. On a
  G1-800 that tick asks for the state and the stats together, in the one
  batched request the Ecovacs app uses, instead of three separate ones. A run
  interrupted by charging needs no special case — the mower docks, the poll
  stops, and it starts again when the job resumes. The poll is also why the
  final figure comes from elsewhere: its five-minute cadence rarely lands on the
  last percent of a run, so the reading is completed from the job-finished
  message the mower pushes at the same moment.

`paused` is deliberately not a reason to stop asking: it is a normal mid-run
state (rain, a manual pause), not a sign the job has ended, and the poll keeps
going regardless of which non-docked state the mower is currently in.

The same poll refreshes the job-target-area and job-target-duration sensors,
which the device otherwise leaves untouched between restarts. Named after what
they actually hold — GOAT's `getStats` reports the running job's target, not
what has been cut or elapsed so far; only `mowedArea` climbs during a run.

### The UWB beacons

On a beacon-guided GOAT, each beacon gets its own sensor:

```
sensor.<device>_beacon_<serial>    83 %
```

The serial is the code the Ecovacs app prints next to each beacon on its own
maintenance page, so the two agree on which one is which. They are batteries as
far as Home Assistant is concerned — `device_class: battery` — which means the
built-in low-battery handling applies without anyone writing a template.

Issue #40 proposed `sensor.<device>_beacon_<sn>_battery` with the serial as an
attribute; this drops the `_battery` suffix since `device_class: battery`
already says what the reading is, and the serial moved into the entity id and
name since it is already the unique identifier for the sensor.

They appear once the mower has first reported its beacons, not at setup: the
payload is what says how many there are and what they are called, and nothing
else does. A beacon that stops being reported keeps its entity and reads unknown
rather than holding the dead cell's last charge; deleting it is a manual step in
the entity registry, deliberately, because a poll that failed is not proof that
a beacon is gone.

`deebot-client` drops these. Its `LifeSpan` enum has no member for the
`uwbCell` component, and it raises on one rather than skipping it — which took
the rest of the answer with it, since the parser publishes as it goes. On a
G1-800 the components arrive in the order blade, beacons, lens brush, so the
blade percentage worked, the beacons were invisible, **and the lens brush
reported a value from before the beacons were paired that could never change.**
That last one is fixed here too, as a side effect of not giving up on the
answer.

Parsing the beacons is only half of it: they also have to be asked for. The
mower answers `getLifeSpan` with the components the request lists, and the
library lists the ones it builds entities for — blade and lens brush on the
beacon-guided models, never a beacon — so its own poll never came back with a
beacon in it. The Ecovacs app asks with an empty
list and gets everything, and so does this integration (issue #100). Until that
was fixed, the beacon sensors only appeared if an `onUWB` push (below) arrived
after a restart, and stayed unavailable until one did.

The empty list is sent only to the G1-800. Other models do not all read it as
"everything": an O1200 answers it with the blades alone, so its weed rope and
trimmer brush sensors never got a value (issue #146). Every model without
beacons is asked for its components by name, as the library does.

#### Two sources, and they do not always agree

The mower also pushes the beacon batteries on its own, in an `onUWB` message the
library has no handler for either. That push is what fills the sensors in when
`getLifeSpan` is not answered — which happens on firmware 1.36.208, where polls
return `errno 500` intermittently or constantly — and it fills them in faster
after a restart, since it does not wait for a round trip.

The two numbers are **not** interchangeable. On the four beacons this was
captured against, three matched exactly and one read a round `100` in the push
against `83` in `getLifeSpan`, in every sample across two days. Which one is
correct cannot be settled from the wire; the only hint is that the push is the
one reporting a round `100` where the other reports less, which is what
saturating at the top of a range looks like.

So the sensor picks deliberately rather than showing whichever arrived last: the
`getLifeSpan` reading always wins, and a pushed one is only ever used for a
beacon the poll has not reported. Otherwise the disputed beacon would flap
between 83 % and 100 % and no low-battery automation built on it could be
trusted.

#### There is no per-beacon reset button, and none is needed

The beacon percentage is a live measurement, not a consumable counter like the
blade. Replacing a flat cell brought its reading back to 100 % on its own, with
no reset command sent by anything — Home Assistant or the Ecovacs app — across a
capture that contained every command either of them sent. So unlike the blade
and the lens brush, there is nothing for a reset button to do. Issue #63 is
closed on that basis.

### The core temperature

On the G1-800, `sensor.<device>_core_temperature` shows the mower's core
temperature in °C, as a diagnostic sensor. It comes from the
`onFwBuryPoint-bd_coreinfo` message the library has no handler for, which the
mower sends only when the temperature moves by a degree, three to thirty-nine
minutes apart in the captures behind issue #76. The sensor therefore holds the
last value between messages, and restores it after a Home Assistant restart
rather than reading unknown until the next message, which for a steady
temperature could take an hour. The first message after the restart replaces
the restored value. The restored value carries the restart time, not the time
it was measured, so after a long downtime with the mower asleep it can be hours
or days old until the next message arrives. A restart that finds nothing usable
stored, as on the first run, still starts at unknown. Readings of 33 to 37 °C
were seen.

An O1200 sends the same message in the same shape, but no owner has run the
sensor there yet, so it is off for every class but the G1-800 until one has.

### The beacons' firmware update

A G1-800 reports whether its navigation beacons have a firmware update waiting,
and how an update is going, in two read-only diagnostic entities:

```
binary_sensor.<device>_beacon_update_available    off / on
sensor.<device>_beacon_update_state               0
```

They come from `getUWBOta`, which the mower answers with
`{"needUpdate": 0, "otaState": 0}`, and from the `onUWBOta` push it sends while
an update runs, which the library has no handler for. The integration reads
`getUWBOta` once when the entities are added and again when the mower comes back
after being unavailable, so they have a value from startup and no new poll runs
for them. A push that carries only `otaState` leaves the other entity at what
the last answer said.

The sensor is the raw number on purpose. What a G1-800 on firmware 1.36.208 has
been seen to do:

| `otaState` | `needUpdate` | when |
| --- | --- | --- |
| `0` | `0` | idle |
| `0` | `1` | after the mower and its beacons were power-cycled |
| `1` | | seconds after the app started an update |
| `4` | `1` | about 45 s later, and it stayed there |

`4` was seen together with a failed result on two beacons and a bury point
reporting `result: 0`, which fits a failed attempt, but nobody has confirmed
that, and no other value has been seen. So the sensor shows the number and
names no states. To be told when something changes, trigger an automation on
the sensor's state changing, or on the binary sensor turning on.

Starting an update, the `setUWBOta` the app sends, is deliberately not
implemented here: it is a write, and nothing is known about what it does to a
mower that is mowing.

Only the G1-800 has them, because only its profile has `beacon_ota`. On any
other model the entities do not exist.

### Entities disabled by default

**17 of the 40 entities** ship with `entity_registry_enabled_default=False`,
all inherited unchanged from upstream Home Assistant core's `ecovacs`
integration — they're advanced settings or diagnostics, off by default
there too. They appear in the mower's entity list right after setup, but
stay disabled and report no state until you turn them on by hand (device
page → the entity → the cog icon → enable). That's expected behaviour, not
a bug: if one of these looks blank or "unavailable," this is why.

| Platform | Disabled | Which |
|---|---|---|
| `switch` | 6 of 6 (7 of 7 on the G1-800) | all of them: advanced mode, TrueDetect, child lock, lift warning, boundary crossing warning, safety protection and, on the G1-800, edge cutting |
| `select` | 1 of 1, where it exists | edge mode |
| `number` | 3 of the 3 fixed ones (2 of 2 on the A1600 RTK) | all of them: volume, cutting direction and rain delay duration; the A1600 RTK has no device-wide cutting direction (see "Mower-wide (Auto mode) settings"). The per-area and Auto settings are enabled |
| `sensor` | 4 of the 16 fixed ones (18 on the G1-800) | IP address, Wi-Fi signal strength, Wi-Fi network name, and **error code**. The per-beacon sensors and the beacon update state are enabled |
| `button` | 5 of 8 (5 of 9 on the G1-800 and O1200 LiDAR Pro, 5 of 10 on the A3000 LiDAR Pro) | the four consumable-lifespan resets (blade, lens brush, trimmer brush, weed rope) and "Log area parameters" — "Locate mower", "Clear fault", "End mowing task" and, where they exist, "Mow border" and "Trim edges" are enabled by default |

**If you're planning anything on the error sensor** — an alarm, a
notification, a dashboard card — note that it does not exist as an
enabled entity out of the box. `sensor.<device>_error` is created disabled
and reports nothing until you enable it by hand, same as the other 16
above. This is the one entity in this list someone is likely to go
looking for by name, so it's worth repeating here rather than only in the
table.

For an alarm, though, **`binary_sensor.<device>_fault` is the one you
want** — it is enabled by default and, unlike the error sensor, it does
not go back to "fine" on its own. See the next section.

### A fault that stays until something actually clears it

`sensor.<device>_error` reports the last code the mower sent. On firmware
1.36.208 that turned out to be useless for alarming
([#53](https://github.com/nord-/ha-ecovacs-mower/issues/53)): a blade-disc
jam pushed `code:[406]` exactly once and was followed **89 milliseconds
later** by `code:[0]` — and then by another 3076 zeros over the 38 minutes
the mower sat stuck on the lawn draining its battery. The error sensor read
`0` the whole time, and `lawn_mower` read `paused`, which is
indistinguishable from a pause by hand. Nothing an automation could fire on
existed for longer than a tenth of a second.

The zeros are not the mower saying it recovered — they keep arriving at
about 1.4 per second whatever the machine is doing. So
`binary_sensor.<device>_fault` ignores them entirely. It goes `on` for any
non-zero code and goes `off` only when something says the fault is really
over:

- the mower **docks**, or
- the mower **starts mowing** again, or
- you press **Clear fault**.

The code and its text ride along as attributes, so a notification can name
the fault without reading the error sensor:

```yaml
automation:
  - alias: Mower is stuck
    triggers:
      - trigger: state
        entity_id: binary_sensor.goat_fault
        to: "on"
    actions:
      - action: notify.mobile_app_phone
        data:
          message: >
            Mower fault {{ state_attr('binary_sensor.goat_fault', 'code') }}:
            {{ state_attr('binary_sensor.goat_fault', 'description') }}
```

There is deliberately **no timer and no counter** here — no "clear after
five minutes of no error", no "clear after ten zeros in a row". The zero
flood is unbounded: it lasted exactly as long as it took the owner to walk
out to the mower, so no threshold can tell recovery from a heartbeat. If
you want a delay, put it in your own automation with `for:`, where you can
tune it.

**Clear fault** needs nothing from the mower — it releases local state — so
it works while the machine is unreachable, and it is what guarantees the
fault cannot get stuck if some firmware never reports docking or mowing.
Every latch and release is logged at INFO with the reason, which is the
evidence to attach to an issue if it ever behaves oddly.

The latch itself lives in memory only: restarting Home Assistant or
reloading the integration clears it, and it comes back only if the mower
still reports a non-zero code when the integration starts back up.

### Error codes without a description

The error sensor's state is the raw code; its `description` attribute is the
text for it. That text comes from `deebot-client`, whose table predates the
mower line, so a GOAT-only code arrives with no description at all
([#37](https://github.com/nord-/ha-ecovacs-mower/issues/37)). The integration
fills the gaps it knows about:

| Code | Description | Ecovacs app also suggests |
|---|---|---|
| 422 | Weak signal. Return to the station. | clean the panoramic camera, the AI front camera and the ToF sensor; mow in daylight, not in heavy rain |
| 406 | Blade-disc blocked! Blade-disc cannot rotate. | — |
| 603 | Blade-disc cannot rotate. | — |
| 604 | Blade-disc cannot rotate. | — |
| 621 | GOAT suspended. | — |
| 622 | GOAT tilted. | — |
| 623 | GOAT tipped over. | — |
| 627 | Bumper continuously triggered. Please assist in recovery. | — |

A code in neither table leaves the attribute empty and logs a warning naming
the code, once per code per restart. **That warning is the ask:** report the
code together with what the Ecovacs app shows for the same alarm in
[#37](https://github.com/nord-/ha-ecovacs-mower/issues/37), and it can be
added here. The app is the only authoritative source — Ecovacs publishes no
code reference for GOAT.

The app's wording is only readable while the alarm is on screen, and a log
line is usually read afterwards. So the same code also raises a notification
(the bell in the sidebar), one per mower, named after the mower and its class.
**Open the Ecovacs app while it is showing.** Every following error push adds a
line with its time and its whole code list in the order the mower sent it,
known codes included: on an O1200 a tipped-over mower raised 622, then 627 on
top of it, then 621 on top of both, and the order is part of what is worth
reporting. A push that repeats the line above it is counted on that line. The
notification stays until you dismiss it, and the next unknown code after that
starts a fresh one. The zero a mower keeps sending as a heartbeat adds nothing.
This is raised for the supported mower classes
([#133](https://github.com/nord-/ha-ecovacs-mower/issues/133)).

## Collecting logs

The **Show logs** button on the integration page filters Home Assistant's log
for the literal string `ecovacs_mower`, and nothing else. Almost everything
worth reading — command timeouts, the MQTT traffic, the raw map messages — is
logged by `deebot_client`, and those lines do not contain that string. So the
panel reports "No issues found for the search term 'ecovacs_mower'" even when
the log is full of relevant lines ([#26](https://github.com/nord-/ha-ecovacs-mower/issues/26)).
The filter comes from the Home Assistant frontend, which builds it from the
integration's domain; it cannot be changed from here.

The integration does log its own warning when the mower does not confirm a
command it was sent, so a failed start or pause shows up under the domain
filter — but the reason for it is in `deebot_client`'s lines, not ours.

To get a usable log:

1. Turn on **Enable debug logging** on the integration page. That covers both
   `custom_components.ecovacs_mower`, which Home Assistant always adds for the
   integration itself, and `deebot_client`, which it adds because
   `manifest.json` lists it under `loggers`. The equivalent in
   `configuration.yaml`, if you prefer it to survive restarts:

   ```yaml
   logger:
     logs:
       custom_components.ecovacs_mower: debug
       deebot_client: debug
   ```

2. Reproduce the problem.
3. Go to **Settings → System → Logs**, clear the search box or search for
   `deebot`, and use **Download full log**. The search only looks at the lines
   already loaded in the browser, so downloading beats scrolling.

For anything about the map, `deebot_client` at debug level is the only thing
that shows whether the mower sends `onMI`/`onArI`/`onMapTrack`/
`onSpecialContour` — or `onMapTrace`, which firmware 1.17 sends instead of
`onMapTrack`, or `onMapInfo_V2`, which is 1.36's replacement for `onMI` — at
all. That is the log to attach to a map issue, and the `info` fields have to
be left intact: they are the map geometry itself.

At setup and after every reconnect the integration asks the mower for its map,
under whichever name the mower answers, the way the clean commands already
pick theirs: `getMI` for the non-V2 family, answered with `onMI`, and
`getMapInfo_V2` for V2, answered with `onMapInfo_V2`. Besides the boundary,
that answer is what tells the integration which map is in use, and the
per-area names wait for it.

The non-V2 mower this was confirmed on, an A1600 LiDAR Pro, pushes `onMI` only
while it believes the Ecovacs app is open, which the app signals with an
`appping` when it opens and every two minutes or so after. A `getMI` on its
own is acknowledged and nothing follows, so the integration sends an `appping`
first, the way the app does. The mower never answers the ping, and the
integration does not wait for it.

The map request tries `getMapInfo_V2` first. A non-V2 mower does not answer
it, so `deebot_client` logs `No response received for command "getMapInfo_V2"`
once after each restart, and again if the mower reconnects, and its map and
area names arrive about 20 seconds later than they otherwise would. That
warning is expected on a non-V2 mower. If a V2 mower's map loses its boundary,
report it with the log around it.

## Current status

The `lawn_mower` entity is confirmed working against a real O1200: state
tracks the mower within seconds, and `start_mowing`, `pause`, and `dock` all
do what they should. It is also the one entity here that polls, every five
minutes: the mower does not always announce that it has finished and docked,
and without a poll the entity keeps reporting the run it is no longer doing. Its start command is also confirmed on an O800 RTK by
the user who reported that model.

The test suite, hassfest and HACS validation all pass in CI. The HACS job
skips the `brands` check, which requires an icon in the Home Assistant brands
repository — a requirement for listing in the HACS default store that does
not affect installation as a custom repository.

See the [Hardware support](#hardware-support) table above for which entities
have been confirmed against real hardware, model by model. If you install this
and something doesn't match what's documented here, an issue report is
useful — include your device class from the warning above if you're not on
one of the models in the table.

## License and credit

GPL-3.0. This project contains code derived from Home Assistant core's
`ecovacs` integration (Apache-2.0) and depends on `deebot-client`
(GPL-3.0). See [`NOTICE`](NOTICE) for the full attribution.
