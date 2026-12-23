import { world as w } from 'world';
const c = { NL80211_CMD_GET_STATION: 1, NL80211_CMD_NEW_STATION: 2, NL80211_CMD_DEL_STATION: 3 };
export { c as 'const' };
export function request(what, flags, args) {
	return args.mac ? { sta_info: w.stations[args.mac] } : map(keys(w.stations), mac => ({ mac, sta_info: w.stations[mac] }));
};
export function listener(heard) { w.station = heard; return {}; };
