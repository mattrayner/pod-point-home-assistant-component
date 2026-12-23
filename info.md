# Pod Point Home Assistant Component

> [!IMPORTANT]
> **Accounts with two-factor authentication (2FA, a code sent by SMS) cannot be used with this integration.** Pod Point have made an active decision to prevent third parties from requesting SMS verification codes.
>
> **If you only charge at home:** turn 2FA off in the original Pod Point app, then sign in here as normal.
>
> **If you also charge in public on the Pod Point network:** use two separate Pod Point accounts.
>
> Account | 2FA | What is on it | Use it for
> --- | --- | --- | ---
> Your existing account | **Off** | Your home charger | Home Assistant
> A new, second account | On | Your payment card | Public charging
>
> Leave your home charger on the first account, and do not add the second account to Home Assistant.

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

<!-- ha-marketplace:exclude-start -->
[![hacs][hacsbadge]][hacs]
<!-- ha-marketplace:exclude-end -->
![Project Maintenance][maintenance-shield]
[![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

[![Community Forum][forum-shield]][forum]

_Unofficial component to integrate with [Pod Point][pod_point_web] Solo/Solo 3 charging points._

**This component will set up the following platforms.**

Platform | Description
-- | --
`binary_sensor` | Shows if the pod is connected to a vehicle.
`sensor` | Show info from Pod Point API.
`sensor` (Total Energy) | Show a combined KWh value from all charges for a given pod.
`sensor` (Current session energy) | Show the KWh for the current charge session (or 0).
`sensor` (*Total Cost) | Show the total cost of all ***completed* charges.
`sensor` (Last ***Completed* Charge Cost) | Show the total cost of the last ***completed* charge.
`sensor` (Total charging time) | Show a combined 'charge time' value from all charges for a given pod.
`sensor` (Balance) | Shows the balance on your Pod Point account.
`sensor` (Charge Mode) | Shows the charge mode your pod is currently in/
`sensor` (***Boost end time) | Shows the end time for any configured 'charge now' override.
`sensor` (Charge schedule) | Summary of the pod's charging schedule, such as `Daily 00:30–04:30`, with each day in the `schedules` attribute.
`sensor` (Charging available from) | When the current or next charging window starts.
`sensor` (Charging available to) | When the current or next charging window ends.
`binary_sensor` (Charging available) | Whether the pod will charge now, with a `reason`. Unknown when smart charging is on and has not yet decided.
`switch` (****Charging allowed) | Enable/disable charging by enabling/disabling a schedule. Not available for Pod Home chargers.
`switch` (Smart charging) | Turn smart charging on or off. When off, Pod Home chargers use the basic charging mode, and others use 'Manual' charge mode.
`select` (Basic charging mode) | Pod Home chargers only. Follow the schedule (`Scheduled`) or charge at any time (`Always on`) while smart charging is off.
`update` (Firmware Update) | Shows the current firmware version for your device and alerts if an update is available

> ***Total cost is based on the energy provider and kWh cost set in Pod Point.**

> ****Charges are considered complete by Pod Point when you disconnect the vehicle, not when power delivery stops.**

> *****Charge override end time will be 'Unknown' if there is no charge override ('charge now') set. Or, the time when the charge override ends.**

> ******When in either `Manual` or `Override` charge mode, the `Charging allowed` switch is inactive. This is because setting a schedule will not affect the charge in these modes.**

Action | Field | Description
---|---|---
`pod_point.charge_now` | `config_entry_id` | The Pod Point account to charge on. Required unless `device_id` is given.
&nbsp; | `device_id` | The pod to charge on. Required if the account has more than one pod.
&nbsp; | `hours` (0-24) | How many hours the charge override lasts.
&nbsp; | `minutes` (0-59) | How many minutes the charge override lasts.
&nbsp; | `seconds` (0-59) | How many seconds the charge override lasts.
`pod_point.stop_charge_now` | `config_entry_id` | The account to end a charge override on. Required unless `device_id` is given.
&nbsp; | `device_id` | The pod to end the charge override on. Required if the account has more than one pod.

`charge_now` needs at least one of `hours`, `minutes` or `seconds` to be above 0. Both actions command one pod. A pod which is missing from the latest data from Pod Point is never sent a command, and while an account still lists a missing pod you must choose one with `device_id`.

![example][exampleimg]
![example][chargetimeimg]

{% if not installed %}
<!-- ha-marketplace:exclude-start -->
## Installation

### Home Assistant Marketplace (Home Assistant 2026.11 or later)

1. Go to **Settings** > **Marketplace**, search for 'Pod Point' and select **Install**.
1. Follow the setup flow which opens.

### HACS (Home Assistant 2026.10 or earlier)

1. Click install.
1. Restart Home Assistant.
1. In the HA UI go to "Configuration" -> "Integrations" click "+" and search for "Pod Point".
<!-- ha-marketplace:exclude-end -->

{% endif %}

## Configuration is done in the UI

> **NOTE:** Due to a breaking change in version 1.0.0, upgrading from previous versions (<= 0.4.4) will cause devices to be duplicated. This can be fixed by removing the configuration and then re-adding.

Once you have installed the component (restart Home Assistant first if you installed it manually, or via HACS), setup the component by either choosing 'Add integration' and search for 'Pod Point', or through using an auto-discovered Pod on the integrations screen.

### Auto-discovered Pods

Pods are auto-discovered based on their DHCP host and client MAC address. Any device who's host starts with 'podpoint-*' whilst having a MAC address assigned to Espressif will trigger the auto-discovery feature.

## Statuses

Multiple statuses are reported by the main pod sensor. The statuses and their meaning are shown below:

status | description
---|---
available | The pod is available for charging. Connecting a vehicle will begin a charging session.
unavailable | The pod is unavailable for charging.
charging | Vehicle is connected and charging is possible. Note: If you car has completed charging but it still connected to the pod, the status will remain as 'connected'.
out-of-service | This pod is not in service. Reach out to Pod Point for more information.
waiting-for-schedule | Pod charging is currently blocked by schedule. Connecting your vehicle will *not* begin charging.
connected-waiting-for-schedule | Your vehicle is connected to the pod but charging is currently prevented due to a schedule.

## Energy sensors

We populate two energy sensors for each pod connected to your account. These are for the *total* energy you have charged on a given pod and the *current* energy if you are connected and have a charge session ongoing.

If you want to add Pod Point stats to the built in energy dashboard, you should add the `Current session energy` sensor as a device. This sensor reports when the value is reset and should allow you to track the energy usage of your pod.

> *Note:* The Pod Point APIs perform some rounding on the kWh values returned meaning they may be sightly lower than the true energy consumed. We are unable to address this within the component.

## Cost sensors

In order to provide the `Total Cost` and `Last Completed Charge Cost` sensors, we are using `energy_cost` values provided from Pod Point per ***completed* charge. There are some caveats to bare in mind here:

* Energy use for each charge is rounded by Pod Point (see [Energy sensors](#energy-sensors) above) and energy costs are calculated on this rounded value.
* Costs are shown in your Pod Point account's currency, or your Home Assistant currency if the account has none. Values are not converted.
* You must set an accurate kWh cost within the Pod Point app (and keep this up to date if your provider/cost per kWh changes

> Given the above rounding, in my opinion the cost values should be used as a guide rather than taken as gospel

>**Charges are considered complete by Pod Point when you disconnect the vehicle, not when power delivery stops.

## Firmware update notifications

If an update is detected for your device, a new repair entry will be created within Home Assistant, prompting you to update using the mobile app. Unforrunately, at this time it is not possible to trigger the firmware update from outside of the Pod Point app but to restrictions with the Pod Point APIs.

## Lovelace examples

### Header images

In the example below, and for the sensors created by this integration, there are a number of pod 'images' that are included for use in the UI, each image and model is listed below.

For the sensor that comes installed we will add the image based on your pod model number.

Pod Model | Image Link
--- | ---
Solo Universal | /api/pod_point/static/uc.png
Solo Tethered | /api/pod_point/static/2c.png
Solo 3 Universal | /api/pod_point/static/uc-03.png
Solo 3 Tethered | /api/pod_point/static/2c-03.png

#### Which pod do I have?

![which pod][whichpodimg]

### Entities YAML example:

```yaml
type: entities
entities:
  - entity: sensor.psl_xxxxxx_status
    name: Pod Status
  - entity: sensor.psl_xxxxxx_charge_mode
    name: Charge Mode
  - entity: sensor.psl_xxxxxx_boost_end_time
    name: Charge Override Time Ends
  - entity: binary_sensor.psl_xxxxxx_cable_connected
    name: Cable Status
  - entity: switch.psl_xxxxxx_charging_allowed
    name: Charging Allowed
  - entity: switch.psl_xxxxxx_smart_charging
    name: Smart charging
  - entity: sensor.psl_xxxxxx_current_session_energy
    name: Current Energy
  - entity: sensor.psl_xxxxxx_total_energy
    name: Total Energy
  - entity: sensor.psl_xxxxxx_last_completed_charge_cost
    name: Last Completed Charge Cost
  - entity: sensor.psl_xxxxxx_total_cost
    name: Total Cost (completed charges)
title: Pod Point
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
name: Completed Charge Time (long)
```

#### Standard format charge time
```yaml
type: entity
entity: sensor.psl_xxxxxx_total_charging_time
name: Completed Charge Time
attribute: formatted
```

## Upgrading to 4.0.0

Version 4.0.0 has breaking changes. Most affect chargers managed by Pod Home, which are the ones with a **Basic charging mode** control after upgrading. (These changes were first released for testing as 3.3.0-beta1.)

### What has changed, and why

Change | Who it affects | Why
---|---|---
The **Charging allowed** switch is replaced by the **Basic charging mode** selector | Pod Home chargers | These chargers have two modes, `Scheduled` and `Always on`, instead of a schedule which is switched on and off
**Charge mode** can be `Scheduled` | Pod Home chargers with smart charging off and no override | They previously showed `Manual`, even when following a schedule
`firmware.serial_number` and the `uid` of each of the `charge_schedules` are no longer attributes | Everyone | They identify your charger, and any Home Assistant user could read them
Some entities have clearer names | Everyone | Existing installs keep their entity IDs. New installs get different ones, which are listed in the README

### How to migrate

1. Take a backup, update, and restart Home Assistant.
2. If you have a **Basic charging mode** control, replace `switch.psl_xxxxxx_charging_allowed` in your dashboards, automations and scripts:

    Before | After
    ---|---
    `switch.turn_on` | `select.select_option` with `option: always_on`
    `switch.turn_off` | `select.select_option` with `option: scheduled`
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

    The mode can only be changed while smart charging is off. Turning smart charging off, or stopping a boost, leaves the charger on `Scheduled`, so select `always_on` again afterwards if you use it.
3. If anything checks for `Manual` in `sensor.psl_xxxxxx_charge_mode`, check whether it should also accept `Scheduled`.
4. Update any templates which read the removed attributes. They have no replacement.
5. Delete the old **Charging allowed** switch, which will be unavailable, from **Settings** > **Devices & services** > **Entities**.

Other chargers keep the **Charging allowed** switch, so only steps 1 and 4 apply.

### If your charger becomes unavailable

In testing, every entity became unavailable once, for about two minutes after starting a boost. We do not know why, and it did not happen again. The integration retries every 5 minutes. To retry sooner, go to **Developer tools** > **Actions** and refresh one of your charger's entities:

```yaml
action: homeassistant.update_entity
target:
  entity_id: sensor.psl_xxxxxx_status
```

If it is still unavailable, wait a minute and try again. Commands sent while the charger is unavailable may not be applied, so check its mode once it is back. If this happens to you, please [open an issue](https://github.com/mattrayner/pod-point-home-assistant-component/issues) with your diagnostics file and the time it happened.

## Breaking change: personal data removed from attributes

Personal data is no longer exposed as entity state attributes. Update any templates, automations or cards which read these.

Entities | Removed attributes
---|---
Pod Point Balance | `uuid`, `id`, `email`, `first_name`, `last_name`, `account.user_id`, `account.uid`, `account.billing_address`, `account.phone`, `account.mobile`, `vehicle`, `unit`
Pod entities (status, energy, binary sensors, switches and others which carried the pod's details) | `location` (latitude and longitude), `address_id`, `name`, `description`, `firmware.serial_number`, and the `uid` of each of the `charge_schedules`

Entity IDs and unique IDs are unchanged. Attributes already saved in your recorder history are not deleted by this change.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

***

[pod_point_web]: https://pod-point.com
[pod_point]: https://github.com/mattrayner/pod-point-home-assistant-component
[buymecoffee]: https://www.buymeacoffee.com/mattrayner
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a%20coffee-donate-yellow.svg?style=for-the-badge
[chargetimeimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/3c7ebf994caf8eb5814859edc724e418c3e5746a/charge_time.png
[commits-shield]: https://img.shields.io/github/commit-activity/y/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[commits]: https://github.com/mattrayner/pod-point-home-assistant-component/commits/master
[hacs]: https://github.com/custom-components/hacs
[hacsbadge]: https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge
[exampleimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/48fdfe237f68c22d4098e8904926f534fdd49819/example.png
[whichpodimg]: https://github.com/mattrayner/pod-point-home-assistant-component/raw/ef2c39788cdcd85d08a9adab1c06d74c51d38993/which_pod.png
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-Matt%20Rayner-blue.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/mattrayner/pod-point-home-assistant-component.svg?style=for-the-badge
[releases]: https://github.com/mattrayner/pod-point-home-assistant-component/releases
[hacs-add-repo]: https://hacs.xyz/docs/faq/custom_repositories
