import * as fs from 'fs';
import { number, snapshot, text } from './read.uc';

const DT = '/sys/firmware/devicetree/base';
const PSY = '/sys/class/power_supply';

// A device-tree cell in microvolts; null when it is absent or not one cell.
function cell(path) {
    const raw = fs.readfile(path);
    if (raw == null || length(raw) != 4) return null;
    return ord(raw, 0) * 16777216 + ord(raw, 1) * 65536 + ord(raw, 2) * 256 + ord(raw, 3);
}

// Stock 5.4.254 cm_uvlo_check_work: 5 samples, 200 jiffies at HZ=250.
function uvlo(shutdown_uv, check_below_uv) {
    return { shutdown_uv, offset_uv: 120000, check_below_uv, interval_ms: 800, samples: 5 };
}

function u30air(root) {
    const voltage = cell(root + DT + '/charger-manager/cm-shutdown-voltage');
    if (!(voltage > 0)) die('battery-guard: U30 Air stock shutdown voltage is missing\n');
    // The first hardware alarm uses the battery design minimum (3.45 V on
    // stock U30 Air), above the stock 3.40 V recheck gate. Keep watching that
    // alarm band until voltage recovers, without changing shutdown thresholds.
    const alarm = cell(root + DT + '/battery/voltage-min-design-microvolt');
    return { board: 'u30air', uvlo: uvlo(voltage, alarm > 3400000 ? alarm : 3400000) };
}

// U30 Pro and M3 Pro (the same board and image). The kernel boots the unit's own
// stock device tree, so the voltage is the one that unit was shipped with. A tree
// without it gives no undervoltage rule rather than a number of ours; the empty
// battery rule does not depend on it.
function u30pro(root) {
    const voltage = cell(root + DT + '/charger-manager/cm-shutdown-voltage');
    if (voltage > 0) return { board: 'u30pro', uvlo: uvlo(voltage, 3400000) };
    warn('battery-guard: no cm-shutdown-voltage in this device tree; only an empty battery powers off\n');
    return { board: 'u30pro' };
}

export function profile(root) {
    root = root ?? '';
    // F50/V50/F50 Pro have no battery: never infer presence from a fuel gauge.
    const device = text(root + '/run/mu300/device');
    if (device == 'u30air') return u30air(root);
    // The UMS9632 platform label covers the F50 Pro too; the product tells them apart.
    if (device == 'u30pro' && text(root + '/etc/mu300/model') == 'u30pro') return u30pro(root);
    return null;
};

// The Type-C controller's sink connection (EXTCON_SINK), as u30pro-charge-mode reads it.
function sink(root) {
    for (let name in fs.glob(root + '/sys/class/extcon/*/name'))
        if (match(text(name) ?? '', /:typec@[0-9a-f]+$/))
            return number(substr(name, 0, length(name) - 4) + 'cable.3/state', 1);
    return null;
}

// The U30 Pro's gauge has no status; its charger reports it. With external power only
// "Charging" counts: the charger says "Full" for a moment while it starts, loses its
// input for up to two seconds during a PD hard reset, and says "Not charging" while the
// user has paused charging. None of these is an unplugged battery, so the status stays
// undecided; a source that is too weak still meets the undervoltage rule.
function u30pro_status(root) {
    const charger = root + PSY + '/u30pro-charger-master';
    const status = text(charger + '/status');
    if (index(['Charging', 'Not charging', 'Full'], status) < 0) return null;
    if (status != 'Charging' && (number(charger + '/online', 1) === 1 || sink(root) === 1)) return null;
    return status;
}

export function sample(board, root) {
    root = root ?? '';
    if (board.board != 'u30pro') return snapshot(root + PSY, ['sc27xx-fgu', 'battery']);
    const result = snapshot(root + PSY, ['u30pro-battery']);
    if (!result) return null;
    // This driver says Critical below 5 %, charging or not. The stock HAL's Critical is
    // the decision to shut down, so this one is not it: use Android's rule for a battery
    // without a level (0 % and not charging) and the undervoltage rule instead.
    result.level_supported = false;
    result.level = null;
    result.status = u30pro_status(root);
    return result;
};
