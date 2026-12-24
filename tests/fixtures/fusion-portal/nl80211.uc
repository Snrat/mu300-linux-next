import { world as w } from 'world';
const c = { NL80211_CMD_GET_STATION: 1, NL80211_CMD_NEW_STATION: 2, NL80211_CMD_DEL_STATION: 3, NL80211_CMD_GET_INTERFACE: 4 };
export { c as 'const' };
export function request(what, flags, args) {
	if (what == c.NL80211_CMD_GET_INTERFACE) return w.air?.[args.dev] == null ? null : { ifname: args.dev, ssid: w.air[args.dev] };
	return args.mac ? { sta_info: w.stations[args.mac] } : map(keys(w.stations), mac => ({ mac, sta_info: w.stations[mac] }));
};
export function listener(heard) { w.station = heard; return {}; };
