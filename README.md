# Pod Point Home Assistant Component

> [!IMPORTANT]
> **Accounts with two-factor authentication (2FA, a code sent by SMS) cannot be used with this integration.** Pod Point have made an active decision to prevent third parties from requesting SMS verification codes.
>
> **To turn 2FA off**, do these in order:
>
> 1. Set up your account and charger in the newer **Pod Home** app.
> 2. Go back to the original **Pod Point** app, and turn 2FA off there.
> 3. Sign in here as normal.
>
> **If you only charge at home,** that is all you need to do.
>
> **If you also charge in public on the Pod Point network:** use two separate Pod Point accounts.
>
> Account | 2FA | What is on it | Use it for
> --- | --- | --- | ---
> Your existing account | **Off** | Your home charger | Home Assistant
> A new, second account | On | Your payment card | Public charging
>
> Leave your home charger on the first account, and do not add the second account to Home Assistant.

<!-- ha-marketplace:exclude-start -->
[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)
[![hacs][hacsbadge]][hacs]
![Project Maintenance][maintenance-shield]
[![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

[![Community Forum][forum-shield]][forum]
<!-- ha-marketplace:exclude-end -->

_An unofficial [Home Assistant](https://www.home-assistant.io) integration for [Pod Point][pod_point_web] home car chargers, including those which use the Pod Home app._

Home Assistant is free software which runs in your home and brings your smart devices together. This integration adds your Pod Point charger to it, so you can:

* See whether your car is plugged in and charging, and how much energy and money it has used.
* Start a **boost** (charge now, for a set time) and stop it.
* Turn smart charging on or off, and choose whether the charger follows its schedule.
* Automate all of this, such as charging when your solar panels have power to spare.

It works through your Pod Point account over the internet, so it needs the charger to be online.

![Dashboard card showing the charger's status, controls, energy and costs][exampleimg]
![example][chargetimeimg]

## What you need

* Home Assistant 2026.3 or newer, already set up. If you are new to it, start with [its installation guide](https://www.home-assistant.io/installation/).
* A Pod Point home charger which shows in the Pod Point or Pod Home app.
* The email address and password you use in that app, with two-factor authentication turned off (see above).


<!-- ha-marketplace:exclude-start -->
## Installation

1. Install it, in **one** of the three ways below.
2. [Add your account](#adding-your-account).
3. See [first steps](#first-steps).

If you already use this integration, read [Upgrading to 4.0.0](#upgrading-to-400) first.

### Home Assistant Marketplace (recommended, Home Assistant 2026.11 or later)

1. As an administrator, go to **Settings** > **Marketplace**. The first time, read and accept the notice.
2. Search for 'Pod Point', open it and select **Install**.
3. Follow the setup flow which opens. No restart is needed for a new install.

If you already installed Pod Point with HACS, Home Assistant moves it to the Marketplace automatically.

### HACS (Home Assistant 2026.10 or earlier)

[HACS][hacs] is an add-on store for Home Assistant, which you [install first](https://hacs.xyz/docs/use/).

1. Open **HACS** from the sidebar, search for 'Pod Point', open it and select **Download**.
2. Restart Home Assistant, from **Settings** > **System** > the power button.
3. [Add your account](#adding-your-account).

### Manually

1. Using the tool of choice open the directory (folder) for your HA configuration (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `pod_point`.
4. Download _all_ the files from the `custom_components/pod_point/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant
7. [Add your account](#adding-your-account)

Using your HA configuration directory (folder) as a starting point you should now also have this:

```text
custom_components/pod_point/__init__.py
custom_components/pod_point/binary_sensor.py
custom_components/pod_point/brand/icon.png
custom_components/pod_point/config_flow.py
custom_components/pod_point/const.py
custom_components/pod_point/coordinator.py
custom_components/pod_point/diagnostics.py
custom_components/pod_point/entity.py
custom_components/pod_point/icons.json
custom_components/pod_point/manifest.json
custom_components/pod_point/migration.py
custom_components/pod_point/quality_scale.yaml
custom_components/pod_point/schedule.py
custom_components/pod_point/select.py
custom_components/pod_point/sensor.py
custom_components/pod_point/services.py
custom_components/pod_point/services.yaml
custom_components/pod_point/static/...
custom_components/pod_point/switch.py
custom_components/pod_point/translations/en.json
custom_components/pod_point/update.py
custom_components/pod_point/version.py
```
<!-- ha-marketplace:exclude-end -->

## Adding your account

If the setup did not open by itself after installing:

1. Go to **Settings** > **Devices & services**.
2. Select **Add integration**, then search for and choose **Pod Point**.
3. Enter the email address and password you use in the Pod Point app.

Every charger on the account is added as a device. There is nothing to edit in `configuration.yaml`.

### Auto-discovered Pods

Pods are auto-discovered from the host name they send over DHCP. Any device whose host name starts with `podpoint-` triggers discovery.

## First steps

Go to **Settings** > **Devices & services** > **Pod Point** and select your charger. Its page shows everything the integration knows about it. Each item there is called an **entity**, and has an ID such as `sensor.psl_123456_status`, where `psl_123456` is the number of your charger. The examples on this page have `psl_xxxxxx` in its place, so change that to your own.

What you want to do | How
---|---
See if the car is charging | Look at **Status**
See if the charger will charge now, and why | Look at **Charging available** and its `reason`
Charge now, whatever the schedule says | Go to **Developer tools** > **Actions**, choose **Set Pod Point Pod to 'Charge Now'**, pick your account, set how long for and select **Perform action**. This is a boost
Stop a boost | The same, with **Stop Pod Point Pod 'Charge Now'**
Let Pod Point choose when to charge | Turn on **Smart charging**
Charge whenever the car is plugged in | Pod Home chargers: turn off **Smart charging**, then set **Basic charging mode** to **Always on**. Others: turn off **Smart charging**
Follow the schedule | Pod Home chargers: turn off **Smart charging**, then set **Basic charging mode** to **Scheduled**. Others: turn on **Smart charging**
Stop charging | Pod Home chargers: turn off **Smart charging**, then set **Basic charging mode** to **Off** (your schedule is saved and restored when you switch back to **Scheduled** or **Always on**). Others: turn off **Charging allowed** (blocks outside your schedule)
Change the times of the schedule | Use the Pod Point or Pod Home app, as they cannot be changed here
Add the charger to a dashboard | Select **Add to dashboard** on its page, or see the [examples](#dashboard-examples)

The charger can take a few minutes to act on a change. **Status** shows **Pending** until it has.

Which kind do I have? If there is a **Basic charging mode** on your charger's page, it is a Pod Home charger.

### Words used on this page

Word | Meaning
---|---
Pod | A Pod Point charger.
PSL number | The number which identifies your charger, such as `PSL-123456`.
Pod Home | Pod Point's newer app. Chargers which have moved to it work [differently](#pod-home-chargers).
Boost, charge now or charge override | Charging now for a set time, whatever the schedule says.
Schedule | The times of the week when charging is allowed, set in the app.
Smart charging | On Pod Home chargers, Pod Point choose when to charge. On others, the charger follows its schedule.
Basic charging mode | What a Pod Home charger does while smart charging is off.

## Pod Home chargers

Chargers managed by Pod Home are controlled differently:

* **Smart charging** on: Pod Point decide when to charge, so there are no fixed times to show.
* **Smart charging** off: the **Basic charging mode** applies. `Scheduled` follows the schedule set in the Pod Point app, `Always on` ignores it without changing it, and `Off` blocks charging with a 00:00:00–00:00:01 schedule, saving your previous schedule and restoring it when you switch back to `Scheduled` or `Always on`. It cannot be changed while smart charging is on.
* There is no **Charging allowed** switch, as the basic charging mode replaces it.
* A **boost** charges for a set time in any mode, even if smart charging has paused the car. Stopping a boost early while smart charging is on goes back to smart charging, which may pause the car again.
* `Always on` is not restored for you. Starting a boost with smart charging off, or turning smart charging off, leaves the charger on `Scheduled`, so select `Always on` again afterwards if you use it. There is an [example](#automation-examples) below.

The charging available sensors update as each window starts and ends, using the pod's time zone. Pods which report `UTC`, as those in the UK do, use Home Assistant's time zone, as their schedules keep to local time in summer.

Except on Pod Home chargers, a day whose schedule is switched off, or which has none, allows charging at any time that day, as in the Pod Point app.

## Everything it adds

The word in `code` is the type of entity: a `sensor` or `binary_sensor` shows something, and a `switch` or `select` is a control.

Entity | Description
-- | --
`sensor` (Status) | What the pod is doing. See [Statuses](#statuses).
`binary_sensor` (Cable connected) | Whether the pod is connected to a vehicle.
`sensor` (Total energy) | Energy from all charges for a given pod, in kWh.
`sensor` (Current session energy) | Energy from the current charge session, in kWh (or 0).
`sensor` (Total cost) | Total cost of all completed charges. [1] [2]
`sensor` (Last completed charge cost) | Cost of the last completed charge. [1] [2]
`sensor` (Total charging time) | How long the pod has spent charging, over all charges. Time spent plugged in without charging is not counted, nor are a few old charges for which Pod Point have no charging time.
`sensor` (Pod Point balance) | Shows the balance on your Pod Point account.
`sensor` (Charge mode) | The charge mode your pod is currently in. See [Charge modes](#charge-modes).
`sensor` (Boost end time) | When the current boost ends, or unknown if there is none.
`sensor` (Charge schedule) | Summary of the pod's charging schedule, such as `Daily 00:30–04:30`, or `Blocked` if it only blocks charging (`Blocked Mon, Tue` if only on those days), with each day in the `schedules` attribute.
`sensor` (Charging available from) | When the current or next charging window starts.
`sensor` (Charging available to) | When the current or next charging window ends. During a boost, when the boost ends, even if your schedule then carries on.
`sensor` (Vehicle battery) | Battery level of the vehicle linked to the pod in the Pod Point app, if there is one. It comes from the vehicle's manufacturer, so can be hours old: see the `reported_at` attribute. Only on Pod Home chargers. With several vehicles, it is the primary one, and unknown if none is.
`sensor` (Vehicle charge limit) | Battery level at which the same vehicle stops charging, also from its manufacturer. If you unlink the vehicle, both sensors become unknown, and after Home Assistant restarts they become unavailable and can be deleted.
`binary_sensor` (Charging available) | Whether the pod will charge now, with a `reason`. Unknown when smart charging is on and has not yet decided. The `charger_` attributes are what the charger itself reports.
`sensor` (Signal strength) | Wi-Fi signal strength of a given pod. Disabled by default.
`sensor` (Last message received) | When a message was last received from a given pod. Disabled by default.
`binary_sensor` (Cloud connection) | Whether the pod is connected to the cloud.
`switch` (Charging allowed) | Enable/disable charging by disabling/enabling a schedule. Not available for Pod Home chargers. [3]
`switch` (Smart charging) | Turn smart charging on or off. When off, Pod Home chargers use the basic charging mode, and others use 'Manual' charge mode.
`select` (Basic charging mode) | Pod Home chargers only. Follow the schedule (`Scheduled`), charge at any time (`Always on`), or block charging (`Off`, which sets a 00:00:00–00:00:01 schedule and restores your previous schedule when switched back to `Scheduled` or `Always on`) while smart charging is off.
`update` (Firmware update) | Shows the current firmware version for your device and alerts if an update is available.

[1] Based on the energy provider and cost per kWh set in the Pod Point app.

[2] Pod Point count a charge as complete when you disconnect the vehicle, not when power delivery stops.

[3] Unavailable in `Manual` or `Override` charge mode, as a schedule has no effect in either.

## Actions

Actions are commands which you can use in automations and scripts, or run from **Developer tools** > **Actions**. In the visual editor, you choose your account or charger from a list, and do not need its ID.

Action | Field | Description
---|---|---
`pod_point.charge_now` | `config_entry_id` | The Pod Point account to charge on. Required unless `device_id` is given.
&nbsp; | `device_id` | The pod to charge on. Required if the account has more than one pod.
&nbsp; | `hours` (0-24) | How many hours the charge override lasts.
&nbsp; | `minutes` (0-59) | How many minutes the charge override lasts.
&nbsp; | `seconds` (0-59) | How many seconds the charge override lasts.
`pod_point.stop_charge_now` | `config_entry_id` | The account to end a charge override on. Required unless `device_id` is given.
&nbsp; | `device_id` | The pod to end the charge override on. Required if the account has more than one pod.

A 'charge now' override is the same thing as a **boost** in the Pod Point app.

`charge_now` needs at least one of `hours`, `minutes` or `seconds` to be above 0. Both actions command one pod. A pod which is missing from the latest data from Pod Point is never sent a command, and while an account still lists a missing pod you must choose one with `device_id`.

## Charging allowed switch

Turning the switch off enables a charging schedule on your pod, and turning it on disables that schedule. A schedule is the window during which charging **is** allowed.

If your pod has one schedule for each of the seven days, and each has start and end times, each day keeps its own start and end times (including overnight windows such as 23:00 to 07:00). Otherwise the times of the first schedule are applied to all seven days. This means:

* Turning the switch off also switches on the schedule of any day which was off, so that day no longer allows charging outside its schedule window. Turning it back on switches every day off.
* Turning the switch off only blocks charging **outside** the scheduled window. During the window charging is still allowed, and the switch will show as on again.
* If your pod has no schedule times, a window of 00:00:00 to 00:00:01 is used, which blocks charging for all but one second a day.
* Without a schedule for every day, different times on different days are replaced by those of the first schedule.

To block charging at all times, change the schedule times in the Pod Point app, or check them before relying on the switch in an automation.

## Statuses

Multiple statuses are reported by the main pod sensor. The statuses and their meaning are shown below:

status | display value | description
---|---|---
available | Available | Pod is available to charge. Some pods show `idle` instead
unavailable | Unavailable | Pod is unavailable
charging | Charging | Pod is charging an EV
suspended-ev | Charged | Connected EV has suspended charging. Can mean 'Charged', or 'EV has a schedule set'. Will show as 'Charged' to align with the Pod Point app.
suspended-evse | Charging paused | Charging has been paused by the pod. It could be smart charging or a schedule, the key at the bottom has been turned off, or the charger is balancing house power
idle | Ready | Pod is ready to charge when an EV is connected
pending | Pending | A change has been requested, such as starting a boost or changing the charge mode, but the pod has not yet acknowledged it. Ends after 10 minutes at most.
out-of-service | Out of service | This pod is not in service. Reach out to Pod Point for more information.
waiting-for-schedule | Waiting for schedule | Pod charging is currently blocked by schedule. Connecting your vehicle will *not* begin charging.
connected-waiting-for-schedule | Connected but waiting for schedule | Pod is connected to an EV but schedule is preventing charging

To tell when a boost is active, check whether the charge mode sensor is `Override`.

## Charge modes

Charge modes can be one of the following values, their meanings can be found below:

mode | description
---|---
Smart | Pod Home chargers: smart charging is on, and Pod Point decide when to charge. Others: charging follows your schedule, with start and end times randomly offset to protect the grid.
Override | A boost is active, so your pod charges until it ends, whatever its schedule or smart charging says. Use it to charge outside your normal times without changing them.
Manual | Your pod ignores its schedule, and charges whenever you plug in. On Pod Home chargers, this is the `Always on` basic charging mode with smart charging off.
Scheduled | Pod Home chargers only. Smart charging is off and the basic charging mode is `Scheduled` or `Off`, so your pod follows its schedule (or is blocked by it).

## Energy sensors

We populate two energy sensors for each pod connected to your account. These are for the *total* energy you have charged on a given pod and the *current* energy if you are connected and have a charge session ongoing.

For the built-in energy dashboard, add the `Total energy` sensor as a device. Add only one of the two energy sensors, or the same energy is counted twice.

`Total energy`, `Current session energy`, `Total cost` and `Total charging time` show as unknown until the charge history has been loaded from Pod Point.

> *Note:* The Pod Point APIs perform some rounding on the kWh values returned meaning they may be slightly lower than the true energy consumed. We are unable to address this within the component.

## Cost sensors

The `Total cost` and `Last completed charge cost` sensors use the cost Pod Point give for each completed charge. There are some caveats to bear in mind:

* Energy use for each charge is rounded by Pod Point (see [Energy sensors](#energy-sensors) above) and energy costs are calculated on this rounded value.
* Costs are shown in your Pod Point account's currency, or your Home Assistant currency if the account has none. Values are not converted.
* Costs are unknown until your account has been loaded from Pod Point, as the currency is not known before then.
* `Last completed charge cost` is unknown when Pod Point give no cost for that charge.
* You must set an accurate kWh cost within the Pod Point app (and keep this up to date if your provider or cost per kWh changes)

> Given the above rounding, in my opinion the cost values should be used as a guide rather than taken as gospel

> Pod Point count a charge as complete when you disconnect the vehicle, not when power delivery stops.

## Firmware update notifications

If an update is detected for your device, a new repair entry will be created within Home Assistant, prompting you to update using the mobile app. Unfortunately, it is not possible to start the update from outside the Pod Point app, due to restrictions with the Pod Point APIs.

## Dashboard examples

These are written in YAML, the text form of a dashboard card. To use one, edit your dashboard, select **Add card**, choose **Manual**, and paste it in.

### Header images

In the example below, and for the sensors created by this integration, there are a number of pod 'images' that are included for use in the UI, each image and model is listed below.

For the sensor that comes installed we will add the image based on your pod model number.

Pod Model | Image Link
--- | ---
Solo Universal | /api/pod_point/static/uc.png
Solo Tethered | /api/pod_point/static/2c.png
Solo 3 Universal | /api/pod_point/static/uc-03.png
Solo 3 Tethered | /api/pod_point/static/2c-03.png
Solo 3S Universal | /api/pod_point/static/uc-05.png

The images are PNG files. The `.jpg` copies were removed in 4.0.0, so change any card which uses one.

#### Which pod do I have?

![which pod][whichpodimg]

### Entities YAML example:

This is for a Pod Home charger. For any other, replace the **Basic charging mode** row with `switch.psl_xxxxxx_charging_allowed`, and leave out the vehicle battery.

```yaml
type: entities
entities:
  - entity: sensor.psl_xxxxxx_status
    name: Pod Status
  - entity: sensor.psl_xxxxxx_charge_mode
    name: Charge Mode
  - entity: binary_sensor.psl_xxxxxx_charging_available
    name: Charging Available
  - entity: sensor.psl_xxxxxx_boost_end_time
    name: Boost Ends
  - entity: binary_sensor.psl_xxxxxx_cable_connected
    name: Cable
  - entity: sensor.psl_xxxxxx_vehicle_battery
    name: Car Battery
  - entity: switch.psl_xxxxxx_smart_charging
    name: Smart Charging
  - entity: select.psl_xxxxxx_basic_charging_mode
    name: Basic Charging Mode
  - entity: sensor.psl_xxxxxx_current_session_energy
    name: Current Energy
  - entity: sensor.psl_xxxxxx_total_energy
    name: Total Energy
  - entity: sensor.psl_xxxxxx_last_completed_charge_cost
    name: Last Completed Charge Cost
  - entity: sensor.psl_xxxxxx_total_cost
    name: Total Cost (completed charges)
title: Pod Point
show_header_toggle: false
header:
  type: picture
  image: /api/pod_point/static/uc-03.png # See above for options per-model
  tap_action:
    action: none
  hold_action:
    action: none
state_color: true
```

### Entity YAML examples:

#### Long format charge time
```yaml
type: entity
entity: sensor.psl_xxxxxx_total_charging_time
attribute: long
name: Total Charging Time (long)
```

#### Standard format charge time
```yaml
type: entity
entity: sensor.psl_xxxxxx_total_charging_time
name: Total Charging Time
attribute: formatted
```

## Setup parameters

Field | Description
---|---
Email address | The email address you use to sign in to the Pod Point mobile app.
Password | The password for that account.

If your password changes, Home Assistant asks you to re-authenticate. You can also update it at any time with **Reconfigure** in the integration's menu. Both must use the same account.

## Options

Option | Default | Description
---|---|---
Cable status / sensors / charging switches / firmware sensor | On | Turn each group of entities on or off.
Basic charging mode selector | On | Turn the **Basic charging mode** selector, for Pod Home chargers, on or off.
Enable verbose HTTP logging | Off | Writes Pod Point responses to the debug log. Personal details, tokens and credentials are redacted, though you should still review verbose logs before sharing them. Home Assistant's own messages about the integration include its title, which is your email address unless you have renamed it.

## Entity names

Some entities have clearer names. **Existing installs keep their entity IDs**, but new installs, or pods which are deleted and added again, get IDs based on the new name:

Previous ID | New ID
---|---
`binary_sensor.psl_xxxxxx_cable_status` | `binary_sensor.psl_xxxxxx_cable_connected`
`sensor.psl_xxxxxx_completed_charge_time` | `sensor.psl_xxxxxx_total_charging_time`
`sensor.psl_xxxxxx_current_energy` | `sensor.psl_xxxxxx_current_session_energy`
`sensor.psl_xxxxxx_charge_override_end_time` | `sensor.psl_xxxxxx_boost_end_time`
`switch.psl_xxxxxx_smart_charge_mode` | `switch.psl_xxxxxx_smart_charging`

The examples on this page use the new IDs, so change them if your install predates this.

## Upgrading to 4.0.0

Version 4.0.0 has breaking changes. Most affect chargers managed by Pod Home, which are the ones with a **Basic charging mode** control after upgrading.

### What is new

* **Pod Home chargers are supported**: smart charging works again, and there is a **Basic charging mode** selector.
* **Charging available**, **Charging available from** and **Charging available to** show whether your pod will charge now, why, and when that next changes. **Charge schedule** summarises your schedule.
* **Vehicle battery** and **Vehicle charge limit** show the car linked to a Pod Home charger in the Pod Point app.
* Entities keep their last values during short [blocks by Pod Point](#if-your-charger-becomes-unavailable), instead of all becoming unavailable.

### What has changed, and why

Change | Who it affects | Why
---|---|---
The **Charging allowed** switch is replaced by the **Basic charging mode** selector | Pod Home chargers | These chargers have `Scheduled`, `Always on` and `Off` basic modes instead of a schedule which is switched on and off
**Charge mode** can be `Scheduled` | Pod Home chargers with smart charging off and no override | They previously showed `Manual`, even when following a schedule
`firmware.serial_number` and the `uid` of each of the `charge_schedules` are no longer attributes | Everyone | They identify your charger, and any Home Assistant user could read them
Some entities have clearer names | Everyone | Existing installs keep their entity IDs. New installs get [different ones](#entity-names)
Values which Pod Point have not given are unknown instead of 0: signal strength, last completed charge cost and balance. A negative balance is shown as it is | Everyone | A 0 looked like a real value
`Total energy`, `Current session energy`, `Total cost` and `Total charging time` are unknown until the charge history has been loaded | Everyone | A partial total would be recorded as a real one
`Total charging time` is much higher | Everyone | It counted the minutes the car was plugged in as if they were seconds of charging. Its long term statistics will jump once
Signal strength is in dBm instead of dB, and has long-term statistics | Anyone who enabled the sensor | dBm is the unit of the value Pod Point give
`Total cost` has long-term statistics | Everyone | So that its history is kept
Bulky attributes, such as `connectivity_status` and `charge_schedules`, are no longer saved in history | Anyone who reads past values of them | They made the database much larger. They are still on the live entities
The **Charging allowed** switch keeps each day's own times | Other chargers with a schedule for each day of the week | The times of the first day used to replace those of every other day
The `.jpg` pod images are removed | Cards which use them | The `.png` images replace them
`Current session energy` no longer reports a new reset time on every update before your first charge | Everyone | Each update started a new cycle in the statistics

### How to migrate

1. Take a backup, update, and restart Home Assistant.
2. If you have a **Basic charging mode** control, replace `switch.psl_xxxxxx_charging_allowed` in your dashboards, automations and scripts:

    Before | After
    ---|---
    `switch.turn_on` | `select.select_option` with `option: always_on`
    `switch.turn_off` | `select.select_option` with `option: scheduled` (to follow your schedule) or `option: off` (to block charging with a 00:00:00–00:00:01 schedule and restore your previous schedule when switched back to `Scheduled` or `Always on`)
    Checking whether the switch is `on` | Check whether `binary_sensor.psl_xxxxxx_charging_available` is `on`

    ```yaml
    # Before
    - action: switch.turn_off
      target:
        entity_id: switch.psl_xxxxxx_charging_allowed

    # After
    - action: select.select_option
      target:
        entity_id: select.psl_xxxxxx_basic_charging_mode
      data:
        option: scheduled
    ```

    The mode can only be changed while smart charging is off. Turning smart charging off, or using a boost while it is off, leaves the charger on `Scheduled`, so select `always_on` again afterwards if you use it.
3. If anything checks for `Manual` in `sensor.psl_xxxxxx_charge_mode`, check whether it should also accept `Scheduled`.
4. Update any templates which read the removed attributes. They have no replacement.
5. Delete the old **Charging allowed** switch, which will be unavailable, from **Settings** > **Devices & services** > **Entities**.

Other chargers keep the **Charging allowed** switch, so only steps 1 and 4 apply.

Also check any templates or automations which treat a signal strength, cost or balance of 0 as unknown, and change any `.jpg` pod image to `.png`.

### Energy dashboard

If your energy dashboard uses `Current session energy`, you can keep it. `Total energy` is now recommended for new setups. Never add both, or the same energy is counted twice. If you swap, the dashboard shows the history of the new sensor in place of the old one.

## Upgrading from before 3.0.0

Personal data is no longer exposed as entity state attributes. Update any templates, automations or cards which read these.

Entities | Removed attributes
---|---
Pod Point Balance | `uuid`, `id`, `email`, `first_name`, `last_name`, `account.user_id`, `account.uid`, `account.billing_address`, `account.phone`, `account.mobile`, `vehicle`, `unit`
Pod entities (status, energy, binary sensors, switches and others which carried the pod's details) | `location` (latitude and longitude), `address_id`, `name`, `description`, `firmware.serial_number`, and the `uid` of each of the `charge_schedules`

Entity IDs and unique IDs are unchanged. Attributes already saved in your recorder history are not deleted by this change.

## Supported devices

Pod Point home chargers which appear in your Pod Point account, including Solo (universal and tethered), Solo 3 and Solo 3S. Chargers on the public network are not controlled by this integration.

## How data is updated

This is a cloud integration: it polls the Pod Point servers (every 5 minutes) for your pods, connection status and recent charges. Your account, including the balance, and firmware information are checked every fifth update. Changes made by actions can take up to 10 minutes to be acknowledged by the pod.

Pod Point temporarily block accounts which send many requests within a minute. The last values are kept for 15 minutes, or for as long as Pod Point ask us to wait, but commands fail with an error which says when to try again, if Pod Point have told us. Avoid automations which send commands every few seconds, and using the same account in more than one Home Assistant.

The **Signal strength** and **Last message received** sensors are disabled by default on new installations. Enable them from the device page.

## Use cases

* Track the energy and cost of charging at home.
* Start a boost charge when electricity is cheap or solar power is plentiful.
* Get a notification when your car has finished charging.

## Automation examples

To use one, go to **Settings** > **Automations & scenes**, select **Create automation** and **Create new automation**, choose **Edit in YAML** from the menu at the top right, and paste it in place of what is there. Change `psl_xxxxxx` to match your charger, and save. You can then switch back to the visual editor.

Notify when the car stops drawing power:

```yaml
alias: Car charged
triggers:
  - trigger: state
    entity_id: sensor.psl_xxxxxx_status
    from: charging
    to: suspended-ev
actions:
  - action: notify.notify
    data:
      message: Your car has finished charging.
```

Charge for two hours at 01:00:

```yaml
alias: Night boost
triggers:
  - trigger: time
    at: "01:00:00"
actions:
  - action: pod_point.charge_now
    data:
      config_entry_id: YOUR_CONFIG_ENTRY_ID
      hours: 2
```

With more than one pod, use `device_id` instead of `config_entry_id`. The easiest way to find either is to choose the account or pod in the visual automation editor, then switch to YAML.

Boost while there is spare solar power, and stop when it runs out. These are two automations, so create each one separately. Replace `sensor.solar_export_power` with your own sensor, in watts:

```yaml
alias: Start solar boost
triggers:
  - trigger: numeric_state
    entity_id: sensor.solar_export_power
    above: 7500
    for: "00:10:00"
conditions:
  - condition: state
    entity_id: binary_sensor.psl_xxxxxx_cable_connected
    state: "on"
actions:
  - action: pod_point.charge_now
    data:
      config_entry_id: YOUR_CONFIG_ENTRY_ID
      hours: 4
```

```yaml
alias: Stop solar boost
triggers:
  - trigger: numeric_state
    entity_id: sensor.solar_export_power
    below: 0
    for: "00:10:00"
conditions:
  - condition: state
    entity_id: sensor.psl_xxxxxx_charge_mode
    state: Override
actions:
  - action: pod_point.stop_charge_now
    data:
      config_entry_id: YOUR_CONFIG_ENTRY_ID
```

Most home chargers use about 7 kW (7000 watts) and cannot be told to use less, so start only when there is more than that to spare. Otherwise the boost would use power from the grid, then stop and start again and again.

This only helps if your pod would not charge anyway, so not in `Manual` charge mode. The second automation needs a sensor which goes below 0 when you import power, and also stops a boost which you started yourself.

On a Pod Home charger, turn smart charging off and charge at any time. This is a script, so create it under **Settings** > **Automations & scenes** > **Scripts**, in the same way:

```yaml
alias: Charge at any time
sequence:
  - action: switch.turn_off
    target:
      entity_id: switch.psl_xxxxxx_smart_charging
  - action: select.select_option
    target:
      entity_id: select.psl_xxxxxx_basic_charging_mode
    data:
      option: always_on
```

To block charging on a Pod Home charger (for example when you leave home or electricity prices are high), set `basic_charging_mode` to `off`. Your previous schedule is saved and restored when you switch back to `scheduled` or `always_on`:

```yaml
alias: Disable charging
sequence:
  - action: switch.turn_off
    target:
      entity_id: switch.psl_xxxxxx_smart_charging
  - action: select.select_option
    target:
      entity_id: select.psl_xxxxxx_basic_charging_mode
    data:
      option: "off"
```

## Known limitations

* Accounts with two-factor authentication cannot be used (see the top of this page).
* The `charge_now` and `stop_charge_now` actions command one pod at a time.
* Firmware updates cannot be installed from Home Assistant.
* Energy values are rounded by Pod Point, and costs only include completed charges.
* There is one balance sensor per account, and it does not belong to a pod's device.

## Troubleshooting

Symptom | What to do
---|---
Smart charging or the charging controls stopped working after moving to the Pod Home app | Update to 4.0.0 or newer, and see [Pod Home chargers](#pod-home-chargers).
Basic charging mode is unavailable | Smart charging is on, so the mode has no effect. Turn smart charging off first.
Sign in fails with a two-factor authentication message | Set up the Pod Home app, then turn two-factor authentication off in the original Pod Point app. See the notice at the top of this page.
Entities are unavailable | Pod Point could not be reached, kept blocking requests for more than 15 minutes, or left the pod out of its latest response. The integration retries every 5 minutes, or you can [refresh it yourself](#if-your-charger-becomes-unavailable). Check the Pod Point app and your logs.
Cable connected is unavailable | The pod reports that it is not online. Check its Wi-Fi connection.
A pod shows "Pending" | The pod has not yet acknowledged a change. Wait up to 10 minutes and check its Wi-Fi connection.
Sign in says there are no pods on the account | The email address and password work, but the account has no charger. Sign in with the account your home charger is on.
Charging allowed switch is unavailable | The pod is in manual mode or has a charge override, so a schedule has no effect.
A removed pod still has a device | It is removed automatically once it has been missing from three updates in a row (restarting Home Assistant starts the count again). You can also delete it from the device page. If it was the only pod on the account, neither happens until you restart Home Assistant, after which you can delete the device.

### If your charger becomes unavailable

Pod Point temporarily block accounts which send too many requests, usually with a `403` error. This happened several times in testing, while two copies of Home Assistant were using the same account and one was being restarted often. Before 4.0.0, one blocked update made every entity unavailable until the next one which succeeded. Now the last values are kept, and entities only become unavailable if the block lasts more than 15 minutes. If Pod Point say how long to wait, no requests are sent until then, and the values are kept for all of that time (up to a day), even if it is longer than 15 minutes. Entities then become unavailable if the next request is still refused.

Other errors, such as Pod Point being offline, still make entities unavailable straight away. The integration retries every 5 minutes. To retry sooner, go to **Developer tools** > **Actions** and refresh one of your charger's entities:

```yaml
action: homeassistant.update_entity
target:
  entity_id: sensor.psl_xxxxxx_status
```

If it is still unavailable, wait a minute and try again. Commands sent while the charger is unavailable may not be applied, so check its mode once it is back. If this happens to you, please [open an issue](https://github.com/mattrayner/pod-point-home-assistant-component/issues) with your diagnostics file and the time it happened.

### Reporting a problem

When opening an issue, attach the diagnostics file (integration menu, **Download diagnostics**). Your email, password and token are redacted, and location and serial numbers are left out. For each pod, it includes its model, firmware status, connectivity, energy offer (`energy_offer`), charging state and mode, time zone (`timezone`), schedules and charge count. If a firmware update is available, the file includes that notice, which names your charger's PSL number. It also counts the charges fetched, those marked as home, and the home charges which match none of your pods, and describes the newest three charges: their times, energy, duration, whether they have a cost, whether they are marked as home, their location's time zone and whether they match one of your pods.

## Removing the integration

Go to **Settings** > **Devices & services** > **Pod Point**, open the menu next to the account and choose **Delete**. Nothing needs to be cleaned up on the Pod Point side. If you installed from the Marketplace (or HACS on Home Assistant 2026.10 or earlier), you can then remove the download there and restart Home Assistant.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

### Development setup

If you want to develop with this locally and test within the devcontainer, ensure you follow the below setups (within the devcontainer):

```bash
make setup-debian
make setup
```

Once you have setup the environment with all of the dependencies, try running the tests:

```bash
make test
```

***

[pod_point_web]: https://pod-point.com
[buymecoffee]: https://www.buymeacoffee.com/mattrayner
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a%20coffee-donate-yellow.svg?style=for-the-badge
[chargetimeimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/3c7ebf994caf8eb5814859edc724e418c3e5746a/charge_time.png
[commits-shield]: https://img.shields.io/github/commit-activity/y/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[commits]: https://github.com/mattrayner/pod-point-home-assistant-component/commits/master
[hacs]: https://github.com/hacs/integration
[hacsbadge]: https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge
[exampleimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/master/example.png
[whichpodimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/bdb27d901f2bee5a741abb712785521b96191395/which_pod.png
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-Matt%20Rayner-blue.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[releases]: https://github.com/mattrayner/pod-point-home-assistant-component/releases
