# Fi Tracking for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A custom [Home Assistant](https://www.home-assistant.io/) integration for [Fi](https://fitracking.com/) smart GPS dog collars - live location, activity and rest tracking, collar light control and Lost Dog mode.

> Personal fork of [sbabcock23/hass-tryfi](https://github.com/sbabcock23/hass-tryfi), renamed to follow Fi's rebrand from `tryfi.com` to `fitracking.com`. It no longer depends on `pytryfi` - the API client is built in. See [Differences from upstream](#differences-from-upstream).

## Features

### Device tracker

A `device_tracker` entity per pet, fed by the collar's reported GPS fix, so the pet appears on the map and can back a `person` entity.

A poll that brings back the same fix is not written again. Home Assistant forces
every write of a tracker that is not polled, which made each poll a new recorder
row and reset `last_changed` every few seconds, so a `for:` duration on the
tracker could never be met. A new position is still written as usual, so walks
keep their full detail at any polling rate; a repeat only moves `last_reported`.

### Sensors

Activity and rest statistics are created for every combination of period (`daily`, `weekly`, `monthly`) and metric:

| Metric | Unit | Device class | State class |
|---|---|---|---|
| Steps | `steps` | - | `total` |
| Distance | `km` | `distance` | `total` |
| Sleep | `min` | `duration` | `total` |
| Nap | `min` | `duration` | `total` |
| Active | `min` | `duration` | `total` |
| Goal | `steps` | - | `measurement` |

The totals reset at the start of their period, and each carries that start -
Fi's own, read with every refresh - as `last_reset`, so Home Assistant sees a
new day, week or month for what it is. None of them are `total_increasing`:
Fi also revises them downward after first reporting them, and Home Assistant's
10% reset tolerance is relative - so a 30 m correction to a 50 m morning walk
would read as a counter reset and add a phantom cycle to the sum. `Goal` is a
target, not a total, and stays `measurement`.

`Sleep` and `Nap` are whole minutes, which is how they have always been shown.
While the pet sleeps, Fi counts the seconds up with the clock between the
collar's uploads, so fractions of a minute made a new recorder row on every poll
and carried nothing that was ever displayed. A half minute rounds up, as the
display does.

Plus, per pet: collar battery level (`%`, `battery`), activity type, current place name, current place address, and the current connection source. Each Fi Base reports `Online` / `Offline`.

A metric Fi has not reported reads `unknown`, never `0`.

### Rest periods follow the calendar, like the Fi app

Fi exposes rest twice. `restSummaryFeed` files a whole session under the local
day it **began** and never splits it, so its daily bucket reports `0` sleep for
as long as the current night started yesterday. The Fi app does not show that
number, and neither does this integration: `Sleep` and `Nap` read `restFeed`,
whose daily total is clipped at midnight. A night running 21:19 → 08:34
contributes its portion before midnight to yesterday and the 8h 30m after it to
today. `Steps`, `Distance` and `Goal` were already calendar-aligned.

Fi's weekly and monthly rest totals are not clipped the same way: a night is
counted whole in the week or month it **began** in. On the first morning of a
week or month the night just slept would therefore count nowhere in the new
period, and `Weekly Sleep` would read `0` until the next evening. The
integration adds the missing part back: the stretch of that one night from the
period's start to the night's end, both taken from Fi's own overnight summary
and never more than Fi's total for the night. While that night is still running
and Fi has given it no end yet, Fi's daily sleep stands in for it - it is the
same night, clipped at the same midnight. Nothing else is added to or taken
from Fi's totals.

Where a week starts is Fi's decision, not Home Assistant's and not this
integration's: the period start is read from Fi's activity summary on every
refresh. Fi starts its week on Monday, which is also where Home Assistant's own
weekly statistics start; the first day of the week in a user's profile only
changes how calendars are displayed.

Two small differences remain and are Fi's own. The added stretch runs from the
period's start to the night's end, so a stir inside it counts as sleep. And Fi
does not always file a rest the same way in its daily and its weekly total - a
doze straight after getting up can be sleep in one and a nap in the other - so
the daily figures of a week do not add up exactly to the weekly one.

So a `0` is a real `0`, and every period answers the same question the app does:
what did the pet do *in this day, this week, this month*.

Two sensors cover what a calendar period cannot say on its own:

| Sensor | Meaning |
|---|---|
| `Last Night Sleep` | The night as one unbroken session, uncut by midnight - Fi's settled overnight total. Keyed by the evening the night began, so the integration asks Fi for both candidate evenings and reports the most recent one that has finished. `unknown` only when neither has, with `sleep_start` / `sleep_end` attributes. All three values are Fi's own, unaltered. |
| `Resting Since` | Timestamp Fi's current `OngoingRest` began, or `unknown` while the pet is on a walk. Fi means "settled at a place" here, not "asleep", so this keeps running after the pet wakes up. |

From midnight until the pet wakes, Fi reports the night in progress as if it were
finished, with `sleepEnd` following the collar's latest upload and the total
growing with it. That is not last night, so it is not shown: the night counts as
finished once Fi's `sleepEnd` has stood still for 15 minutes, and until then the
sensor keeps the night before. On waking, Fi trims the end back by a few seconds
and never moves it again, so the switch happens about a quarter of an hour after
the pet gets up, and it shows Fi's final figures.

The end also stands still when the collar cannot upload - out of range, switched
off, flat, or back but not yet synced - and that is not the pet getting up. Fi
tells the two apart on its own rest bar: while the collar is quiet it keeps
drawing rest up to the present, and once the pet is up the bar shows something
other than rest after the night's end - awake, active, or the collar taken off.
So a night also needs that before it counts as finished. Only today's bar is
read: when the collar went quiet before midnight, the minutes from its end to
midnight are on yesterday's bar and are not the pet being up. Fi pads the last
rest a few minutes past the end now and then, which the 15 minutes already
cover. A collar silence, which the end alone would read as the pet getting up,
keeps the night running. Nothing is remembered between polls, so
a restart changes nothing, and an answer from Fi without the rest bar falls back
to the end alone.

### Day Phase - the whole day as 1440 minutes

Totals say how much; they do not say *when*. Fi also exposes the two bars its app
draws on the health page - rest and activity, placed against the local day - and
the `Day Phase` sensor turns them into one timeline where **every minute of the
day carries exactly one phase**, so the six always add up to 1440.

| Phase | Meaning |
|---|---|
| `night_sleep` | Rest belonging to a night rather than to the day - last night's tail after midnight, and the next night once Fi has started it |
| `day_sleep` | Any other rest |
| `active` | Fi judged the pet active - walks and everything else |
| `idle` | Reporting, but neither resting nor active. Usually empty: Fi pads every activity event to ~12 minutes, which swallows the short gaps between rests |
| `offline` | Collar off or charging; nothing is knowable here |
| `no_data` | The part of the day Fi has not reported on yet |

The state is the phase Fi last reported, over midnight too: in a day's first
minute nothing of it is reported yet, and the state stays on the end of
yesterday's bar rather than going `unknown`. The bar itself is on the attributes,
already ordered and gapless, so a card needs no arithmetic of its own:

```yaml
day_minutes: 1440
reported_minutes: 1390
totals: {night_sleep: 715, day_sleep: 537, active: 79, idle: 0, offline: 59, no_data: 50}
segments:
  - {phase: night_sleep, start: 0, minutes: 56}
  - {phase: active, start: 56, minutes: 3}
  - {phase: night_sleep, start: 59, minutes: 454}
```

Fi draws its bars up to the present, so the bar grows every minute. Cards read
the live state, which always carries it; the recorder keeps only the phase, not
a fresh copy of `segments`, `totals` and `reported_minutes` every minute.

Fi stretches any event shorter than its minimum render width to that width, so
short slices - the three-minute `active` stubs either side of a long rest - are
placements, not measurements. The bar mirrors what the Fi app draws; the `Active`
stat sensor carries Fi's own figure. The same stretching reaches past the present
- an ongoing rest can come back padded up to ~12 minutes into the future, and Fi
alternates padded and unpadded answers within seconds - so the bar stops at the
present: anything later is `no_data`. The newest minute also waits for the rest
bar: Fi moves the activity bar on to a new minute about ten seconds earlier, which
would otherwise show a rest still running as a one-minute stir. A pet that really
got up shows a minute later instead.

A day is night, day, next night, and a night always straddles two bars: its
evening hours belong to the day it began, its remaining hours to the next one.
Both ends are Fi's own; the integration does not decide where a night lies. The
morning one is bounded by the settled session's `sleepEnd`, or left open while
the pet is still *in* that night: Fi answers `Unavailable`, keeps moving
`sleepEnd` with every upload, or the collar has gone quiet (see `Last Night
Sleep` above). The evening one comes from Fi's overnight summary for today's
date, which is `Unavailable` until Fi starts the night and then carries the
start Fi gave it. Fi does that once a rest reaching past 20:00 has gone on for
about an hour, and backdates the night to when the pet lay down - never earlier
than 20:00. Until then the evening rest is `day_sleep`, as Fi counts it; once
Fi starts the night the state turns `night_sleep` and the bar redraws from the
backdated start. `Daily Nap` drops and `Daily Sleep` rises by the same minutes
at that moment. The day's `change` statistic follows the move, so it ends on
Fi's final figure for both.

A nap straight after getting up shows as `night_sleep` until the night settles,
then as `day_sleep`. Until then Fi may still carry the night on over it, as it
does over a stir, and its answers cannot tell the two apart any sooner: a stir
differs from a nap only in Fi moving the end one poll after redrawing the bar.

Because every statistic carries a state class, they are recorded as **long-term statistics** and can be charted over months. For a per-day view, chart the daily `change` - what the total gained that day, which for a daily total is the day's figure:

```yaml
type: statistics-graph
entities: [sensor.rex_daily_distance]
period: day
stat_types: [change]
chart_type: bar
```

Up to version 2.10 these sensors were `measurement`. Statistics recorded until
then keep their `min`/`max`/`mean`; from the upgrade on they carry `change` and
`sum`, so a long chart shows a break on that day. A daily `max` was never
reliable: the last value of a day lingers for a few seconds into the next one,
which made each day's `max` at least the previous day's total.

### Behaviour sensors

Fi's collar detects five behaviours, each exposed as a sensor counting today's
events:

| Sensor | Fi id | Icon |
|---|---|---|
| Barking | `barking` | `mdi:bullhorn` |
| Eating | `eating` | `mdi:food-drumstick` |
| Drinking | `drinking` | `mdi:cup-water` |
| Licking | `cleaning_self` | `mdi:emoticon-tongue-outline` |
| Scratching | `scratching` | `mdi:hand-back-right` |

Each carries the individual event times as attributes, oldest first, so a chart
can rebuild the whole day without waiting on recorder history:

```yaml
events: ["2026-09-19T01:27:28+03:00", "2026-09-19T01:29:52+03:00"]
last_event: "2026-09-19T01:29:52+03:00"
```

The counts reset at local midnight and are `total` with `last_reset`, like
the activity statistics above. They are fetched directly from Fi's
`getPetHealthTrendsForPet` query. For a few minutes after midnight Fi still
serves yesterday's chart, which would date yesterday's events to later today and
count them a second time; a chart holding an event later than
now is therefore read as no events yet.

### Binary sensor

Collar battery charging state, with the `battery_charging` device class.

### Light

The collar LED is exposed as a `light` entity. Fi supports a fixed palette - red, green, blue, light blue, purple, yellow and white - and the closest match to the requested colour is used.

### Select

Lost Dog mode is a `select` entity with `Safe` and `Lost` options.

## Installation

### HACS (recommended)

1. In HACS, add this repository as a **custom repository** with category **Integration**.
2. Search for **Fi Tracking** and download it.
3. Restart Home Assistant.

### Manual

1. Copy `custom_components/fitracking` into your Home Assistant `custom_components` directory.
2. Restart Home Assistant.

## Configuration

Add the integration from **Settings → Devices & Services → Add Integration → Fi Tracking**, then supply:

| Field | Description |
|---|---|
| Username | The e-mail address of your Fi account |
| Password | Your Fi account password |
| Polling | Seconds between updates (default `30`, minimum `1`). Every refresh fetches the whole day, so a slower rate loses nothing; a change just shows that much later |

The polling rate can be changed later from the integration's **Configure** dialog; the entry reloads automatically so the new value takes effect immediately.

Fi's gateway answers `502` in short bursts, so a request that fails on a
retryable status is tried twice more, half a second and then two seconds later,
before the refresh is called a failure. A pet whose detail request fails anyway
keeps the values from its last good refresh rather than blanking them - a failed
fetch is not the same thing as Fi reporting nothing, and only the latter should
read `unknown`.

An HTML error page in place of Fi's JSON (a gateway or CDN error) counts as a
connection failure too: at startup the entry retries setup on its own instead of
staying failed until a manual reload.

The entry is titled `Fi Tracking`, not with the account's e-mail address, because
Home Assistant quotes the title in its setup and sign-in warnings. An entry from
before 2.13.1 that is still titled with its e-mail is renamed on its next setup; a
title you chose yourself is kept.

An active Fi membership is required - the collar reports nothing without one.

## Dashboard

The three charts need [apexcharts-card](https://github.com/RomRider/apexcharts-card);
the controls are built-in cards. Replace `rex` with your own pet's slug.

### The day as one bar

One 1440-minute-long bar across a 24-hour axis, each phase drawn where it
happened. Every series reads the same `segments` attribute and draws its own
phase as thick line runs, so the bar is gapless and the part Fi has not reported
yet is simply missing from the right-hand end.

```yaml
type: custom:apexcharts-card
graph_span: 24h
span:
  start: day
cache: false
update_interval: 5min
chart_type: line
header:
  show: true
  title: Day
  show_states: true
apex_config:
  chart:
    height: 150
    toolbar:
      show: false
  markers:
    size: 0
  stroke:
    curve: straight
    lineCap: butt
  legend:
    show: true
    position: bottom
    horizontalAlign: left
    fontSize: 11px
    markers:
      width: 8
      height: 8
      radius: 2
  grid:
    show: true
    borderColor: var(--divider-color)
    yaxis:
      lines:
        show: false
  xaxis:
    type: datetime
    tickAmount: 8
  yaxis:
    min: 0
    max: 2
    show: false
  tooltip:
    x:
      format: HH:mm
series:
  - entity: sensor.rex_day_phase
    name: Night sleep
    color: "#5B37C4"
    stroke_width: 26
    show:
      legend_value: false
      in_header: false
    data_generator: >-
      const P='night_sleep';const d=new Date();d.setHours(0,0,0,0);const
      b=d.getTime();const o=[];(entity.attributes.segments||[]).forEach(s=>{if(s.phase!==P)return;const
      a=b+s.start*6e4,z=a+s.minutes*6e4;o.push([a,1],[z,1],[z+1,null]);});return o;
  - entity: sensor.rex_day_phase
    name: Day sleep
    color: "#9D5CFF"
    stroke_width: 26
    show:
      legend_value: false
      in_header: false
    data_generator: >-
      const P='day_sleep';const d=new Date();d.setHours(0,0,0,0);const
      b=d.getTime();const o=[];(entity.attributes.segments||[]).forEach(s=>{if(s.phase!==P)return;const
      a=b+s.start*6e4,z=a+s.minutes*6e4;o.push([a,1],[z,1],[z+1,null]);});return o;
  - entity: sensor.rex_day_phase
    name: Active
    color: "#14CD71"
    stroke_width: 26
    show:
      legend_value: false
      in_header: false
    data_generator: >-
      const P='active';const d=new Date();d.setHours(0,0,0,0);const
      b=d.getTime();const o=[];(entity.attributes.segments||[]).forEach(s=>{if(s.phase!==P)return;const
      a=b+s.start*6e4,z=a+s.minutes*6e4;o.push([a,1],[z,1],[z+1,null]);});return o;
  - entity: sensor.rex_day_phase
    name: Idle
    color: "#7A8290"
    stroke_width: 26
    show:
      legend_value: false
      in_header: false
    data_generator: >-
      const P='idle';const d=new Date();d.setHours(0,0,0,0);const
      b=d.getTime();const o=[];(entity.attributes.segments||[]).forEach(s=>{if(s.phase!==P)return;const
      a=b+s.start*6e4,z=a+s.minutes*6e4;o.push([a,1],[z,1],[z+1,null]);});return o;
  - entity: sensor.rex_day_phase
    name: Collar off
    color: "#3C424B"
    stroke_width: 26
    show:
      legend_value: false
      in_header: false
    data_generator: >-
      const P='offline';const d=new Date();d.setHours(0,0,0,0);const
      b=d.getTime();const o=[];(entity.attributes.segments||[]).forEach(s=>{if(s.phase!==P)return;const
      a=b+s.start*6e4,z=a+s.minutes*6e4;o.push([a,1],[z,1],[z+1,null]);});return o;
  - entity: sensor.rex_daily_sleep
    name: Sleep
    float_precision: 0
    show:
      in_chart: false
      in_header: true
      legend_value: false
  - entity: sensor.rex_daily_nap
    name: Naps
    float_precision: 0
    show:
      in_chart: false
      in_header: true
      legend_value: false
```

Two of those series draw nothing. `in_chart: false` with `in_header: true` makes
Fi's own Sleep and Nap totals ride along as the card's header values, which is
where the day's numbers belong once the bar itself shows the placement. The
phase series are pushed out of the header for the same reason - they all carry
the same enum state, so `in_header: false` keeps the header two values wide and
`legend_value: false` stops the legend reading `Night sleep: n/a`.

### Behaviours today

Five lanes across a 24-hour axis, one thin vertical tick per detected event, in
Fi's own colours. The series are built from the `events` attribute rather than
recorder history, so the full day renders immediately after a restart.

```yaml
type: custom:apexcharts-card
graph_span: 24h
span:
  start: day
cache: false
update_interval: 5min
chart_type: line
header:
  show: true
  title: Behaviours today
  show_states: false
apex_config:
  chart:
    height: 240
    toolbar:
      show: false
  markers:
    size: 0
  stroke:
    curve: straight
    width: 2
  legend:
    show: false
  grid:
    show: true
    borderColor: var(--divider-color)
    yaxis:
      lines:
        show: false
  annotations:
    yaxis:
      - y: 1.5
        borderColor: var(--divider-color)
        strokeDashArray: 4
      - y: 2.5
        borderColor: var(--divider-color)
        strokeDashArray: 4
      - y: 3.5
        borderColor: var(--divider-color)
        strokeDashArray: 4
      - y: 4.5
        borderColor: var(--divider-color)
        strokeDashArray: 4
  xaxis:
    type: datetime
  yaxis:
    min: 0
    max: 6
    tickAmount: 6
    labels:
      formatter: >-
        EVAL:function(v){return
        ['','Scratching','Licking','Drinking','Eating','Barking'][Math.round(v)]||''}
  tooltip:
    x:
      format: HH:mm
series:
  - entity: sensor.rex_barking
    name: Barking
    color: "#AD581F"
    stroke_width: 2
    data_generator: |
      const y = 5;
      const out = [[new Date(start).getTime(), null]];
      (entity.attributes.events || []).forEach(t => {
        const x = new Date(t).getTime();
        out.push([x, y - 0.34]);
        out.push([x, y + 0.34]);
        out.push([x + 1000, null]);
      });
      return out;
  - entity: sensor.rex_eating
    name: Eating
    color: "#FFA411"
    stroke_width: 2
    data_generator: |
      const y = 4;
      const out = [[new Date(start).getTime(), null]];
      (entity.attributes.events || []).forEach(t => {
        const x = new Date(t).getTime();
        out.push([x, y - 0.34]);
        out.push([x, y + 0.34]);
        out.push([x + 1000, null]);
      });
      return out;
  - entity: sensor.rex_drinking
    name: Drinking
    color: "#5CB5F5"
    stroke_width: 2
    data_generator: |
      const y = 3;
      const out = [[new Date(start).getTime(), null]];
      (entity.attributes.events || []).forEach(t => {
        const x = new Date(t).getTime();
        out.push([x, y - 0.34]);
        out.push([x, y + 0.34]);
        out.push([x + 1000, null]);
      });
      return out;
  - entity: sensor.rex_licking
    name: Licking
    color: "#E2123C"
    stroke_width: 2
    data_generator: |
      const y = 2;
      const out = [[new Date(start).getTime(), null]];
      (entity.attributes.events || []).forEach(t => {
        const x = new Date(t).getTime();
        out.push([x, y - 0.34]);
        out.push([x, y + 0.34]);
        out.push([x + 1000, null]);
      });
      return out;
  - entity: sensor.rex_scratching
    name: Scratching
    color: "#FBDC19"
    stroke_width: 2
    data_generator: |
      const y = 1;
      const out = [[new Date(start).getTime(), null]];
      (entity.attributes.events || []).forEach(t => {
        const x = new Date(t).getTime();
        out.push([x, y - 0.34]);
        out.push([x, y + 0.34]);
        out.push([x + 1000, null]);
      });
      return out;
```

Each event becomes two points at the same timestamp, one either side of the lane
centre, which draws a vertical stroke; the trailing `null` breaks the line so
consecutive events do not join up. `stroke_width` sets how thick the tick is,
and `± 0.34` how tall.

Every series starts with one `null` point at the start of the day. It draws
nothing, but without it a day with no events yet - every night from midnight
until the first one - leaves all five series empty, and apexcharts-card shows its
no-data text, `Loading...`, in place of the chart for as long as that lasts.

The lanes sit on integers 1-5, so the axis runs `0` to `6` with `tickAmount: 6`
to land a tick - and therefore a label - on each lane centre instead of on the
boundary between two. ApexCharts draws gridlines at those same ticks, which
would then run straight through the strokes, so `grid.yaxis.lines` is off and
the separators are `annotations` at the half values. Labels and separators are
positioned independently that way, and neither drags the other when the axis or
the chart height changes.

### Steps against goal

Daily steps as columns with the goal as a line over the past week.

```yaml
type: custom:apexcharts-card
graph_span: 7d
cache: true
update_interval: 5min
span:
  end: day
header:
  show: true
  show_states: true
  colorize_states: true
  title: Steps Actual vs Goal
apex_config:
  chart:
    type: area
    height: 180
  plotOptions:
    bar:
      columnWidth: 70%
  legend:
    show: false
  dataLabels:
    enabled: true
    distributed: true
    background:
      enabled: false
    style:
      colors:
        - var(--primary-text-color)
  fill:
    type: fill
  grid:
    show: false
  yaxis:
    show: true
series:
  - entity: sensor.rex_daily_steps
    type: column
    name: " "
    color: steelblue
    float_precision: 0
    group_by:
      func: max
      duration: 1d
    show:
      datalabels: true
  - entity: sensor.rex_daily_goal
    type: line
    name: Goal
    color: var(--error-color)
    stroke_width: 2
    float_precision: 0
    group_by:
      func: last
      duration: 1d
    show:
      legend_value: false
      datalabels: false
```

### Collar controls

No custom card needed for these two. Lost Dog mode reaches real hardware, so it
is worth spending a little config on making the dangerous direction deliberate
and the current state obvious: a pair of `conditional` cards puts one button in
the slot at a time, coloured by the state rather than by the action.

```yaml
- type: button
  entity: light.rex_collar_light
  name: Flashlight
  icon: mdi:flashlight
  show_state: true
  tap_action:
    action: toggle
  grid_options: {columns: 6, rows: 2}

- type: conditional
  conditions:
    - condition: state
      entity: select.rex_lost_mode
      state: Safe
  grid_options: {columns: 6, rows: 2}
  card:
    type: button
    entity: select.rex_lost_mode
    name: Mark as Lost
    icon: mdi:map-marker-alert
    color: grey
    show_state: true
    tap_action:
      action: perform-action
      perform_action: select.select_option
      target: {entity_id: select.rex_lost_mode}
      data: {option: Lost}
      confirmation:
        text: Put the collar into Lost Dog mode?

- type: conditional
  conditions:
    - condition: state
      entity: select.rex_lost_mode
      state: Lost
  grid_options: {columns: 6, rows: 2}
  card:
    type: button
    entity: select.rex_lost_mode
    name: Back to Safe
    icon: mdi:map-marker-alert
    color: red
    show_state: true
    tap_action:
      action: perform-action
      perform_action: select.select_option
      target: {entity_id: select.rex_lost_mode}
      data: {option: Safe}
```

`select.select_option` with an explicit `option` is deliberate: `select_next`
would toggle, but then a tap can set either value and the confirmation would
have to guard both directions - including the harmless one. Splitting it means
arming asks first, disarming does not, and the card is red only while the collar
really is in Lost Dog mode.

The LED reports `rgb` and nothing else, so a `light-brightness` tile feature
would render a slider that does nothing; the palette lives in the more-info
dialog instead.

## Connection sources

The collar picks the cheapest transport available and the `Connected To` sensor
reports which one is in use. Fi names these with a GraphQL `__typename`, which is
no use on a dashboard, so the sensor is an enum with proper states:

| State | Shows as | Meaning |
|---|---|---|
| `base` | Fi Base | In Bluetooth range of a Fi Base - lowest power |
| `phone` | With you | In Bluetooth range of a phone running the Fi app |
| `wifi` | Wi-Fi | On a known Wi-Fi network |
| `cellular` | Cellular | Reporting over LTE-M, GPS active - highest power |
| `offline` | Offline | Out of reach, or on a transport Fi has not named before |

A collar sitting on `cellular` while at home usually means the Base is out of
Bluetooth range.

## Differences from upstream

| Change | Why |
|---|---|
| Domain renamed `tryfi` → `fitracking` | Matches Fi's rebrand to fitracking.com |
| **`pytryfi` dependency removed** | The library called `sentry_sdk.init()` with a hardcoded third-party DSN inside `PyTryFi.__init__`, which configures the **global** Sentry client for the whole Home Assistant process ([pytryfi#32](https://github.com/sbabcock23/pytryfi/issues/32), [hass-tryfi#115](https://github.com/sbabcock23/hass-tryfi/issues/115)). PyPI is also frozen at 0.0.21, so upstream fixes were unreachable ([pytryfi#43](https://github.com/sbabcock23/pytryfi/issues/43)) |
| Async-native client | Every call went through `async_add_executor_job`; LED and Lost Mode writes ran blocking HTTP on the event loop |
| Absent data reads `unknown` | `setRestStats` zeroed sleep and nap *before* parsing and swallowed failures, so "Fi sent nothing" was indistinguishable from "the pet slept nothing" ([hass-tryfi#89](https://github.com/sbabcock23/hass-tryfi/issues/89)) |
| Session re-authentication | Nothing ever logged back in once Fi expired the session, which needed a manual reload ([hass-tryfi#91](https://github.com/sbabcock23/hass-tryfi/issues/91)) |
| Reauth flow | Bad credentials now prompt for a new password instead of failing setup |
| Account email no longer polled | The device fragment pulled `UserDetails` - email, phone - into every refresh |
| Email and pet names kept out of the logs | Entries were titled with the login email, which Home Assistant quotes in its warnings, and refresh warnings named the pet; logs end up in bug reports |
| Error pages retried | An HTML error page from Fi's gateway at sign-in raised a JSON error that failed setup for good; it is now a connection error, so setup retries and polling keeps the last good data |
| Rest clipped to the calendar period | Upstream read `restSummaryFeed`, which files a night under the day it began, so `Daily Sleep` showed `0` all morning while the app showed the night's hours |
| Weekly and monthly sleep include the night across the period start | Fi counts a night whole in the week or month it began in, so the first morning of a period showed `0` sleep until the next evening |
| Totals reset where Fi resets them | The period totals were `measurement`, so a day's `max` carried over the previous day's last value; they are `total` with Fi's period start as `last_reset` |
| `Last Night Sleep` and `Resting Since` | A calendar day splits a night in two; neither sensor exists upstream |
| Goal sensors added | Upstream left `# FUTURE COULD INCLUDE STEP GOAL`; the values were already available |
| Migrated to `SensorEntity` | Entities inherited plain `Entity`, so no `state_class` was possible and no long-term statistics were recorded |
| Per-metric icons | Every statistic returned `mdi:map-marker-distance`, sleep included |
| Device classes and display precision | Distance, duration and battery now render natively |
| Options flow fixed | `OptionsFlow.config_entry` is read-only from HA 2024.11, so the dialog crashed ([#113](https://github.com/sbabcock23/hass-tryfi/issues/113), [#114](https://github.com/sbabcock23/hass-tryfi/pull/114)) |
| Polling rate honoured | Setup read `entry.data` while the options flow wrote `entry.options`, so changes did nothing |
| Resilient entity setup | One malformed pet or base aborted the whole platform ([#112](https://github.com/sbabcock23/hass-tryfi/pull/112), [#93](https://github.com/sbabcock23/hass-tryfi/issues/93)) |
| Modern platform unload | Replaced the deprecated `async_forward_entry_unload` loop |
| Behaviour sensors added | Barking, eating, drinking, licking and scratching are in Fi's API but absent from `pytryfi` |
| `Day Phase` and `Active` added | Fi's `getPetBehaviorDetail` places rest and activity against the day, and `ActivitySummary` carries an active-time total; `pytryfi` queries neither |
| `Connected To` reads as English | Upstream surfaced Fi's raw GraphQL `__typename`, so dashboards showed `ConnectedToUser`; it is now a translated enum |
| Transient Fi failures ridden out | A single `502` from Fi's gateway took every entity to `unavailable`, and a failed pet request blanked every statistic to `unknown` |
| Tracker written only when the fix changes | `TrackerEntity` forces every write of a non-polling entity, so each poll was a recorder row and `last_changed` never aged past the polling interval |
| Sleep and Nap in whole minutes, the Day Phase bar kept out of the recorder | Fi counts sleep up with the clock and redraws its bars every minute, so each poll was a recorder row and each minute a fresh copy of the bar - none of it ever shown |

## Credits

Original integration by [@sbabcock23](https://github.com/sbabcock23), built on the
[pytryfi](https://github.com/sbabcock23/pytryfi) library. This fork is not affiliated with Fi.

## License

[Apache-2.0](LICENSE), inherited from upstream and kept there: a fork cannot
relicense the work it is derived from, only the modifications, and splitting the
two would buy nothing. Every file under `custom_components/fitracking/` has been
modified from the original, and most were rewritten outright - see [Differences
from upstream](#differences-from-upstream) for what changed and why.
